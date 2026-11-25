"""The events book's buying-power fit: the day's OPENING orders scaled to what Alpaca will accept. Pure.

THE RULING (team lead, 2026-11-25, by question prompt: "1.8x + send scales to buying power").
The gross cap rose to 1.8x equity (b4d4954). On a margin account whose buying power is
2 x (equity - initial margin), a book held near that cap has little buying power left.
WHAT WAS MEASURED, and what was not (corrected 2026-11-25 after the independent review of
4b1890c; the first text read as if a send had been refused on it):
  * the 15:41 slot of 2026-11-24 sent the day's first full build. Its openings needed
    $126,840.81 by the gate's estimate, with $23,437.95 of gross held before it (net
    $13,942.81), and the gate passed: buying power was above that need [V: re-computed from
    the VM's plan.json of that day];
  * "Alpaca buying_power $49,802.32" was read at 15:49 by the BACKUP slot, AFTER those 205
    orders had filled, at equity $99,741 with $146,287 held (1.47x) [S: the reviewer's and the
    coordinating session's read of the VM's send log; not re-read here]. That is consistent
    with multiplier 2 at about 51% initial margin. The multiplier is UNMEASURED: the first
    `bp_scale_at_send` record will show it (the record below carries `multiplier`).
So no send has yet been refused on buying power. The extrapolation (about $16k of buying power
at 1.8x held on multiplier 2, against about $38.7k of opening notional on the 2026-11-25 plan
[S: the coordinating session's]) is why the ruling was asked for. Until this module a set
short of buying power was refused WHOLE (gate 8), a missed day; with `execution.bp_shortfall =
"scale"` the send scales the openings instead.

THE RULE, the core book's as first ruled (team lead 2026-10-07, ops/books/cef_discount_book.json
`_bp_shortfall_note`: "every OPENING order is scaled by one factor (longs and shorts alike) and
reductions are sent in full"), applied to buying power alone:
  * an order is OPENING when it increases |position| (quantt.session.run `_opening_part`).
    Flips are deferred (decide.FLIP_SAME_SESSION), so every order is wholly opening or wholly
    reducing; a mixed one is refused here rather than mis-sized;
  * the need is the gate's own estimate (`gate.buying_power_needed`: opening notional at the
    plan's closes, a short at 1.03x, a reduction counting zero because Alpaca does not
    replenish buying power until it executes);
  * KEEP A SPARE (team lead 2026-11-25, "Keep 3% spare"): the openings are sized to
    `fraction` x the live buying power, the book file's `execution.bp_fit_fraction` (0.97 as
    ruled), never to all of it. The need is priced at the as-of close, while Alpaca reserves
    buying power at the live price, order by order: a set sized to the last cent at
    yesterday's close is rejected order by order whenever prices have risen. The fraction is
    a ruled setting read from the book file, never a literal here. If the need is at or under
    `fraction` x buying power, nothing changes;
  * if it is over, ONE factor f = fraction x buying power / need scales every opening order,
    each rounded DOWN to whole shares (it can only lower the need). An order rounded to zero
    is dropped. CLOSING ORDERS ARE NEVER SCALED (the coordinator's brief, 2026-11-25): a
    reduction uses no buying power, and trimming one would leave a position the sleeves asked
    to leave;
  * the result is checked with the gate's own estimate; one above the buying power itself is
    never returned (FitError).
WHY NOT THE CORE'S CURRENT FIT (`run.fit_to_buying_power`). Since 2026-10-13 it solves four
factors to keep the BOOK's post-trade net closest to the plan's, and to do that it may scale
REDUCTIONS. The core is one dollar-neutral sleeve; this book is eight sleeves whose net is no
target, and its brief forbids scaling a closing order. It also fits the stress cap and the
margin limits; the ruling here is buying power only, so those gates refuse at SEND as before.

WHAT ONE FACTOR DOES TO A SLEEVE'S HEDGE (corrected 2026-11-25, independent review: the first
text said one factor keeps each sleeve's legs in proportion, which holds only in part). The
factor is applied to NET orders, one a symbol, not to each sleeve's legs. A sleeve that buys AAA
and shorts IWM against it keeps its legs in proportion only when both of those symbols' net
orders are opening. IWM nets across three sleeves (specdiv_wait_small, specdiv_wait and
pead_small_long all short it in the 2026-11-24 plan [V: the VM's plan.json of that day]): when
the other sleeves' IWM covers outweigh this sleeve's new short, the IWM net order is CLOSING and goes in
full, and the ledger meets this sleeve's short in full from the other sleeves inside the
account, while its AAA buy is scaled. That sleeve ends the day over-hedged; the reverse case
leaves one under-hedged. The next PLAN sizes each sleeve from its own ledger holdings, so the
gap is re-targeted the next session; it is not chased within the day.

WHAT THE LEDGER SEES. A scaled order is, to the ledger, a smaller fill: VERIFY books it with
`ledger.allocate`, the rule that already books paper's partial fills. Sleeves on the other side
of a symbol's net are met in full inside the account; the sleeves on the net's side share what
filled, plus what the other side supplied, in proportion to what each wanted (its contribution
to the net order), in whole shares, the largest remainders taking the odd shares, ties to the
slug that sorts first. So the ledger still sums to the broker's position, symbol by symbol, and
no sleeve's plan is rewritten (tests/test_bp_scale_at_send.py; the pure fit: tests/test_fit.py).

THE RECORD (the core's `bp_scale` / `bp_scale_at_send` shape: binding, orders_in, orders_out,
factor, kept), returned with the orders:
  buying_power, fit_fraction, target_usd   what was read, the ruled fraction, their product
  need_usd, need_usd_after                 the gate's estimate of the buying power the set
                                           needs (shorts at 1.03x), before and after
  opening_notional_usd(_after), opening_kept   the opening orders' notional at the as-of
                                           closes, before and after, and after / before.
                                           VERIFY reads WATCH when opening_kept is under half
                                           (team lead 2026-11-25; run.py WATCH_OPENING_KEPT)
  kept                                     the share of the TRADED notional kept, closing
                                           orders included: the core's meaning of `kept`
  factor, binding ("buying_power" or None), orders_in, orders_out
  scaled                                   {client_order_id: [planned qty, sent qty]} for
                                           every opening order when the fit binds; VERIFY
                                           reads it (from STARTED) to accept a sent order
                                           smaller than the plan's
H14: every figure is measured at the call; the only number not measured is the ruled fraction.
"""
from __future__ import annotations

import dataclasses
import math

from quantt.session import gate as gt
from quantt.session.run import _opening_part

BINDING = "buying_power"
FLOOR_EPS = 1e-9          # of a share: floating-point hygiene in the round-down, nothing more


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


def _fraction(fraction) -> float:
    """The book file's execution.bp_fit_fraction, 0 < fraction <= 1, or FitError naming it."""
    if isinstance(fraction, bool) or not isinstance(fraction, (int, float)) \
            or not math.isfinite(fraction) or not 0 < fraction <= 1:
        raise FitError(f"execution.bp_fit_fraction {fraction!r} is not a number in (0, 1]; the fit "
                       "has no ruled share of buying power to size to")
    return float(fraction)


def opening(o, positions: dict) -> bool:
    """True when the whole of order `o` opens or increases a position; raises on a mixed one."""
    part = _opening_part(o, positions.get(o.symbol, 0))
    if 0 < part < o.qty:
        raise FitError(f"{o.client_order_id}: {o.qty} {o.side} {o.symbol} would cross zero from "
                       f"{positions.get(o.symbol, 0):+d}; flips are deferred, so the fit refuses to "
                       "size an order that is part opening and part closing")
    return part == o.qty


def fit_openings(orders, positions: dict, closes: dict, buying_power, fraction) -> tuple:
    """(orders, record): `orders` with every opening order scaled by one factor so that the
    buying power they need fits `fraction` x `buying_power`; closing orders unchanged. Module
    docstring."""
    bp, fr = _bp(buying_power), _fraction(fraction)
    missing = sorted({o.symbol for o in orders if not isinstance(closes.get(o.symbol), (int, float))
                      or isinstance(closes.get(o.symbol), bool) or not math.isfinite(closes[o.symbol])
                      or closes[o.symbol] <= 0})
    if missing:
        raise FitError(f"no usable close for {missing}; the buying power an order needs cannot be "
                       "measured without one")
    opens = {o.client_order_id: opening(o, positions) for o in orders}
    target = fr * bp
    need = gt.buying_power_needed(orders, positions, closes)
    traded = sum(o.qty * closes[o.symbol] for o in orders)
    open_usd = sum(o.qty * closes[o.symbol] for o in orders if opens[o.client_order_id])
    rec = {"buying_power": bp, "fit_fraction": fr, "target_usd": round(target, 2),
           "need_usd": round(need, 2), "need_usd_after": round(need, 2),
           "opening_notional_usd": round(open_usd, 2), "opening_notional_usd_after": round(open_usd, 2),
           "opening_kept": 1.0, "kept": 1.0, "factor": 1.0, "binding": None,
           "orders_in": len(orders), "orders_out": len(orders), "scaled": {}}
    if need <= target:
        return tuple(orders), rec
    f = target / need
    out, scaled = [], {}
    for o in orders:
        if not opens[o.client_order_id]:
            out.append(o)                                   # a closing order: never scaled
            continue
        # Opening: rounded DOWN. A product that is whole in exact arithmetic (300 x 19,400 /
        # 30,000 = 194) can land a hair under it in floating point and lose a share; FLOOR_EPS
        # of a share decides nothing else, and the result is checked against the buying power.
        q = int(math.floor(o.qty * f + FLOOR_EPS))
        scaled[o.client_order_id] = [o.qty, q]
        if q > 0:
            out.append(dataclasses.replace(
                o, qty=q, reason=f"{o.reason}; opening scaled x{f:.4f} to buying power at send"))
    after = gt.buying_power_needed(out, positions, closes)
    if after > bp:
        raise FitError(f"the fitted orders still need ${after:,.2f} of buying power, above "
                       f"${bp:,.2f}; refusing rather than send them")
    open_after = sum(o.qty * closes[o.symbol] for o in out if opens[o.client_order_id])
    rec.update(need_usd_after=round(after, 2), opening_notional_usd_after=round(open_after, 2),
               opening_kept=round(open_after / open_usd, 6) if open_usd else 1.0,
               factor=round(f, 6), binding=BINDING, orders_out=len(out), scaled=scaled,
               kept=round(sum(o.qty * closes[o.symbol] for o in out) / traded, 6) if traded else 1.0)
    return tuple(out), rec


def line(rec: dict) -> str:
    """The session log's line for a fit record."""
    if rec["binding"] is None:
        return (f"  BUYING POWER: the openings need ${rec['need_usd']:,.2f}, within "
                f"{rec['fit_fraction']:.0%} of ${rec['buying_power']:,.2f}; nothing scaled")
    return (f"  BUYING POWER SCALED: the openings needed ${rec['need_usd']:,.2f} against "
            f"{rec['fit_fraction']:.0%} of ${rec['buying_power']:,.2f}; every opening order "
            f"x{rec['factor']:.4f} (rounded down), closing orders in full: {rec['orders_out']} of "
            f"{rec['orders_in']} orders go, ${rec['need_usd_after']:,.2f} needed, "
            f"{100 * rec['opening_kept']:.1f}% of the opening notional kept")
