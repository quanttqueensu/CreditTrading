"""The events book's buying-power fit at SEND, end to end against test_run's fake Alpaca.

THE RULING (team lead, 2026-11-25, "1.8x + send scales to buying power"): a set short of
Alpaca's buying power has its OPENING orders scaled, instead of being refused whole; closing
orders are never scaled; the ledger stays exact. `execution.bp_shortfall = "scale"` in the
book file; absent, the send refuses as before (quantt/sleeves/run.py, BUYING POWER AT SEND;
quantt/sleeves/fit.py). The pure fit is tested in test_fit.py; byte-for-byte equality with
the key absent is pinned in test_bp_shortfall_noop.py.

Two later rulings (team lead, 2026-11-25): "Keep 3% spare", the fit sizes the openings to
`execution.bp_fit_fraction` (0.97) of the live buying power, never all of it; and "Flag as WATCH
under 50% kept", VERIFY's line reads WATCH, not PASS, when the fit sent under half the opening
notional (exit code and `ok` unchanged), and MISSED only when nothing was sent.

This file imports nothing that b4d4954 lacks, so it runs against that code: there each test
that names a new behaviour fails for the behaviour (the set is refused, a NaN buying power is
sent on, a set within 3% of the buying power is sent in full, nothing is recorded, the verdict
reads PASS), not for a missing import.

The fixture world (test_run.w): sleeve a wants AAA +50 ($20) and IWM -4 ($250), sleeve b
wants BBB +20 ($50) and IWM -4. The net orders are AAA buy 50, BBB buy 20, IWM sell 8, which
need 1,000 + 1,000 + 8 x 250 x 1.03 = $4,060 of buying power by the gate's own estimate
(`gate.buying_power_needed`: a short at 1.03x). Synthetic data tests the code, never a claim
about the market.
"""
import json
import math

import pytest

from quantt.session import gate as gt
from quantt.session import run as core
from quantt.sleeves import config, ledger
from quantt.sleeves import run as sr
from quantt.sleeves.tests.test_run import (BOOK, F, NXT, arm, conserved, decide_next, do_plan, do_send,
                                           do_verify, led, read, set_book, w)  # noqa: F401 (w is a fixture)

NEED = 1000.0 + 1000.0 + 8 * 250.0 * gt.SHORT_ORDER_BP_MULTIPLIER
SPARE = 0.97                           # the ruled bp_fit_fraction, written into the fixture book
OPENING = 1000.0 + 1000.0 + 8 * 250.0  # the opening notional at the closes (no 1.03 on the short)


def scale_on(w, **over):
    set_book(w, execution={**BOOK["execution"], "bp_shortfall": "scale", "bp_fit_fraction": SPARE}, **over)


def verdict_line(w):
    return [ln for ln in w.out.getvalue().splitlines() if ln.startswith(f"{F} ")][-1]


def sent(w):
    return sorted((s["symbol"], s["side"], s["qty"]) for s in w.c.submitted)


# ---------------------------------------------------------------- the fit at SEND

def test_a_set_short_of_buying_power_is_scaled_not_refused_and_the_ledger_equals_the_broker(w):
    """The ruling's case. Half the buying power the set needs: every opening order is scaled by
    one factor f = 0.97 x 2,030 / 4,060 and rounded DOWN (AAA 24, BBB 9, IWM 3), the set goes,
    and VERIFY books the smaller fills so the sleeves sum to the broker in every symbol. IWM's
    3 shares are split between a and b, who each wanted 4: 1 each pro rata, the odd share to
    the larger remainder, tied, so to the slug that sorts first (ledger.allocate). It sent
    $1,680 of $4,000 opening notional, 42%: under half, so the line reads WATCH, exit 0."""
    scale_on(w)
    arm(w)
    assert do_plan(w) == core.EXIT_PLANNED
    w.c.acct["buying_power"] = 2030.0
    assert do_send(w) == core.EXIT_SENT
    assert sent(w) == [("AAA", "buy", 24), ("BBB", "buy", 9), ("IWM", "sell", 3)]
    s = read(w.day / "send.json")
    assert s["exit"] == "SENT" and s["refusals"] == []
    bp = s["bp_scale_at_send"]
    assert bp["binding"] == "buying_power" and bp["buying_power"] == 2030.0
    assert bp["need_usd"] == pytest.approx(NEED) and bp["need_usd_after"] <= SPARE * 2030.0
    assert (bp["fit_fraction"], bp["target_usd"]) == (SPARE, round(SPARE * 2030.0, 2))
    assert bp["factor"] == pytest.approx(SPARE * 2030.0 / NEED, abs=1e-6)
    assert (bp["opening_notional_usd"], bp["opening_notional_usd_after"]) == (OPENING, 1680.0)
    assert bp["opening_kept"] == pytest.approx(0.42)
    assert (bp["orders_in"], bp["orders_out"]) == (3, 3)
    assert {cid.split("-")[2]: pair for cid, pair in bp["scaled"].items()} == {
        "AAA": [50, 24], "BBB": [20, 9], "IWM": [8, 3]}
    assert read(w.day / "STARTED")["bp_scale_at_send"] == bp
    assert do_verify(w) == sr.VERIFY_PASS                      # WATCH exits as PASS does
    book = conserved(w)                        # the ledger's shares sum to the broker's, symbol by symbol
    assert ledger.shares_of(book) == {"a": {"AAA": 24, "IWM": -2}, "b": {"BBB": 9, "IWM": -1}}
    v = read(w.day / "verify.json")
    assert v["ok"] and v["ledger_applied"] and any("buying power scaled" in n for n in v["notes"])
    assert len(v["watch"]) == 1 and "42.0% of the opening notional" in v["watch"][0]
    assert verdict_line(w).startswith(f"{F} WATCH events WATCH: the buying-power fit sent 42.0%")


def test_closing_orders_are_never_scaled(w):
    """Second session: sleeve a drops AAA (a closing sell of 50) and b doubles up (opening BBB
    +20 and IWM -4 more), with half the buying power the openings need. The sell goes in full;
    only the openings shrink. IWM: a holds -4 and wants -4 (no change), so b gets the 1 share."""
    arm(w)
    assert (do_plan(w), do_send(w), do_verify(w)) == (core.EXIT_PLANNED, core.EXIT_SENT, sr.VERIFY_PASS)
    scale_on(w)
    decide_next(w, a={"IWM": -0.1}, b={"BBB": 0.2, "IWM": -0.2})
    assert do_plan(w, NXT) == core.EXIT_PLANNED
    need = 1000.0 + 4 * 250.0 * gt.SHORT_ORDER_BP_MULTIPLIER          # the closing sell counts zero
    w.c.acct["buying_power"] = need / 2
    n = len(w.c.submitted)
    assert do_send(w, NXT) == core.EXIT_SENT
    second = sorted((s["symbol"], s["side"], s["qty"]) for s in w.c.submitted[n:])
    assert second == [("AAA", "sell", 50), ("BBB", "buy", 9), ("IWM", "sell", 1)]
    bp = read(w.state / str(NXT) / "send.json")["bp_scale_at_send"]
    assert sorted(cid.split("-")[2] for cid in bp["scaled"]) == ["BBB", "IWM"]   # AAA is not in it
    assert bp["opening_notional_usd"] == 2000.0                                  # the sell is not opening
    assert do_verify(w, NXT) == sr.VERIFY_PASS
    book = conserved(w)
    assert ledger.shares_of(book) == {"a": {"IWM": -4}, "b": {"BBB": 29, "IWM": -5}}


def test_without_the_key_a_set_short_of_buying_power_is_still_refused_whole(w):
    """Absent is today's send: refused at gate 8, nothing sent, nothing new in any record."""
    arm(w)
    do_plan(w)
    w.c.acct["buying_power"] = 2030.0
    assert do_send(w) == core.EXIT_REFUSED and "[exposure]" in w.out.getvalue()
    assert w.c.submitted == [] and not (w.day / "STARTED").exists()
    assert "bp_scale_at_send" not in read(w.day / "send.json")
    assert "bp_scale" not in read(w.day / "plan.json")


@pytest.mark.parametrize("bad", [math.nan, -1.0, math.inf])
def test_a_buying_power_the_fit_cannot_use_refuses_naming_it(w, bad):
    """No silent fallback. b4d4954's gate compared `need > nan`, which is False, and sent the
    set; the fit refuses and names the field. (A buying_power MISSING from the account is the
    client's refusal: AlpacaClient.account() requires the field and raises naming it.)"""
    scale_on(w)
    arm(w)
    do_plan(w)
    w.c.acct["buying_power"] = bad
    assert do_send(w) == core.EXIT_REFUSED
    text = w.out.getvalue()
    assert "buying-power fit" in text and "buying_power" in text
    assert w.c.submitted == [] and not (w.day / "STARTED").exists()
    s = read(w.day / "send.json")
    assert "error" in s["bp_scale_at_send"] and any("buying_power" in r["detail"] for r in s["refusals"])


def test_a_fit_that_leaves_nothing_is_a_missed_day_and_says_why(w):
    """No buying power at all and every order opening: the fit sends nothing, and VERIFY reads
    the day as MISSED, naming the fit (the core's `_fit_emptied`), not as a day with nothing to do."""
    scale_on(w)
    arm(w)
    do_plan(w)
    w.c.acct["buying_power"] = 0.0
    assert do_send(w) == core.EXIT_NOTHING and w.c.submitted == []
    bp = read(w.day / "send.json")["bp_scale_at_send"]
    assert (bp["orders_in"], bp["orders_out"]) == (3, 0)
    assert do_verify(w) == sr.VERIFY_FAIL
    assert "MISSED: the buying-power fit at send left none" in read(w.day / "verify.json")["reason"]


def test_started_records_the_fit_before_the_first_order(w):
    scale_on(w)
    arm(w)
    do_plan(w)
    w.c.acct["buying_power"] = 2030.0
    seen = []
    w.c.on_submit = lambda: seen.append("bp_scale_at_send" in read(w.day / "STARTED"))
    assert do_send(w) == core.EXIT_SENT and seen == [True, True, True]


def test_a_set_within_the_buying_power_but_not_the_spare_is_scaled_to_97_percent(w):
    """"Keep 3% spare": the set needs $4,060 against $4,100 of buying power, which gate 8 passes
    and b4d4954 sent in full. Priced live, Alpaca could reject its last orders, so the fit sizes
    to 0.97 x 4,100 = $3,977: AAA 48, BBB 19, IWM 7. 96% of the opening notional went: PASS."""
    scale_on(w)
    arm(w)
    do_plan(w)
    w.c.acct["buying_power"] = 4100.0
    assert do_send(w) == core.EXIT_SENT
    assert sent(w) == [("AAA", "buy", 48), ("BBB", "buy", 19), ("IWM", "sell", 7)]
    bp = read(w.day / "send.json")["bp_scale_at_send"]
    assert bp["need_usd_after"] <= SPARE * 4100.0 and bp["binding"] == "buying_power"
    assert do_verify(w) == sr.VERIFY_PASS
    assert read(w.day / "verify.json")["watch"] == [] and verdict_line(w).startswith(f"{F} PASS events")
    conserved(w)


def test_a_set_that_needs_under_the_spare_goes_unscaled_and_the_record_says_so(w):
    scale_on(w)
    arm(w)
    do_plan(w)
    w.c.acct["buying_power"] = NEED / SPARE + 1.0
    assert do_send(w) == core.EXIT_SENT
    assert sent(w) == [("AAA", "buy", 50), ("BBB", "buy", 20), ("IWM", "sell", 8)]
    bp = read(w.day / "send.json")["bp_scale_at_send"]
    assert bp["binding"] is None and bp["scaled"] == {} and bp["opening_kept"] == 1.0
    assert do_verify(w) == sr.VERIFY_PASS and verdict_line(w).startswith(f"{F} PASS events")


def test_exactly_half_the_opening_notional_is_a_pass_and_under_half_a_watch(w):
    """The ruling's line is "under 50%": 0.97 x 2,100 / 4,060 sends AAA 25, BBB 10, IWM 4, which
    is $2,000 of $4,000, exactly half: PASS."""
    scale_on(w)
    arm(w)
    do_plan(w)
    w.c.acct["buying_power"] = 2100.0
    assert do_send(w) == core.EXIT_SENT
    assert sent(w) == [("AAA", "buy", 25), ("BBB", "buy", 10), ("IWM", "sell", 4)]
    assert read(w.day / "send.json")["bp_scale_at_send"]["opening_kept"] == 0.5
    assert do_verify(w) == sr.VERIFY_PASS and verdict_line(w).startswith(f"{F} PASS events")
    assert read(w.day / "verify.json")["watch"] == []


def test_a_watch_day_verified_again_still_reads_watch(w):
    scale_on(w)
    arm(w)
    do_plan(w)
    w.c.acct["buying_power"] = 2030.0
    do_send(w)
    assert do_verify(w) == sr.VERIFY_PASS
    assert do_verify(w) == sr.VERIFY_PASS
    assert verdict_line(w).startswith(f"{F} WATCH events already verified")


def test_a_fail_outranks_a_watch(w):
    """A partly filled order is a FAIL whatever the fit did; the watch item is still recorded."""
    scale_on(w)
    arm(w)
    do_plan(w)
    w.c.acct["buying_power"] = 2030.0
    w.c.fill_frac["AAA"] = 0.5
    do_send(w)
    assert do_verify(w) == sr.VERIFY_FAIL and verdict_line(w).startswith(f"{F} FAIL events")
    v = read(w.day / "verify.json")
    assert not v["ok"] and len(v["watch"]) == 1
    conserved(w)


def test_a_fit_record_with_no_readable_opening_kept_is_a_problem_not_a_pass(w):
    scale_on(w)
    arm(w)
    do_plan(w)
    w.c.acct["buying_power"] = 2030.0
    do_send(w)
    st = read(w.day / "STARTED")
    del st["bp_scale_at_send"]["opening_kept"]
    (w.day / "STARTED").write_text(json.dumps(st))
    assert do_verify(w) == sr.VERIFY_FAIL
    assert "opening_kept" in read(w.day / "verify.json")["reason"]
    assert not (w.state / "ledger.json").exists()


def test_without_the_key_verify_json_has_no_watch_and_reads_pass(w):
    arm(w)
    assert (do_plan(w), do_send(w), do_verify(w)) == (core.EXIT_PLANNED, core.EXIT_SENT, sr.VERIFY_PASS)
    assert "watch" not in read(w.day / "verify.json") and verdict_line(w).startswith(f"{F} PASS events")


# ---------------------------------------------------------------- VERIFY trusts only the record

def test_a_logged_quantity_the_fit_did_not_record_is_refused(w):
    scale_on(w)
    arm(w)
    do_plan(w)
    w.c.acct["buying_power"] = 2030.0
    do_send(w)
    log = w.day / "orders.jsonl"
    log.write_text(log.read_text().replace('"qty": 24', '"qty": 23'))
    assert do_verify(w) == sr.VERIFY_FAIL
    assert "not an order of the plan" in read(w.day / "verify.json")["reason"]
    assert not (w.state / "ledger.json").exists()


@pytest.mark.parametrize("edit", ["closing", "planned_qty", "not_smaller"])
def test_a_fit_record_that_does_not_describe_a_scaled_opening_order_is_refused(w, edit):
    """VERIFY reads STARTED's scaled quantities only where they describe what the fit may do."""
    arm(w)
    assert (do_plan(w), do_send(w), do_verify(w)) == (core.EXIT_PLANNED, core.EXIT_SENT, sr.VERIFY_PASS)
    scale_on(w)
    decide_next(w, a={"IWM": -0.1}, b={"BBB": 0.2, "IWM": -0.2})
    do_plan(w, NXT)
    w.c.acct["buying_power"] = 1015.0
    do_send(w, NXT)
    day = w.state / str(NXT)
    st = read(day / "STARTED")
    scaled = st["bp_scale_at_send"]["scaled"]
    aaa = next(c for c in st["client_order_ids"] if "-AAA-" in c)
    bbb = next(c for c in scaled if "-BBB-" in c)
    if edit == "closing":                       # claims the closing sell was scaled
        scaled[aaa] = [50, 25]
    elif edit == "planned_qty":
        scaled[bbb] = [21, 9]
    else:
        scaled[bbb] = [20, 20]
    (day / "STARTED").write_text(json.dumps(st))
    assert do_verify(w, NXT) == sr.VERIFY_FAIL
    assert "the record cannot be trusted" in read(day / "verify.json")["reason"]
    assert led(w)["session"] == str(F)          # the ledger was not booked past the first session


# ---------------------------------------------------------------- PLAN records, never applies

def test_plan_records_what_the_fit_would_do_and_its_orders_are_the_full_set(w):
    arm(w)
    w.c.acct["buying_power"] = 2030.0
    do_plan(w)
    off = read(w.day / "plan.json")
    assert "bp_scale" not in off
    assert any("buying power" in r["detail"] for r in off["would_refuse_at_send"])
    scale_on(w)
    do_plan(w)
    on = read(w.day / "plan.json")
    assert (on["plan_sha"], on["orders"], on["record_sha"]) == (off["plan_sha"], off["orders"], off["record_sha"])
    assert on["bp_scale"]["applied"] is False and on["bp_scale"]["binding"] == "buying_power"
    assert on["bp_scale"]["orders_in"] == 3
    assert not any("buying power" in r["detail"] for r in on["would_refuse_at_send"])
    assert "AT SEND, ON THIS READ, BUYING POWER SCALED" in w.out.getvalue()


# ---------------------------------------------------------------- the book file

@pytest.mark.parametrize("ex, why", [({"bp_shortfall": "trim"}, "bp_shortfall"),
                                     ({"bp_shortfal": "scale"}, "unknown key"),
                                     ({"bp_shortfall": "scale"}, "bp_fit_fraction is missing"),
                                     ({"bp_shortfall": "scale", "bp_fit_fraction": 0}, "bp_fit_fraction"),
                                     ({"bp_shortfall": "scale", "bp_fit_fraction": 1.5}, "bp_fit_fraction"),
                                     ({"bp_shortfall": "scale", "bp_fit_fraction": "0.97"}, "bp_fit_fraction"),
                                     ({"bp_shortfall": "scale", "bp_fit_fraction": math.nan}, "bp_fit_fraction")])
def test_a_bad_bp_shortfall_or_a_misspelt_execution_key_is_refused(tmp_path, ex, why):
    p = tmp_path / "events_sleeves.json"
    p.write_text(json.dumps({**BOOK, "execution": {**BOOK["execution"], **ex}}))
    with pytest.raises(config.ConfigError, match=why):
        config.load(p)


def test_absent_is_refuse_and_the_released_book_file_scales(tmp_path):
    p = tmp_path / "events_sleeves.json"
    p.write_text(json.dumps(BOOK))
    assert (config.load(p).bp_shortfall, config.load(p).bp_fit_fraction) == ("refuse", None)
    p.write_text(json.dumps({**BOOK, "execution": {**BOOK["execution"], "bp_fit_fraction": 0.5}}))
    assert config.load(p).bp_shortfall == "refuse"        # unread without "scale": a revert is safe
    released = config.load(sr.BOOK_PATH)
    assert (released.bp_shortfall, released.bp_fit_fraction) == ("scale", 0.97)
    note = json.loads(sr.BOOK_PATH.read_text())["execution"]["_bp_shortfall_note"]
    assert "Keep 3% spare" in note and "Flag as WATCH under 50% kept" in note
