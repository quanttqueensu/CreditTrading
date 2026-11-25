"""The events book's buying-power fit: the day's OPENING orders scaled to what Alpaca will accept. Pure.

THE RULING (team lead, 2026-11-25, by question prompt: "1.8x + send scales to buying power").
The gross cap rose to 1.8x equity (b4d4954). On a margin account whose buying power is
2 x (equity - initial margin), a book held near that cap has little buying power left: the
coordinating session read "Alpaca buying_power $49,802.32" in the 2026-11-24 SEND log, at
equity $99,741 with $146,287 held, which implies about 51% initial margin and points to
multiplier 2 [S: that session's read, not re-read here; U on the multiplier, which the
record below now carries]. Its extrapolation: about $16k of buying power with 1.8x held,
against about $38.7k of opening notional on the 2026-11-25 plan [S]. The recorded 2026-11-24
plan's openings need $126,840.81 by the gate's estimate [V: re-computed from the VM's
plan.json]. Until this module a set short of buying power was refused WHOLE (gate 8), a
missed day. With `execution.bp_shortfall = "scale"` the send scales the openings instead.

THE RULE, the core book's as first ruled (team lead 2026-10-07, ops/books/cef_discount_book.json
`_bp_shortfall_note`: "every OPENING order is scaled by one factor (longs and shorts alike) and
reductions are sent in full"), applied to buying power alone:
  * an order is OPENING when it increases |position| (quantt.session.run `_opening_part`).
    Flips are deferred (decide.FLIP_SAME_SESSION), so every order is wholly opening or wholly
    reducing; a mixed one is refused here rather than mis-sized;
  * the need is the gate's own estimate (`gate.buying_power_needed`: opening notional at the
    plan's closes, a short at 1.03x, a reduction counting zero because Alpaca does not
    replenish buying power until it executes). If it fits, nothing changes;
  * if it does not, ONE factor f = (buying power - FIT_MARGIN_USD) / need scales every opening
    order, each rounded DOWN to whole shares (the core's direction for an opening order: it can
    only lower the need). An order rounded to zero is dropped. CLOSING ORDERS ARE NEVER SCALED
    (the coordinator's brief, 2026-11-25): a reduction uses no buying power, and trimming one
    would leave a position the sleeves asked to leave;
  * the result is checked with the gate's own estimate; one above the buying power is never
    returned (FitError).
WHY NOT THE CORE'S CURRENT FIT (`run.fit_to_buying_power`). Since 2026-10-13 it solves four
factors to keep the BOOK's post-trade net closest to the plan's, and to do that it may scale
REDUCTIONS. The core is one dollar-neutral sleeve; this book is eight sleeves whose net is no
target, and its brief forbids scaling a closing order. It also fits the stress cap and the
margin limits; the ruling here is buying power only, so those gates refuse at SEND as before.
One factor for every opening order keeps each sleeve's legs in proportion: a sleeve that buys
AAA and shorts IWM against it gets both scaled alike.

WHAT THE LEDGER SEES. A scaled order is, to the ledger, a smaller fill: VERIFY books it with
`ledger.allocate`, the rule that already books paper's partial fills. Sleeves on the other side
of a symbol's net are met in full inside the account; the sleeves on the net's side share what
filled, plus what the other side supplied, in proportion to what each wanted (its contribution
to the net order), in whole shares, the largest remainders taking the odd shares, ties to the
slug that sorts first. So the ledger still sums to the broker's position, symbol by symbol, and
no sleeve's plan is rewritten (tests/test_bp_scale_at_send.py; the pure fit: tests/test_fit.py).

THE RECORD (the core's `bp_scale` / `bp_scale_at_send` shape: binding, orders_in, orders_out,
plus factor and kept), returned with the orders: the buying power read, the opening notional
before and after, the factor, the share of the traded notional kept, and each scaled order as
{client_order_id: [planned qty, sent qty]}, which VERIFY reads (from STARTED) to accept a sent
order smaller than the plan's. H14: every figure is measured at the call, never a constant.
"""
from __future__ import annotations

import dataclasses
import math

from quantt.session import gate as gt
from quantt.session.run import FIT_MARGIN_USD, _opening_part

BINDING = "buying_power"


class FitError(RuntimeError):
    """The fit cannot be made; the message names what is missing or wrong."""


def _bp(buying_power) -> float:
    """Alpaca's live buying_power as a finite number >= 0, or FitError naming it: a fit on a
    figure it cannot read would be a guess (CLAUDE.md, no silent fallbacks)."""
    if isinstance(buying_power, bool) or not isinstance(buying_power, (int, float)) \
            or not math.isfinite(buying_power) or buying_power < 0:
        raise FitError(f"Alpaca buying_power {buying_power!r} is not a finite number >= 0; the "
                       "buying-power fit cannot size the openings on it, so nothing is sent")
    return float(buying_power)


def opening(o, positions: dict) -> bool:
    """True when the whole of order `o` opens or increases a position; raises on a mixed one."""
    part = _opening_part(o, positions.get(o.symbol, 0))
    if 0 < part < o.qty:
        raise FitError(f"{o.client_order_id}: {o.qty} {o.side} {o.symbol} would cross zero from "
                       f"{positions.get(o.symbol, 0):+d}; flips are deferred, so the fit refuses to "
                       "size an order that is part opening and part closing")
    return part == o.qty


def fit_openings(orders, positions: dict, closes: dict, buying_power) -> tuple:
    """(orders, record): `orders` with every opening order scaled by one factor so that the
    buying power they need fits `buying_power`; closing orders unchanged. Module docstring."""
    bp = _bp(buying_power)
    missing = sorted({o.symbol for o in orders if not isinstance(closes.get(o.symbol), (int, float))
                      or isinstance(closes.get(o.symbol), bool) or not math.isfinite(closes[o.symbol])
                      or closes[o.symbol] <= 0})
    if missing:
        raise FitError(f"no usable close for {missing}; the buying power an order needs cannot be "
                       "measured without one")
    opens = {o.client_order_id: opening(o, positions) for o in orders}
    need = gt.buying_power_needed(orders, positions, closes)
    traded = sum(o.qty * closes[o.symbol] for o in orders)
    rec = {"buying_power": bp, "opening_usd": round(need, 2), "opening_usd_after": round(need, 2),
           "factor": 1.0, "kept": 1.0, "binding": None, "orders_in": len(orders),
           "orders_out": len(orders), "scaled": {}}
    if need <= bp:
        return tuple(orders), rec
    f = max(bp - FIT_MARGIN_USD, 0.0) / need
    out, scaled = [], {}
    for o in orders:
        if not opens[o.client_order_id]:
            out.append(o)                                   # a closing order: never scaled
            continue
        q = int(math.floor(o.qty * f))                      # opening: rounded DOWN
        scaled[o.client_order_id] = [o.qty, q]
        if q > 0:
            out.append(dataclasses.replace(
                o, qty=q, reason=f"{o.reason}; opening scaled x{f:.4f} to buying power at send"))
    after = gt.buying_power_needed(out, positions, closes)
    if after > bp:
        raise FitError(f"the fitted orders still need ${after:,.2f} of buying power, above "
                       f"${bp:,.2f}; refusing rather than send them")
    rec.update(opening_usd_after=round(after, 2), factor=round(f, 6), binding=BINDING,
               orders_out=len(out), scaled=scaled,
               kept=round(sum(o.qty * closes[o.symbol] for o in out) / traded, 6) if traded else 1.0)
    return tuple(out), rec


def line(rec: dict) -> str:
    """The session log's line for a fit record."""
    if rec["binding"] is None:
        return (f"  BUYING POWER: the openings need ${rec['opening_usd']:,.2f} of ${rec['buying_power']:,.2f}; "
                "nothing scaled")
    return (f"  BUYING POWER SCALED: the openings needed ${rec['opening_usd']:,.2f} of "
            f"${rec['buying_power']:,.2f}; every opening order x{rec['factor']:.4f} (rounded down), "
            f"closing orders in full: {rec['orders_out']} of {rec['orders_in']} orders go, "
            f"${rec['opening_usd_after']:,.2f} needed, {100 * rec['kept']:.1f}% of the traded notional kept")
