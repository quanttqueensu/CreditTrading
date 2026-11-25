"""`quantt/sleeves/fit.py`, the events book's buying-power fit, as a pure function.

What each test guards: the fit never scales a closing order; it scales every opening order
by ONE factor and rounds DOWN, so what it returns needs no more buying power than it was
given (by the gate's own estimate, so gate 8 then passes); a figure it cannot use raises,
naming it; a set that already fits comes back unchanged. The seeded sweep checks those
properties on random books, including long and short opens, covers and sells, and names
priced from cents to hundreds of dollars. Synthetic numbers test the code, never the market.
The send path is tested in test_bp_scale_at_send.py.
"""
import math
import random

import pytest

from quantt.session import gate as gt
from quantt.session.decide import Order
from quantt.sleeves import fit


def order(sym, side, qty, current=0):
    """A late-market order as decide builds it; `current` and `target` are recorded only."""
    return Order(symbol=sym, side=side, qty=qty, leg=1, client_order_id=f"events-20261117-{sym}-1",
                 current=current, target=current + (qty if side == "buy" else -qty), est_price=1.0,
                 reason="test", time_in_force="day")


CLOSES = {"AAA": 20.0, "BBB": 50.0, "IWM": 250.0, "OUT": 10.0, "CVR": 40.0}


def test_a_set_that_fits_comes_back_unchanged():
    orders = (order("AAA", "buy", 50), order("IWM", "sell", 8))
    got, rec = fit.fit_openings(orders, {}, CLOSES, 1e6)
    assert got == orders and rec["binding"] is None and rec["factor"] == 1.0 and rec["scaled"] == {}
    assert rec["opening_usd"] == pytest.approx(1000 + 8 * 250 * gt.SHORT_ORDER_BP_MULTIPLIER)


def test_only_opening_orders_are_scaled_and_by_one_factor_rounded_down():
    pos = {"OUT": 100, "CVR": -30}                 # a long being sold, a short being covered
    orders = (order("AAA", "buy", 50), order("IWM", "sell", 8),
              order("OUT", "sell", 100), order("CVR", "buy", 30))
    need = gt.buying_power_needed(orders, pos, CLOSES)
    assert need == pytest.approx(1000 + 2060)      # the two reductions count zero
    got, rec = fit.fit_openings(orders, pos, CLOSES, need / 4)
    by = {o.symbol: o for o in got}
    f = (need / 4 - 0.01) / need
    assert (by["OUT"], by["CVR"]) == (orders[2], orders[3])          # unchanged, the same objects' values
    assert by["AAA"].qty == math.floor(50 * f) and by["IWM"].qty == math.floor(8 * f)
    assert rec["factor"] == pytest.approx(f, abs=1e-6) and rec["binding"] == "buying_power"
    assert set(rec["scaled"]) == {orders[0].client_order_id, orders[1].client_order_id}
    assert gt.buying_power_needed(got, pos, CLOSES) <= need / 4
    # gate 8's buying-power check now passes on the fitted set
    assert not [r for r in gt.gate_exposure(got, pos, CLOSES, 1e6, need / 4, math.inf, 10.0,
                                            sized_equity=1e6, current_gross=0.0, maintenance_margin=0.0)
                if "buying power" in r.detail]


def test_an_opening_order_rounded_to_zero_is_dropped_and_recorded():
    orders = (order("AAA", "buy", 1), order("OUT", "sell", 5))
    got, rec = fit.fit_openings(orders, {"OUT": 5}, CLOSES, 10.0)
    assert [o.symbol for o in got] == ["OUT"] and rec["scaled"] == {orders[0].client_order_id: [1, 0]}
    assert (rec["orders_in"], rec["orders_out"]) == (2, 1)


@pytest.mark.parametrize("bad", [None, "49802.32", True, math.nan, math.inf, -0.01])
def test_a_buying_power_it_cannot_use_raises_naming_it(bad):
    with pytest.raises(fit.FitError, match="buying_power"):
        fit.fit_openings((order("AAA", "buy", 50),), {}, CLOSES, bad)


def test_an_order_with_no_close_raises_naming_the_symbol():
    with pytest.raises(fit.FitError, match="ZZZ"):
        fit.fit_openings((order("ZZZ", "buy", 5),), {}, CLOSES, 1.0)


def test_an_order_that_crosses_zero_is_refused_not_sized():
    """Flips are deferred by decide (FLIP_SAME_SESSION False), so none should reach the fit."""
    with pytest.raises(fit.FitError, match="cross zero"):
        fit.fit_openings((order("AAA", "sell", 10),), {"AAA": 4}, CLOSES, 1.0)


def test_seeded_sweep_of_the_fits_properties():
    rnd = random.Random(20261125)
    for _ in range(2000):
        syms = [f"S{i}" for i in range(rnd.randint(1, 12))]
        closes = {s: round(rnd.uniform(0.5, 400.0), 2) for s in syms}
        pos, orders = {}, []
        for s in syms:
            held = rnd.choice([0, 0, rnd.randint(1, 500), -rnd.randint(1, 500)])
            pos[s] = held
            if held == 0:
                side, q = rnd.choice(["buy", "sell"]), rnd.randint(1, 800)
            elif rnd.random() < 0.5:                                   # add to it
                side, q = ("buy" if held > 0 else "sell"), rnd.randint(1, 800)
            else:                                                      # reduce it, never through zero
                side, q = ("sell" if held > 0 else "buy"), rnd.randint(1, abs(held))
            orders.append(order(s, side, q))
        need = gt.buying_power_needed(orders, pos, closes)
        bp = rnd.choice([0.0, rnd.uniform(0, need), need, need * 2]) if need else rnd.uniform(0, 1e4)
        got, rec = fit.fit_openings(orders, pos, closes, bp)
        assert gt.buying_power_needed(got, pos, closes) <= bp
        by = {o.client_order_id: o for o in got}
        for o in orders:
            if not fit.opening(o, pos):
                assert by[o.client_order_id] == o                      # closing: never scaled
            elif need <= bp:
                assert by[o.client_order_id] == o                      # it fit: nothing changed
            else:
                q = math.floor(o.qty * rec["factor"] + 1e-9) if rec["factor"] else 0
                sent = by[o.client_order_id].qty if o.client_order_id in by else 0
                assert sent <= o.qty and abs(sent - q) <= 1           # one factor, rounded down
                assert rec["scaled"][o.client_order_id] == [o.qty, sent]
