"""The stale-NAV gate's `wait` mode: a repeated NAV waits through the evening, and from 06:00 the decide goes ahead as is.

THE RULINGS (team lead, 2026-11-24, by question prompts): "Wait on repeated NAVs"; at the
cutoff "Decide on it as is"; the cutoff "At the first morning slot, 06:00"; and for
CEFConnect "Stop reading it" (quantt/session/nav_gate.py, WAIT; the measurement is
results/ops/HEALTH_CHECK_2026-11-24.md §4). What each test pins:

  * a deployed name whose NAV dated D equals its previous NAV row DEFERS the decide (a
    gate-5 `data` refusal) before the cutoff, `wait_cutoff_at`: run.py's MORNING_FROM on the
    session date, the first morning-backstop slot;
  * at or after the cutoff every such name is DECIDED AS IS: no panel write, no hold, the
    sleeve called exactly as with the gate off, and the record notes any NAV that moved
    between the gate and the sleeve's read (`after_gate`; reviewer of dcb447f, item 4);
  * no `wait` gate reads CEFConnect, the core's included, so trigger 2 is off; a gate built
    with a reader (only tests build one) still keeps a verified genuine repeat;
  * before the cutoff it records first, and an error or a failed record stops the session;
    at or after it, both are recorded as UNMEASURED and the session goes on (reviewer of
    dcb447f, item 2);
  * the scheduler's slots: a day whose repeat never changes waits on the six evening slots,
    decides at 06:00 and sends once in the late window, on a 16:00 close, a 13:00 close and a
    Monday session (nothing runs from Saturday 01:00 to Monday 06:00);
  * with gate 5's missing-NAV hold: the hold keeps its 14:30 final check;
  * verify reads a day still deferred at the send as MISSED, a FAIL.
Every test here fails on b912a56, which has no `wait`. `report` and `on`, and the key absent,
are b912a56's byte for byte: test_rulings_20261124_noop.py.

Hermetic: test_nav_gate's synthetic panels, test_run's FakeClient, fixed clocks; netguard
refuses any socket.
"""
import datetime as dt
import json

import pandas as pd
import pytest

from quantt.session import nav_gate as ng
from quantt.session import run as rn
from quantt.session import verify as vf
from quantt.session.tests.test_nav_gate import (CC3, FINAL, NAVS, NOW, UNI3, UNI5,  # noqa: F401
                                                _noop, by_ticker, gate_for, nav_at, panel,
                                                plan_of, write_nav)
from quantt.session.tests.test_run import (ASOF, BOOK, CLOSES, D, EVE, LATE, SPEC, make,
                                           targets_book, to_send_time)

ET = rn.gt.ET
CUTOFF = ng.wait_cutoff_at(D, rn.MORNING_FROM)               # 06:00 on Tuesday 2026-09-29
LAST_EVENING = dt.datetime(2026, 9, 29, 0, 30, tzinfo=ET)    # the last evening slot


def no_reader_gate(tmp_path, p):
    """A `wait` gate as run.py builds every one since 2026-11-24: no CEFConnect reader."""
    return ng.PanelGate(nav_path=p, log_path=tmp_path / "nav_fallback_log.csv",
                        lock_path=tmp_path / ".fetch.lock", reader=None)


def wait_session(tmp_path, clock=EVE, **kw):
    """test_run's late-market session with a `wait` gate (no reader) on a tmp panel whose
    AAA, BBB and CCC NAVs dated ASOF repeat their previous rows."""
    kw.setdefault("execution", LATE)
    c, deps, state, seen, out = make(tmp_path, clock_ts=clock, now_utc=clock.astimezone(
        dt.timezone.utc), **kw)
    p = tmp_path / "cef_nav.parquet"
    write_nav(p, UNI3)
    deps.stale_nav, deps.nav_gate = ng.WAIT, no_reader_gate(tmp_path, p)
    calls = []

    def rec_targets(*a, **k):
        calls.append((a, k))
        return targets_book(*a)
    deps.targets = rec_targets
    return c, deps, state, calls, out, p


# ------------------------------------------------------------- the cutoff and the gate

def test_the_cutoff_is_the_first_morning_slot_and_one_constant():
    """06:00 ET on the session date, from run.MORNING_FROM, the scheduler's own morning start
    (one constant: the slot and the cutoff cannot drift apart); not the 14:30 final check."""
    assert CUTOFF == dt.datetime(2026, 9, 29, 6, 0, tzinfo=ET) == dt.datetime.combine(
        D, rn.MORNING_FROM, tzinfo=ET)
    assert rn.scheduled_slot(CUTOFF, D, ASOF) == "morning"
    assert rn.scheduled_slot(CUTOFF - dt.timedelta(minutes=30), D, ASOF) is None
    assert CUTOFF < ng.final_check_at(D, "16:00") and CUTOFF < ng.final_check_at(D, "13:00")


def test_wait_defers_on_every_repeat_with_no_reader_and_never_writes(tmp_path, panel):
    before = panel.read_bytes()
    g = no_reader_gate(tmp_path, panel)
    res = g.run(ASOF, UNI5, ng.WAIT, NOW, final=False, record=_noop, wait_until=CUTOFF)
    assert {c.cc_status for c in res.checks} == {ng.NOT_READ}
    assert {c.ticker: (c.trigger, c.action) for c in res.triggered} == {
        t: (ng.TRIGGER_YF, "deferred") for t in ("AAA", "BBB", "CCC", "DDD")}
    assert res.waiting == ["AAA", "BBB", "CCC", "DDD"] and res.deferred
    assert res.replaced == {} and res.hold == {} and by_ticker(res)["EEE"].trigger == ""
    assert panel.read_bytes() == before and not (tmp_path / "nav_fallback_log.csv").exists()
    d = res.to_dict()
    assert d["decided_as_is"] == [] and d["held"] == [] and d["wait_until"] == CUTOFF
    assert "2026-09-29 06:00 ET" in res.deferral_text() and "no CEFConnect" in res.deferral_text()
    assert any("CEFConnect not read for any of the 5 names" in line for line in res.lines())


def test_at_the_cutoff_wait_decides_on_the_panel_as_it_is(tmp_path, panel):
    before = panel.read_bytes()
    res = no_reader_gate(tmp_path, panel).run(ASOF, UNI5, ng.WAIT, NOW, final=True,
                                              wait_until=CUTOFF)
    assert {c.ticker: c.action for c in res.triggered} == {t: ng.AS_IS for t in
                                                           ("AAA", "BBB", "CCC", "DDD")}
    assert not res.deferred and res.hold == {} and res.replaced == {}
    assert res.to_dict()["decided_as_is"] == ["AAA", "BBB", "CCC", "DDD"]
    assert panel.read_bytes() == before
    assert any("DECIDED AS IS" in line for line in res.lines())


def test_a_gate_with_a_reader_still_keeps_a_verified_genuine_repeat(tmp_path, panel):
    """run.py never builds one ("Stop reading it"); the judging code is kept honest anyway."""
    res = gate_for(tmp_path, panel).run(ASOF, UNI5, ng.WAIT, NOW, final=False, record=_noop)
    assert {c.ticker: c.action for c in res.triggered} == {
        "AAA": "deferred", "BBB": "kept", "CCC": "deferred", "DDD": "deferred"}


@pytest.mark.parametrize("mode", [ng.REPORT, ng.ON])
def test_report_and_on_refuse_a_gate_with_no_cefconnect_reader(tmp_path, panel, mode):
    with pytest.raises(ValueError, match="no reader"):
        no_reader_gate(tmp_path, panel).run(ASOF, UNI5, mode, NOW, final=False, record=_noop)


def test_wait_records_first_before_the_cutoff_and_not_at_it(tmp_path, panel):
    g = no_reader_gate(tmp_path, panel)
    seen = []
    g.run(ASOF, UNI5, ng.WAIT, NOW, final=False, record=lambda res: seen.append(res.waiting))
    assert seen == [["AAA", "BBB", "CCC", "DDD"]]
    with pytest.raises(ValueError, match="`wait` needs a record"):
        g.run(ASOF, UNI5, ng.WAIT, NOW, final=False)
    g.run(ASOF, UNI5, ng.WAIT, NOW, final=True, record=lambda res: seen.append("called"))
    assert seen == [["AAA", "BBB", "CCC", "DDD"]]              # at the cutoff: not an action
    assert ng.acts(ng.WAIT, False) and not ng.acts(ng.WAIT, True)
    assert ng.acts(ng.ON, True) and ng.acts(ng.ON, False) and not ng.acts(ng.REPORT, False)


def test_changed_since_names_a_nav_that_moved_after_the_gate(tmp_path, panel):
    g = no_reader_gate(tmp_path, panel)
    res = g.run(ASOF, UNI5, ng.WAIT, NOW, final=True)
    assert g.changed_since(res) == []
    write_nav(panel, {**NAVS, "AAA": (9.90, 10.00, 10.04)})
    (line,) = g.changed_since(res)
    assert line.startswith("AAA: NAV 2026-09-28 10.0 at the gate, 10.04 when the sleeve read")
    assert g.still_holds(res) == []                              # the panel as it is


# ------------------------------------------------------------- in the session

def test_an_evening_repeat_waits_and_a_later_evening_slot_decides_once_it_is_corrected(tmp_path):
    c, deps, state, calls, out, p = wait_session(tmp_path)
    assert rn.run_session(BOOK, SPEC, deps, scheduled=True) == rn.EXIT_REFUSED
    eve = plan_of(state)
    (r,) = eve["refusals"]
    assert r["gate"] == "data" and r["detail"].startswith("stale-NAV gate (wait)")
    assert eve["nav_gate"]["waiting"] == ["AAA", "BBB", "CCC"] and eve["status"] == "refused"
    assert not (state / D.isoformat() / "DECIDED").exists() and calls[-1][1] == {}
    rows = pd.read_csv(state / ng.CSV_NAME, keep_default_na=False)
    assert set(rows["gate_mode"]) == {ng.WAIT} and set(rows["action"]) == {"deferred"}
    # Yahoo corrects the rows overnight; the 23:00 slot's refresh takes them in.
    write_nav(p, {"AAA": (9.90, 10.00, 10.04), "BBB": (19.80, 20.00, 20.06),
                  "CCC": (29.70, 30.00, 30.03)})
    to_send_time(c, deps, EVE + dt.timedelta(hours=1))
    assert rn.run_session(BOOK, SPEC, deps, scheduled=True) == rn.EXIT_PLANNED
    plan = plan_of(state)
    assert plan["status"] == "decided" and plan["refusals"] == []
    assert plan["nav_gate"]["triggered"] == [] and calls[-1][1] == {}
    to_send_time(c, deps, CUTOFF)
    assert rn.run_session(BOOK, SPEC, deps, scheduled=True) == rn.EXIT_IDLE


def test_at_the_cutoff_wait_decides_as_is_and_calls_the_sleeve_as_the_gate_off(tmp_path):
    c, deps, state, calls, out, p = wait_session(tmp_path, clock=CUTOFF)
    before = p.read_bytes()
    assert rn.run_session(BOOK, SPEC, deps, scheduled=True) == rn.EXIT_PLANNED
    plan = plan_of(state)
    g = plan["nav_gate"]
    assert plan["status"] == "decided" and plan["refusals"] == []
    assert g["decided_as_is"] == ["AAA", "BBB", "CCC"] and g["held"] == [] and g["replaced"] == []
    assert g["final_check"] is True and g["after_gate"] == []
    assert g["wait_until"] == CUTOFF.isoformat()                  # records write isoformat
    assert calls[0][1] == {} and p.read_bytes() == before         # no hold, no write
    c0, d0, s0, seen0, out0 = make(tmp_path / "off", clock_ts=CUTOFF,
                                   now_utc=CUTOFF.astimezone(dt.timezone.utc), execution=LATE)
    assert rn.run_session(BOOK, SPEC, d0, scheduled=True) == rn.EXIT_PLANNED
    off = plan_of(s0)
    plan.pop("nav_gate")
    assert plan == off


def test_at_the_cutoff_the_record_names_a_nav_that_moved_before_the_sleeve_read_it(tmp_path):
    def correct_then_target(*a):
        write_nav(tmp_path / "cef_nav.parquet", {**UNI3, "AAA": (9.90, 10.00, 10.04)})
        return targets_book(*a)
    c, deps, state, calls, out, p = wait_session(tmp_path, clock=CUTOFF)
    deps.targets = lambda *a, **k: correct_then_target(*a)
    assert rn.run_session(BOOK, SPEC, deps) == rn.EXIT_PLANNED
    (line,) = plan_of(state)["nav_gate"]["after_gate"]
    assert line.startswith("AAA: NAV 2026-09-28 10.0 at the gate, 10.04 when the sleeve read")


def test_before_the_cutoff_an_error_or_a_failed_record_fails_and_at_it_both_are_unmeasured(
        tmp_path):
    """Reviewer of dcb447f, item 2: at or after the cutoff the decide is the gate-off decide,
    so the gate cannot stop it; before it the gate acts, and acting blind is what it stops."""
    def broken_gate(t, p):
        g = no_reader_gate(t, p)
        g.run = lambda *a, **k: (_ for _ in ()).throw(KeyError("NAVData"))
        return g
    c, deps, state, calls, out, p = wait_session(tmp_path / "eve_err")
    deps.nav_gate = broken_gate(tmp_path / "eve_err", p)
    assert rn.run_session(BOOK, SPEC, deps) == rn.EXIT_FAIL and calls == []
    c, deps, state, calls, out, p = wait_session(tmp_path / "cut_err", clock=CUTOFF)
    deps.nav_gate = broken_gate(tmp_path / "cut_err", p)
    assert rn.run_session(BOOK, SPEC, deps) == rn.EXIT_PLANNED
    g = plan_of(state)["nav_gate"]
    assert g["unmeasured"].startswith("KeyError") and g["final_check"] is True
    c, deps, state, calls, out, p = wait_session(tmp_path / "eve_rec")
    (state / ng.CSV_NAME).write_text("a,b\n")
    assert rn.run_session(BOOK, SPEC, deps) == rn.EXIT_FAIL
    assert "nav_gate.csv" in "".join(out) and not (state / D.isoformat() / "plan.json").exists()
    c, deps, state, calls, out, p = wait_session(tmp_path / "cut_rec", clock=CUTOFF)
    (state / ng.CSV_NAME).write_text("a,b\n")
    assert rn.run_session(BOOK, SPEC, deps) == rn.EXIT_PLANNED
    plan = plan_of(state)
    assert plan["status"] == "decided" and "nav_gate.csv" in plan["nav_gate"]["unmeasured"]
    (aside,) = state.glob("nav_gate.csv.*.unreadable")
    assert aside.read_text() == "a,b\n"


def test_a_wait_day_deferred_to_the_send_reads_missed_in_verify(tmp_path):
    """Verify, unchanged: a plan still refused by the wait at the send (every decide from
    06:00 failed for another reason) is a MISSED day, a FAIL, never a PASS."""
    c, deps, state, calls, out, p = wait_session(tmp_path)
    assert rn.run_session(BOOK, SPEC, deps, scheduled=True) == rn.EXIT_REFUSED
    why, problem = vf.late_no_trade_reason(plan_of(state), None, D, "cef")
    assert why is None and problem.startswith("MISSED:") and "stale-NAV gate (wait)" in problem


# ------------------------------------------------------------- gate 5's missing-NAV hold

# test_run's spec with a `min_names`, which the missing-NAV hold derives its name limit from.
HOLD_SPEC = {**SPEC, "frozen": {**SPEC["frozen"], "min_names": 1}}


def test_the_missing_nav_hold_keeps_its_final_check(tmp_path):
    """The wait's cutoff is not the hold's: at 06:00 the repeated NAV no longer waits, but a
    NAV with no row dated D still defers the day until 14:30 (gate 5's hold, unchanged), where
    it is held and the repeated one decided as is. The two never name one fund: the stale-NAV
    gate judges only a NAV dated D (nav_gate.judge)."""
    def drop_ccc(path):
        N = pd.read_parquet(path)
        N = N[~((N["ticker"] == "CCC") & (pd.to_datetime(N["date"]) == pd.Timestamp(ASOF)))]
        N.to_parquet(path)
    for clock, want in ((EVE, rn.EXIT_REFUSED), (CUTOFF, rn.EXIT_REFUSED),
                        (FINAL, rn.EXIT_PLANNED)):
        c, deps, state, calls, out, p = wait_session(tmp_path / clock.strftime("%d%H%M"),
                                                     clock=clock)
        drop_ccc(p)
        deps.navs = lambda a, u, p=p: rn.last_navs(p, a, u)
        deps.refresh = lambda a, t: rn.RefreshResult(exit=4, tail="INCOMPLETE")
        deps.missing_nav, deps.missing_nav_max_sessions = "hold", 2
        prev = state / "2026-09-28"
        prev.mkdir()
        (prev / "plan.json").write_text(json.dumps({"session_date": "2026-09-28", "refusals": [],
                                                    "missing_nav": {"missing": {}}}))
        assert rn.run_session(BOOK, HOLD_SPEC, deps) == want, plan_of(state).get("refusals")
        plan = plan_of(state)
        waits = [r for r in plan["refusals"] if r["detail"].startswith("stale-NAV gate (wait)")]
        if clock is EVE:
            assert waits and plan["missing_nav"]["action"] == "deferred"
        elif clock is CUTOFF:
            assert not waits and plan["missing_nav"]["action"] == "deferred"
            assert plan["nav_gate"]["decided_as_is"] == ["AAA", "BBB"]
        else:
            assert plan["missing_nav"]["held"] == ["CCC"] and plan["nav_gate"]["held"] == []
            (args, kw), = calls
            assert list(kw["nav_hold"]["names"]) == ["CCC"]       # gate 5's hold only


# ------------------------------------------------------------- the scheduler's slots

def _session_firings(day: dt.date) -> list:
    """The session job's firings on `day` (ET), from the installed schedule itself
    (install_prod.JOBS, which the VM's units are derived from; install_vm `_book_job` gives
    C4 the same schedule)."""
    from quantt.deploy import install_prod as ip
    job = next(j for j in ip.JOBS if j.label == "com.quantt.alpaca.cef.session")
    launchd_wd = day.isoweekday() % 7                 # launchd: 0 and 7 are Sunday
    out = []
    for d in job.schedule:
        if "Weekday" in d and d["Weekday"] % 7 != launchd_wd:
            continue
        hours = [d["Hour"]] if "Hour" in d else range(24)
        out += [dt.datetime.combine(day, dt.time(h, d["Minute"]), tzinfo=ET) for h in hours]
    return sorted(set(out))


def test_both_books_fire_the_same_session_schedule():
    from quantt.deploy import install_prod as ip
    from quantt.deploy import install_vm as iv
    core = next(j for j in ip.JOBS if j.label == "com.quantt.alpaca.cef.session")
    assert iv._book_job(core, "c4").schedule == core.schedule


def slot_trace(tmp_path, asof: dt.date, session_day: dt.date, close: str, cal=None) -> tuple:
    """Every firing of the session job from 21:00 on the as-of date to the session's close,
    run in order on a `wait` book (no reader) whose three repeats never change: [(firing,
    exit name)], the state dir and the client."""
    close_t = dt.time(*map(int, close.split(":")))
    days = [asof + dt.timedelta(days=k) for k in range((session_day - asof).days + 1)]
    firings = [t for d in days for t in _session_firings(d)
               if dt.datetime.combine(asof, dt.time(21, 0), tzinfo=ET) <= t
               < dt.datetime.combine(session_day, close_t, tzinfo=ET)]
    c, deps, state, seen, out = make(tmp_path, clock_ts=firings[0], now_utc=firings[0],
                                     execution=LATE, calendar=cal,
                                     closes=lambda a, u: {s: (CLOSES[s], a) for s in u})
    from ops.schedule.nyse_calendar import previous_trading_day
    p = tmp_path / "cef_nav.parquet"
    prev = previous_trading_day(asof)
    write_nav(p, UNI3, days=(previous_trading_day(prev), prev, asof))
    deps.stale_nav, deps.nav_gate = ng.WAIT, no_reader_gate(tmp_path, p)
    (state / "AUTO_ARMED").touch()
    got = []
    for t in firings:
        to_send_time(c, deps, t)
        got.append((t, rn.EXIT_NAMES[rn.run_session(BOOK, SPEC, deps, scheduled=True)]))
    return got, state, c


def _assert_trace(got, asof, session_day, close, state, c):
    cutoff = ng.wait_cutoff_at(session_day, rn.MORNING_FROM)
    window = rn.gt.late_window_et(session_day, close, LATE["window_minutes_before_close"])
    waited = [t for t, v in got if v == "REFUSED"]
    evening = [dt.datetime.combine(asof, dt.time(h, m), tzinfo=ET)
               for h, m in ((22, 0), (22, 30), (23, 0), (23, 30))] + \
              [dt.datetime.combine(asof + dt.timedelta(days=1), dt.time(0, m), tzinfo=ET)
               for m in (0, 30)]
    assert waited == evening, got                                  # the six evening slots
    assert [t for t, v in got if v == "PLANNED"] == [cutoff], got   # one decide, at 06:00
    assert [t for t, v in got if v == "SENT"] == [window[0]], got   # one send, at the window's open
    assert all(v == "IDLE" for t, v in got if t not in evening + [cutoff, window[0]]), got
    plan = json.loads((state / session_day.isoformat() / "plan.json").read_text())
    assert plan["nav_gate"]["decided_as_is"] == ["AAA", "BBB", "CCC"] and c.submits()


@pytest.mark.parametrize("close", ["16:00", "13:00"])
def test_the_slots_on_a_tuesday_session(tmp_path, close):
    """The evening of Monday 2026-09-28 waits (22:00-00:30), nothing runs 01:00-06:00, the
    06:00 slot decides as is, every later decide slot idles (14:30 and 15:00 on a 16:00 close;
    11:30, 12:00 and 12:30 on a 13:00 close, all left to retry a decide that failed), and the
    send goes once at the window's open, 15:52 or 12:52."""
    cal = [{"date": d, "open": "09:30", "close": close if d == D else "16:00"}
           for d in (dt.date(2026, 9, 25), ASOF, D, dt.date(2026, 9, 30))]
    got, state, c = slot_trace(tmp_path, ASOF, D, close, cal=cal)
    _assert_trace(got, ASOF, D, close, state, c)
    by = {t.strftime("%m-%d %H:%M"): v for t, v in got}
    assert by["09-29 01:00"] == "IDLE" and by["09-29 05:30"] == "IDLE"


def test_the_slots_on_a_monday_session(tmp_path):
    """As-of Friday 2026-09-25 for Monday 2026-09-28: Friday 22:00 to Saturday 00:30 wait;
    nothing runs from Saturday 01:00 to Monday 05:30; Monday 06:00 decides; 15:52 sends."""
    friday, monday = dt.date(2026, 9, 25), dt.date(2026, 9, 28)
    got, state, c = slot_trace(tmp_path, friday, monday, "16:00")
    _assert_trace(got, friday, monday, "16:00", state, c)
    weekend = [v for t, v in got if dt.datetime(2026, 9, 26, 1, 0, tzinfo=ET) <= t
               < dt.datetime(2026, 9, 28, 6, 0, tzinfo=ET)]
    assert len(weekend) == 2 * 24 * 2 + 10 and set(weekend) == {"IDLE"}   # Sat 01:00-Mon 05:30


# ------------------------------------------------------------- the released books

def test_the_released_books_wait_and_neither_reads_cefconnect(monkeypatch):
    from quantt.broker import alpaca
    monkeypatch.setattr(alpaca.AlpacaClient, "from_environment",
                        classmethod(lambda cls, name, **kw: object()))
    for name in ("cef", "c4"):
        book = rn.BOOKS[name]
        deps = rn.default_deps(book, rn.load_spec(book.spec_path), {"QUANTT_ENV_FILE": "unused"})
        assert deps.stale_nav == ng.WAIT and deps.nav_gate.reader is None, name
    assert not rn.stale_nav_reads_cefconnect(ng.WAIT)
    assert rn.stale_nav_reads_cefconnect(ng.REPORT) and rn.stale_nav_reads_cefconnect(ng.ON)


def test_wait_on_a_book_reading_two_nav_files_is_refused():
    a = rn.Panel(rn.REPO / "x" / "p.parquet", rn.REPO / "x" / "n.parquet")
    b = rn.Panel(rn.REPO / "y" / "p.parquet", rn.REPO / "y" / "n.parquet")
    panels = rn.BookPanels((("one", a, ("AAA",)), ("two", b, ("BBB",))))
    with pytest.raises(rn.SessionError, match="2 NAV files"):
        rn.stale_nav_panel(panels, ng.WAIT)
    assert rn.stale_nav_panel(rn.BookPanels((("one", a, ("AAA",)),)), ng.WAIT) == a.nav
