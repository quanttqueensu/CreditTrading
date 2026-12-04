"""A book whose record moved to the IBKR twin (team lead 2026-11-30/12-01: every paper book from 2026-12-02,
"the site shows IBKR's numbers, not Alpaca's", and "Yes, same release" for the latest-session panel).

WHY (the audit of 2026-11-30): once the collector opened a book's IBKR segment, the exporter kept only that
segment's rows, the portfolio found no row before the record's start, and every switched book was left out of
the page for good; and a switched session read UNMEASURED, "which this page does not read yet". Every number
below is invented. The FILE SHAPES are the runners' own: eod_equity.csv and eod_equity_sources.json as
quantt/collect/collect.py `_eod_by_source` writes them, and the twin's day directory (verify.json,
ledger_before.json, STARTED, prints.json) as quantt/twin/verify.py `_verify` and quantt/twin/run.py
`_transmit` write them.
"""
import datetime as dt
import json

import pytest

from dashboard import build as B, export as E, snapshot as S

NOW = dt.datetime(2026, 12, 2, 23, 30, tzinfo=dt.timezone.utc)
SWITCH = "2026-12-02"
ALPACA_DAYS = ("2026-11-21", "2026-11-24", "2026-11-25", "2026-11-27", "2026-11-30", "2026-12-01")
CAPITAL = {"cef": 100000.0, "c4": 100000.0, "events": 170500.0}
# The twin's ledger value of each slug (cash + shares x official close) after each session.
PNL = {"2026-12-01": {"cef": 150.0, "c4": -20.0, "events/a": 30.0, "events/b": 5.0, "legacy": 0.0},
       "2026-12-02": {"cef": 400.0, "c4": 10.0, "events/a": 50.0, "events/b": -5.0, "legacy": 0.0}}
SYMBOLS = ("AAA", "BBB", "CCC", "DDD", "EEE", "ZZZ")
# The cef slug before 2 Dec, its targets, and what was booked: AAA in full, CCC in part, DDD not at all.
BEFORE = {"cef": {"shares": {"AAA": 100, "BBB": -50, "DDD": 30}, "cash": -500.0, "stale_sessions": 0},
          "c4": {"shares": {"EEE": 10}, "cash": -100.0, "stale_sessions": 0},
          "events/a": {"shares": {"AAA": -20}, "cash": 230.0, "stale_sessions": 0},
          "legacy": {"shares": {"ZZZ": 5}, "cash": 0.0, "stale_sessions": 0}}
TARGETS = {"cef": {"AAA": 150, "BBB": -50, "CCC": 40}, "c4": {"EEE": 10},
           "events/a": {"AAA": -20, "CCC": -10}, "events/b": {"EEE": 4}}
BOOKINGS = [{"slug": "cef", "symbol": "AAA", "shares": 50, "price": 10.0, "kind": "fill"},
            {"slug": "cef", "symbol": "CCC", "shares": 10, "price": 5.0, "kind": "fill"},
            {"slug": "events/a", "symbol": "CCC", "shares": -10, "price": 5.0, "kind": "cross"},
            {"slug": "events/b", "symbol": "EEE", "shares": 4, "price": 7.0, "kind": "fill"}]
CLOSES = {"AAA": 10.0, "BBB": 20.0, "CCC": 5.0, "DDD": 2.0, "EEE": 7.0, "ZZZ": 1.0}


def mine(book, pnl):
    return sum(v for s, v in sorted(pnl.items()) if (s == book if book != "events" else s.startswith("events/")))


def write(p, obj):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(obj if isinstance(obj, str) else json.dumps(obj))


def broker(book):
    b = {"name": "ibkr", "from": SWITCH, "session_date": SWITCH, "capital_usd": CAPITAL[book]}
    return b


def twin_verify(day, started=True, ok=True):
    v = {"session_date": day, "ok": ok, "reason": "x", "started": started, "ledger_applied": started,
         "read_at": f"{day}T17:45:10.250000-05:00", "slug_pnl": PNL[day],
         "slug_day_change": {s: None for s in PNL[day]}, "alpaca": {}}
    if started:
        v.update(fills_by_symbol={"AAA": {"shares": 50, "avg_price": 10.0}}, bookings=BOOKINGS,
                 positions_after={"AAA": 130, "BBB": -50}, official_closes=CLOSES, official_close_gaps={},
                 scores={}, fails=[], notes=["a note naming AAA"])
    else:
        v["recorded"] = True
    return v


@pytest.fixture
def state(tmp_path):
    st = tmp_path / "quantt_state"
    for book in ("cef", "c4", "events"):
        d = st / book
        write(d / ALPACA_DAYS[0] / "STARTED", "{}")
        eq = CAPITAL[book] + 1234.0                     # Alpaca's account: another level, never the base
        rows = [(ALPACA_DAYS[0], eq, None)] + [(x, eq + 7 * i, 7.0) for i, x in enumerate(ALPACA_DAYS[1:], 1)]
        ch = mine(book, PNL[SWITCH]) - mine(book, PNL["2026-12-01"])
        rows.append((SWITCH, CAPITAL[book] + mine(book, PNL[SWITCH]), ch))
        write(d / "eod_equity.csv", "date,equity,change_usd,read_at_utc\n" + "".join(
            f"{a},{b!r},{'' if c is None else f'{c:.2f}'},2026-12-02T23:10:00+00:00\n" for a, b, c in rows))
        write(d / "eod_equity_sources.json", {"file": "eod_equity.csv", "segments": [
            {"source": "alpaca_eod_history", "label": "Alpaca end-of-day history", "first": ALPACA_DAYS[0],
             "last": "2026-12-01", "opened_utc": None},
            {"source": "ibkr_twin_ledger", "label": "capital plus the IBKR twin ledger P&L", "first": SWITCH,
             "last": None, "opened_utc": "2026-12-02T23:10:00+00:00", "book": book,
             "capital_usd": CAPITAL[book], "twin_state_dir": "/home/quantt/quantt_state/twin",
             "traded_sessions": [SWITCH]}]})
        write(d / SWITCH / "plan.json", {"book": book, "session_date": SWITCH, "asof": "2026-12-01",
                                         "broker": broker(book)})
        stand_down = f"AT IBKR: this book trades at IBKR from {SWITCH}; nothing was sent from Alpaca"
        if book == "events":
            write(d / SWITCH / "verify.json", {"session_date": SWITCH, "book": "events", "ok": True,
                                               "reason": stand_down, "orders": [], "fills": [], "problems": [],
                                               "fails": [], "notes": [], "ledger_applied": False,
                                               "read_at": "2026-12-02T17:35:01-05:00", "broker": broker(book)})
        else:
            write(d / SWITCH / "reconcile.json", {"verdict": f"{SWITCH} PASS {book} {stand_down}",
                                                  "read_at": "2026-12-02T17:30:01-05:00", "started": False,
                                                  "broker": broker(book)})
    tw = st / "twin"
    write(tw / "2026-12-01" / "verify.json", twin_verify("2026-12-01"))
    write(tw / "2026-12-01" / "ledger_before.json", {"version": 1, "session": "2026-11-30", "sleeves": BEFORE})
    write(tw / SWITCH / "verify.json", twin_verify(SWITCH))
    write(tw / SWITCH / "ledger_before.json", {"version": 1, "session": "2026-12-01", "sleeves": BEFORE})
    write(tw / SWITCH / "STARTED", {"plan_sha": "x", "session_date": SWITCH, "written_utc": "2026-12-02T20:30:00Z",
                                    "slugs": [{"slug": s, "action": "decided", "why": "", "targets": t, "dropped": []}
                                              for s, t in TARGETS.items()], "orders": []})
    write(tw / SWITCH / "prints.json", {"prices": CLOSES, "gaps": {}})
    return st


def snap_of(st):
    return E.export(st, None, NOW)


def book(snap, name):
    return next(b for b in snap["books"] if b["name"] == name)


# ------------------------------------------------------------------ (a) the record --

def test_a_book_whose_record_moved_to_ibkr_is_in_the_portfolio_from_its_first_ibkr_session(state):
    """The audit's scenario: on 4443e12 every switched book was BLOCKED ("no row before the first send")."""
    snap = snap_of(state)
    pf = B.portfolio(snap)
    assert pf["blocked"] == [] and pf["excluded"] == [], (pf["blocked"], pf["excluded"])
    assert [x["b"]["name"] for x in pf["books"]] == ["cef", "c4", "events"]
    for x in pf["books"]:
        assert x["first"] == SWITCH and x["base"] == "2026-12-01"
        assert [r["date"] for r in x["rows"]] == ["2026-12-01", SWITCH]       # no Alpaca row in the record
    assert pf["first"] == SWITCH and [d for d, _, _ in pf["dated"]] == [SWITCH]


def test_the_base_row_is_the_ledgers_value_at_the_close_before_never_alpacas(state):
    o = book(snap_of(state), "cef")["official"]
    rows = o["value"]["rows"]
    assert rows[0] == {"date": "2026-12-01", "equity": CAPITAL["cef"] + PNL["2026-12-01"]["cef"], "change_usd": None}
    assert rows[1]["date"] == SWITCH and rows[1]["change_usd"] == pytest.approx(250.0)
    assert o["value"]["record_source"] == "ibkr_twin_ledger" and o["value"]["since"] == SWITCH
    assert o["value"]["earlier"] == [{"record_source": "alpaca_eod_history", "first": ALPACA_DAYS[0],
                                      "last": "2026-12-01"}]
    assert "the 6 earlier row(s) are the Alpaca record and are not joined" in o["source"]
    # The portfolio's P&L for 2 Dec is the ledger's own change, never a difference against Alpaca's level.
    pf = B.portfolio(snap_of(state))
    assert pf["dated"][0][2] == pytest.approx(250.0 + 30.0 + 10.0)


def test_the_page_says_ibkr_from_the_switch_and_names_no_other_source(state):
    """Team lead 2026-12-03, "make our site only ibkr pnl": the Alpaca record is not named on the page."""
    h = B.render(snap_of(state))
    assert ("From 2 Dec 2026 the figures for every book are the record at Interactive Brokers (IBKR) paper trading"
            in h)
    assert "Alpaca" not in h and "earlier record" not in h
    assert "Not included" not in h


def test_before_its_first_ibkr_row_lands_the_book_is_left_out_and_its_start_named(state):
    """The collector opens the segment before the twin's 17:45 verify exists, with no row for that session."""
    for b in ("cef", "c4", "events"):
        p = state / b / "eod_equity.csv"
        p.write_text("".join(ln + "\n" for ln in p.read_text().splitlines() if not ln.startswith(SWITCH)))
    snap = snap_of(state)
    o = book(snap, "cef")["official"]
    assert o["value"]["record_source"] == "alpaca_eod_history" and o["value"]["next_from"] == SWITCH
    assert o["value"]["rows"][-1]["date"] == "2026-12-01" and "has no row yet" in o["source"]
    # IBKR only (team lead 2026-12-03): until the first IBKR row lands each book is left out, never shown
    # on its Alpaca record, and the page says when its record begins.
    pf = B.portfolio(snap)
    assert pf["books"] == [] and [(b["name"], why) for b, why in pf["excluded"]] == \
        [(n, B.NOT_AT_IBKR) for n in ("cef", "c4", "events")]
    h = B.render(snap)
    assert "its record at Interactive Brokers (IBKR) begins 2 Dec 2026; it is shown from its first row" in h
    assert "Alpaca" not in h


def test_without_the_first_ibkr_rows_change_the_base_is_unknown_and_the_record_is_unmeasured(state):
    p = state / "cef" / "eod_equity.csv"
    p.write_text(p.read_text().replace(f"{SWITCH},100400.0,250.00", f"{SWITCH},100400.0,"))
    o = book(snap_of(state), "cef")["official"]
    assert S.UNMEASURED in o and "has no change_usd, so the record's base is not known" in o[S.UNMEASURED]


def test_without_a_closed_segment_before_it_the_base_session_is_unknown(state):
    p = state / "cef" / "eod_equity_sources.json"
    d = json.loads(p.read_text())
    d["segments"] = d["segments"][1:]
    p.write_text(json.dumps(d))
    o = book(snap_of(state), "cef")["official"]
    assert S.UNMEASURED in o and "no closed segment ends before 2026-12-02" in o[S.UNMEASURED]


# ------------------------------------------------------------------ (b) the session --

def test_a_switched_session_reads_its_verdict_positions_and_orders_from_the_twins_record(state):
    """On 4443e12: UNMEASURED, "which this page does not read yet"."""
    s = book(snap_of(state), "cef")["session"]
    assert s["label"] == "broker-confirmed" and s["read_at"] == "2026-12-02T22:45:10Z"
    assert s["source"].startswith("twin/2026-12-02/verify.json (the IBKR twin's verify")
    v = s["value"]
    eq = CAPITAL["cef"] + PNL[SWITCH]["cef"]
    assert v["date"] == SWITCH and v["verdict"] == "PASS" and v["n_notes"] == 0
    # after: AAA 150 x 10, BBB -50 x 20, CCC 10 x 5, DDD 30 x 2 (the cef slug only: not c4, events or legacy)
    assert v["positions"] == {"n": 4, "n_long": 3, "n_short": 1, "n_unpriced": 0, "gross_usd": 2610.0,
                              "net_usd": 610.0, "gross_x": 2610.0 / eq, "net_x": 610.0 / eq}
    # wanted AAA +50 (booked 50), CCC +40 (booked 10), DDD -30 (booked 0): shares 60 of 120
    assert v["orders"] == {"n": 3, "n_filled": 1, "n_partial": 1, "n_unfilled": 1, "fill_rate_shares": 0.5}
    assert v["equity_snapshot"]["equity"] == eq and v["equity_snapshot"]["change_usd"] == pytest.approx(250.0)
    assert v["record_source"] == "ibkr_twin_ledger"


def test_the_event_books_session_sums_its_sleeve_slugs(state):
    v = book(snap_of(state), "events")["session"]["value"]
    # events/a: AAA -20, then a CCC -10 cross; events/b: EEE +4 from nothing
    assert v["positions"]["n"] == 3 and v["positions"]["n_long"] == 1 and v["positions"]["n_short"] == 2
    assert v["orders"] == {"n": 2, "n_filled": 2, "n_partial": 0, "n_unfilled": 0, "fill_rate_shares": 1.0}
    assert v["equity_snapshot"]["equity"] == CAPITAL["events"] + 45.0
    assert v["equity_snapshot"]["change_usd"] == pytest.approx(10.0)


def test_the_twins_fail_or_the_books_own_stand_down_fail_reads_fail(state):
    p = state / "twin" / SWITCH / "verify.json"
    v = json.loads(p.read_text())
    v.update(ok=False, fails=["the send stopped: 1 sent of 3"])
    p.write_text(json.dumps(v))
    s = book(snap_of(state), "cef")["session"]["value"]
    assert s["verdict"] == "FAIL" and s["n_notes"] == 1
    v.update(ok=True, fails=[])
    p.write_text(json.dumps(v))
    r = state / "events" / SWITCH / "verify.json"
    ev = json.loads(r.read_text())
    ev.update(ok=False, problems=["Alpaca holds an order for this day"])
    r.write_text(json.dumps(ev))
    s = book(snap_of(state), "events")["session"]["value"]
    assert s["verdict"] == "FAIL" and s["n_notes"] == 1


def test_a_session_the_twin_has_not_verified_yet_is_unmeasured_naming_the_file(state):
    (state / "twin" / SWITCH / "verify.json").unlink()
    s = book(snap_of(state), "c4")["session"]
    assert s == {S.UNMEASURED: "c4/2026-12-02 at IBKR: twin/2026-12-02/verify.json is not there"}


def test_a_session_the_twin_could_not_book_is_unmeasured(state):
    p = state / "twin" / SWITCH / "verify.json"
    p.write_text(json.dumps({"session_date": SWITCH, "ok": False, "reason": "x", "started": True,
                             "ledger_applied": False, "problems": ["AAA: IBKR holds +1"], "read_at": NOW.isoformat()}))
    s = book(snap_of(state), "cef")["session"]
    assert S.UNMEASURED in s and "did not book this session" in s[S.UNMEASURED]


def test_a_held_name_without_a_close_is_unmeasured_and_is_not_named(state):
    p = state / "twin" / SWITCH / "verify.json"
    v = json.loads(p.read_text())
    v["slug_pnl"]["cef"] = None
    p.write_text(json.dumps(v))
    s = book(snap_of(state), "cef")["session"]
    assert S.UNMEASURED in s and "a held name had no official close" in s[S.UNMEASURED]
    assert not any(sym in s[S.UNMEASURED] for sym in SYMBOLS)


def test_a_capital_that_disagrees_with_the_record_is_unmeasured(state):
    p = state / "cef" / SWITCH / "plan.json"
    d = json.loads(p.read_text())
    d["broker"]["capital_usd"] = 90000.0
    p.write_text(json.dumps(d))
    s = book(snap_of(state), "cef")["session"]
    assert S.UNMEASURED in s and "the capital disagrees" in s[S.UNMEASURED]


def test_a_session_with_no_send_holds_the_last_booked_shares_at_that_days_prints(state):
    """No set went (the twin recorded the day): holdings are those after the newest booked session."""
    d3 = "2026-12-03"
    PNL[d3] = dict(PNL[SWITCH])
    try:
        rec = twin_verify(d3, started=False)
        write(state / "twin" / d3 / "verify.json", rec)
        write(state / "twin" / d3 / "prints.json", {"prices": CLOSES, "gaps": {}})
        write(state / "cef" / d3 / "plan.json", {"book": "cef", "broker": broker("cef")})
        write(state / "cef" / d3 / "reconcile.json", {"verdict": f"{d3} PASS cef AT IBKR", "broker": broker("cef")})
        v = book(snap_of(state), "cef")["session"]["value"]
    finally:
        del PNL[d3]
    assert v["date"] == d3 and v["positions"]["n"] == 4 and v["positions"]["gross_usd"] == 2610.0
    assert v["orders"] == {"n": 0, "n_filled": 0, "n_partial": 0, "n_unfilled": 0, "fill_rate_shares": None}
    assert v["equity_snapshot"]["change_usd"] == pytest.approx(0.0)


def test_nothing_per_name_reaches_the_snapshot(state):
    snap = snap_of(state)
    assert E.check(snap) == [], E.check(snap)
    text = json.dumps(snap)
    for sym in SYMBOLS:
        assert f'"{sym}"' not in text and f" {sym} " not in text, sym
    for leak in ("/home/", "a note naming", "slug_pnl\": {", "bookings", "positions_after", "fills_by_symbol"):
        assert leak not in text, leak


# ------------------------------------------------------------------ the runners' own names --

def test_the_names_the_exporter_copies_are_the_runners():
    """The exporter imports only the standard library, so it copies these; a rename in a runner fails here."""
    from quantt.session import switch as sw
    from quantt.twin import config as tc
    assert (E.SOURCES_FILE, E.SOURCE_TWIN, E.SOURCE_ALPACA, E.EVENTS_PREFIX) == \
        (sw.SOURCES_FILE, sw.SOURCE_TWIN, sw.SOURCE_ALPACA, sw.EVENTS_PREFIX)
    assert E.TWIN_DIR == tc.STATE_DIR_NAME == sw.TWIN_STATE_DIR_NAME
    assert B.IBKR_SOURCE == sw.SOURCE_TWIN
    for book in ("cef", "c4", "events"):
        for slug in ("cef", "c4", "events/a", "events/", "legacy", "eventsx"):
            assert E._book_slug(book, slug) == sw.is_book_slug(book, slug), (book, slug)


# ------------------------------------------------------- the Event Book's strategies at IBKR --
# Team lead 2026-12-03, "make our site only ibkr pnl": the strategies come from the twin's records, from the
# book's first IBKR session, never from the Alpaca-era sleeve_scores.csv. On the twin's ledger values, as
# the record is (release check of 3bab8b8: summed day changes stuck on an unbooked session or a new slug).
# In this world events/a is worth 30 at 1 Dec (the base) and 50 at 2 Dec, events/b 5 and -5: +20 and -10,
# which add up to the Event Book's +10 on 2 Dec.

def _patch_verify(state, day, **kw):
    p = state / "twin" / day / "verify.json"
    p.write_text(json.dumps({**json.loads(p.read_text()), **kw}))


def _add_session(state, day, levels, booked):
    """A later twin session with these events ledger values, and the collector's record row for it."""
    v = twin_verify(SWITCH, started=booked)
    v.update(session_date=day, slug_pnl={"cef": 400.0, "c4": 10.0, "legacy": 0.0, **levels})
    if booked:
        v["bookings"] = []
        write(state / "twin" / day / "ledger_before.json", {"version": 1, "session": SWITCH, "sleeves": BEFORE})
    write(state / "twin" / day / "verify.json", v)
    p = state / "events" / "eod_equity.csv"
    eq = CAPITAL["events"] + sum(levels.values())
    ch = sum(levels.values()) - mine("events", PNL[SWITCH])
    p.write_text(p.read_text() + f"{day},{eq!r},{ch:.2f},2026-12-04T23:10:00+00:00\n")


def test_the_event_books_strategies_are_the_twins_from_its_first_ibkr_session(state):
    (state / "events" / "sleeve_scores.csv").write_text("date,slug,pnl,day_change,n_names,capital_usd\n"
                                                         "2026-12-01,a,999,999,9,50000\n")   # Alpaca's: never read
    r = book(snap_of(state), "events")["sleeves"]
    assert r["label"] == "broker-confirmed" and r["value"]["since"] == SWITCH
    # events/a: AAA -20 before, CCC -10 crossed in: 2 names; events/b: EEE 4 filled: 1 name. 1 Dec is the base.
    assert r["value"]["rows"] == [
        {"slug": "a", "date": SWITCH, "pnl": 20.0, "day_change": 20.0, "n_names": 2, "capital_usd": None},
        {"slug": "b", "date": SWITCH, "pnl": -10.0, "day_change": -10.0, "n_names": 1, "capital_usd": None}]
    h = B.render(snap_of(state))
    assert "Event Book: P&amp;L by strategy at IBKR since 2 Dec 2026" in h
    assert "+$20 · 2 names" in h and "−$10 · 1 name" in h and "999" not in h


def test_strategies_that_do_not_add_up_to_the_record_are_unmeasured(state):
    _patch_verify(state, SWITCH, slug_pnl={**PNL[SWITCH], "events/a": 55.0})
    r = book(snap_of(state), "events")["sleeves"]
    assert "the strategies' P&L since 2026-12-02 adds up to 15.00 and the book's record says 10.00" in r[E.S.UNMEASURED]


def test_a_strategy_the_twin_could_not_value_is_not_measured_never_zero_and_only_that_session(state):
    _patch_verify(state, SWITCH, slug_pnl={**PNL[SWITCH], "events/b": None})
    r = book(snap_of(state), "events")["sleeves"]
    assert {x["slug"]: x["pnl"] for x in r["value"]["rows"]} == {"a": 20.0, "b": None}
    assert "not measured · 1 name" in B.render(snap_of(state))
    _add_session(state, "2026-12-03", {"events/a": 52.0, "events/b": -4.0}, booked=True)
    rows = book(snap_of(state), "events")["sleeves"]["value"]["rows"]
    assert [(x["slug"], x["pnl"], x["day_change"]) for x in rows if x["date"] == "2026-12-03"] == \
        [("a", 22.0, 2.0), ("b", -9.0, None)]


def test_a_session_recorded_but_not_booked_and_a_strategy_that_begins_later_are_read(state):
    """Release check of 3bab8b8: the twin records a session it did not send (nothing to send, a halt) with
    its ledger values and no ledger_before.json; a strategy the base did not list starts at 0."""
    _add_session(state, "2026-12-03", {"events/a": 48.0, "events/b": -5.0, "events/c": 7.0}, booked=False)
    r = book(snap_of(state), "events")["sleeves"]
    got = {(x["date"], x["slug"]): (x["pnl"], x["day_change"], x["n_names"]) for x in r["value"]["rows"]}
    assert got[("2026-12-03", "a")] == (18.0, -2.0, 2)        # the names held are 2 Dec's, the booked session
    assert got[("2026-12-03", "b")] == (-10.0, 0.0, 1)
    assert got[("2026-12-03", "c")] == (7.0, 7.0, 0)


def test_a_twin_session_newer_than_the_record_waits_for_its_row(state):
    write(state / "twin" / "2026-12-03" / "STARTED", "{}")
    write(state / "twin" / "2026-12-03" / "verify.json", {**twin_verify(SWITCH), "session_date": "2026-12-03"})
    assert {x["date"] for x in book(snap_of(state), "events")["sleeves"]["value"]["rows"]} == {SWITCH}


def test_a_ledger_row_without_its_share_table_is_unmeasured_never_no_names(state):
    p = state / "twin" / SWITCH / "ledger_before.json"
    led = json.loads(p.read_text())
    led["sleeves"]["events/a"] = {"cash": 230.0, "stale_sessions": 0}
    p.write_text(json.dumps(led))
    r = book(snap_of(state), "events")["sleeves"]
    assert "a ledger row of this book has no share table" in r[E.S.UNMEASURED]


def test_before_its_record_moves_to_ibkr_the_event_book_has_no_strategy_figures(state):
    (state / "events" / "eod_equity_sources.json").unlink()
    assert book(snap_of(state), "events")["sleeves"] == {"absent": "the book's record at IBKR has not begun"}
