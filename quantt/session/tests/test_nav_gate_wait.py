"""The stale-NAV gate's `wait` mode: a repeated NAV waits, and from the final check the decide goes ahead as is.

THE RULING (team lead, 2026-11-24, by question prompt): "Wait on repeated NAVs", and at the
final check "Decide on it as is" (quantt/session/nav_gate.py, WAIT; the measurement is
results/ops/HEALTH_CHECK_2026-11-24.md §4). What each test pins:

  * a deployed name whose NAV dated D equals its previous NAV row and that CEFConnect has not
    verified as a genuine repeat DEFERS the decide (a gate-5 `data` refusal); a verified
    genuine repeat does not;
  * at or after the final check every such name is DECIDED AS IS: no panel write, no hold,
    the sleeve called exactly as with the gate off;
  * `wait` needs no CEFConnect: with no reader every repeat waits, and C4's gate never reads it;
  * it records before it defers, and an error or a failed record stops the session, as `on`;
  * the book's scheduler offers the later slots: a deferred evening leaves the morning slots,
    the 14:30 final check, the 15:00 retry and the 15:52 send (and the 13:00-close day's
    11:30/12:00/12:30 and 12:52), and the day decides once and sends once;
  * with gate 5's missing-NAV hold: a missing NAV is held and a repeated one decided as is;
  * verify reads a day still deferred at the send as MISSED, a FAIL.
Every test here fails on b912a56, which has no `wait` (the mode raises there, and `MODES`,
`AS_IS`, `NOT_READ`, `stale_nav_reads_cefconnect` do not exist). `report` and `on`, and the key
absent, are b912a56's byte for byte: test_rulings_20261124_noop.py.

Hermetic: test_nav_gate's synthetic panels and fake CEFConnect, test_run's FakeClient, fixed
clocks; netguard refuses any socket.
"""
import datetime as dt
import json

import pandas as pd
import pytest

from quantt.session import nav_gate as ng
from quantt.session import run as rn
from quantt.session import verify as vf
from quantt.session.tests.test_nav_gate import (CC3, FINAL, MORNING, NAVS, NOW, UNI3, UNI5,  # noqa: F401
                                                _noop, by_ticker, gate_for, nav_at, panel,
                                                plan_of, session, write_nav)
from quantt.session.tests.test_run import ASOF, BOOK, D, EVE, LATE, SPEC, make, to_send_time

ET = rn.gt.ET


# ------------------------------------------------------------- at the gate

def test_wait_defers_on_a_repeat_cefconnect_has_not_verified_and_never_writes(tmp_path, panel):
    before = panel.read_bytes()
    res = gate_for(tmp_path, panel).run(ASOF, UNI5, ng.WAIT, NOW, final=False, record=_noop)
    acts = {c.ticker: (c.verdict, c.action) for c in res.triggered}
    assert acts == {"AAA": (ng.STALE_COPY, "deferred"), "BBB": (ng.GENUINE_REPEAT, "kept"),
                    "CCC": (ng.UNVERIFIED, "deferred"), "DDD": (ng.UNVERIFIED, "deferred")}
    assert res.waiting == ["AAA", "CCC", "DDD"] and res.deferred and res.would_defer
    assert res.replaced == {} and res.hold == {}                 # never replaces, never holds
    assert panel.read_bytes() == before and not (tmp_path / "nav_fallback_log.csv").exists()
    d = res.to_dict()
    assert d["waiting"] == ["AAA", "CCC", "DDD"] and d["decided_as_is"] == [] and d["held"] == []
    assert "stale-NAV gate (wait)" in res.deferral_text() and "AAA" in res.deferral_text()


def test_wait_at_the_final_check_decides_on_the_panel_as_it_is(tmp_path, panel):
    before = panel.read_bytes()
    res = gate_for(tmp_path, panel).run(ASOF, UNI5, ng.WAIT, NOW, final=True, record=_noop)
    assert {c.ticker: c.action for c in res.triggered} == {
        "AAA": ng.AS_IS, "BBB": "kept", "CCC": ng.AS_IS, "DDD": ng.AS_IS}
    assert not res.deferred and res.hold == {} and res.replaced == {}
    assert res.to_dict()["decided_as_is"] == ["AAA", "CCC", "DDD"]
    assert panel.read_bytes() == before                         # AAA's stale copy stays
    assert any("DECIDED AS IS" in line for line in res.lines())


def test_a_verified_genuine_repeat_lets_the_decide_go_ahead_before_the_final_check(tmp_path):
    p = tmp_path / "nav.parquet"
    write_nav(p, {"BBB": NAVS["BBB"], "EEE": NAVS["EEE"]})
    res = gate_for(tmp_path, p).run(ASOF, ("BBB", "EEE"), ng.WAIT, NOW, final=False, record=_noop)
    assert by_ticker(res)["BBB"].verdict == ng.GENUINE_REPEAT
    assert res.waiting == [] and not res.deferred


def test_wait_needs_no_cefconnect_and_reads_none_without_a_reader(tmp_path, panel):
    """C4's gate (no reader): every repeat is unverified and waits; nothing is fetched; the
    second trigger (CEFConnect's D-1) cannot fire; a moved NAV is not triggered."""
    g = ng.PanelGate(nav_path=panel, log_path=tmp_path / "log.csv",
                     lock_path=tmp_path / ".lock", reader=None)
    res = g.run(ASOF, UNI5, ng.WAIT, NOW, final=False, record=_noop)
    assert {c.cc_status for c in res.checks} == {ng.NOT_READ}
    assert {c.ticker: c.trigger for c in res.triggered} == {t: ng.TRIGGER_YF for t in
                                                           ("AAA", "BBB", "CCC", "DDD")}
    assert res.waiting == ["AAA", "BBB", "CCC", "DDD"] and res.deferred
    assert by_ticker(res)["EEE"].trigger == ""
    assert any("CEFConnect not read for any of the 5 names" in line for line in res.lines())
    final = g.run(ASOF, UNI5, ng.WAIT, NOW, final=True, record=_noop)
    assert not final.deferred and final.hold == {}


@pytest.mark.parametrize("mode", [ng.REPORT, ng.ON])
def test_report_and_on_refuse_a_gate_with_no_cefconnect_reader(tmp_path, panel, mode):
    g = ng.PanelGate(nav_path=panel, reader=None)
    with pytest.raises(ValueError, match="no reader"):
        g.run(ASOF, UNI5, mode, NOW, final=False, record=_noop)


def test_wait_records_before_it_defers_and_needs_a_record(tmp_path, panel):
    seen = []
    gate_for(tmp_path, panel).run(ASOF, UNI5, ng.WAIT, NOW, final=False,
                                  record=lambda res: seen.append(res.waiting))
    assert seen == [["AAA", "CCC", "DDD"]]
    with pytest.raises(ValueError, match="`wait` needs a record"):
        gate_for(tmp_path, panel).run(ASOF, UNI5, ng.WAIT, NOW, final=False)

    def broken(res):
        raise ng.NavGateRecordError("nav_gate.csv: cannot write")
    with pytest.raises(ng.NavGateRecordError):
        gate_for(tmp_path, panel).run(ASOF, UNI5, ng.WAIT, NOW, final=False, record=broken)


def test_still_holds_under_wait_catches_a_new_repeat_only_on_a_decide_that_went_ahead(tmp_path):
    p = tmp_path / "nav.parquet"
    write_nav(p, {"BBB": NAVS["BBB"], "EEE": NAVS["EEE"]})
    g = gate_for(tmp_path, p)
    res = g.run(ASOF, ("BBB", "EEE"), ng.WAIT, NOW, final=False, record=_noop)
    assert not res.deferred and g.still_holds(res) == []
    write_nav(p, {"BBB": NAVS["BBB"], "EEE": (49.5, 50.0, 50.0)})   # EEE repeats now
    assert [x.split(":")[0] for x in g.still_holds(res)] == ["EEE"]
    at_final = g.run(ASOF, ("BBB", "EEE"), ng.WAIT, NOW, final=True, record=_noop)
    write_nav(p, {"BBB": NAVS["BBB"], "EEE": (49.5, 50.0, 50.7)})
    assert g.still_holds(at_final) == []                         # the panel as it is


# ------------------------------------------------------------- in the session

def test_an_evening_repeat_waits_and_the_morning_decides_once_the_panel_is_refreshed(tmp_path):
    """The ruling's case: at 22:00 CCC's NAV for D still carries its previous value and
    CEFConnect has no row; the decide waits. Yahoo then corrects the row and a morning slot's
    refresh takes it in: that slot decides, on the corrected NAV, holding nothing."""
    c, deps, state, calls, out, p = session(tmp_path, ng.WAIT, cc=CC3)
    assert rn.run_session(BOOK, SPEC, deps, scheduled=True) == rn.EXIT_REFUSED
    eve = plan_of(state)
    (r,) = eve["refusals"]
    assert r["gate"] == "data" and r["detail"].startswith("stale-NAV gate (wait)")
    assert eve["nav_gate"]["waiting"] == ["AAA", "CCC"] and eve["status"] == "refused"
    assert not (state / D.isoformat() / "DECIDED").exists()
    assert calls[-1][1] == {}                                     # the sleeve is never told to hold
    assert nav_at(p, "AAA") == 10.00                              # nor is the panel written
    rows = pd.read_csv(state / ng.CSV_NAME, keep_default_na=False)
    assert set(rows["gate_mode"]) == {ng.WAIT} and "deferred" in set(rows["action"])
    to_send_time(c, deps, MORNING)                                # still the same NAVs: waits
    assert rn.run_session(BOOK, SPEC, deps, scheduled=True) == rn.EXIT_REFUSED
    write_nav(p, {**UNI3, "AAA": (9.90, 10.00, 10.04), "CCC": (29.70, 30.00, 30.03)})
    to_send_time(c, deps, MORNING + dt.timedelta(minutes=30))
    assert rn.run_session(BOOK, SPEC, deps, scheduled=True) == rn.EXIT_PLANNED
    plan = plan_of(state)
    assert plan["status"] == "decided" and plan["refusals"] == []
    assert plan["nav_gate"]["waiting"] == [] and plan["nav_gate"]["triggered"] == ["BBB"]
    assert calls[-1][1] == {} and not (tmp_path / "nav_fallback_log.csv").exists()
    to_send_time(c, deps, FINAL)
    assert rn.run_session(BOOK, SPEC, deps, scheduled=True) == rn.EXIT_IDLE


def test_from_the_final_check_wait_decides_as_is_and_calls_the_sleeve_as_the_gate_off(tmp_path):
    c, deps, state, calls, out, p = session(tmp_path, ng.WAIT, clock=FINAL)
    before = p.read_bytes()
    assert rn.run_session(BOOK, SPEC, deps, scheduled=True) == rn.EXIT_PLANNED
    plan = plan_of(state)
    g = plan["nav_gate"]
    assert plan["status"] == "decided" and plan["refusals"] == []
    assert g["decided_as_is"] == ["AAA", "CCC"] and g["held"] == [] and g["replaced"] == []
    assert calls[0][1] == {} and p.read_bytes() == before         # no hold, no write
    # The plan is the gate-off plan apart from `nav_gate`.
    c0, d0, s0, seen0, out0 = make(tmp_path / "off", clock_ts=FINAL,
                                   now_utc=FINAL.astimezone(dt.timezone.utc), execution=LATE)
    write_nav(tmp_path / "off" / "cef_nav.parquet", UNI3)
    assert rn.run_session(BOOK, SPEC, d0, scheduled=True) == rn.EXIT_PLANNED
    off = plan_of(s0)
    plan.pop("nav_gate")
    assert plan == off


def test_a_wait_error_fails_the_session_and_a_bad_record_stops_it_naming_the_file(tmp_path):
    boom = {**CC3, "AAA": KeyError("NAVData")}                    # a bug, not a CEFConnect error
    c, deps, state, calls, out, p = session(tmp_path / "err", ng.WAIT, boom)
    assert rn.run_session(BOOK, SPEC, deps) == rn.EXIT_FAIL and calls == []
    c, deps, state, calls, out, p = session(tmp_path / "rec", ng.WAIT, clock=FINAL)
    (state / ng.CSV_NAME).write_text("a,b\n")
    assert rn.run_session(BOOK, SPEC, deps) == rn.EXIT_FAIL
    assert "nav_gate.csv" in "".join(out) and not (state / D.isoformat() / "plan.json").exists()
    assert rn.run_session(BOOK, SPEC, deps) == rn.EXIT_PLANNED    # moved aside: the next slot decides


def test_a_wait_day_deferred_to_the_send_reads_missed_in_verify(tmp_path):
    """Verify, unchanged: a plan still refused by the wait at the send (the 14:30 and 15:00
    final decides both failed for another reason) is a MISSED day, a FAIL, never a PASS."""
    c, deps, state, calls, out, p = session(tmp_path, ng.WAIT)
    assert rn.run_session(BOOK, SPEC, deps, scheduled=True) == rn.EXIT_REFUSED
    why, problem = vf.late_no_trade_reason(plan_of(state), None, D, "cef")
    assert why is None and problem.startswith("MISSED:") and "stale-NAV gate (wait)" in problem


# ------------------------------------------------------------- gate 5's missing-NAV hold

# test_run's spec with a `min_names`, which the missing-NAV hold derives its name limit from.
HOLD_SPEC = {**SPEC, "frozen": {**SPEC["frozen"], "min_names": 1}}

def test_with_the_missing_nav_hold_a_missing_nav_is_held_and_a_repeated_one_decided_as_is(tmp_path):
    """Before the final check both wait (two gate-5 refusals); at the final check the fund
    with no NAV dated D is held (gate 5's hold, unchanged) and the repeated one is decided on
    the panel as it is. The two never name one fund: the stale-NAV gate judges only a NAV dated
    D (nav_gate.judge)."""
    def drop_ccc(path):
        N = pd.read_parquet(path)
        N = N[~((N["ticker"] == "CCC") & (pd.to_datetime(N["date"]) == pd.Timestamp(ASOF)))]
        N.to_parquet(path)
    for clock, want in ((EVE, rn.EXIT_REFUSED), (FINAL, rn.EXIT_PLANNED)):
        c, deps, state, calls, out, p = session(tmp_path / clock.strftime("%H%M"), ng.WAIT,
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
        if clock is EVE:
            gates = [r["detail"] for r in plan["refusals"]]
            assert any(x.startswith("stale-NAV gate (wait)") for x in gates)
            assert plan["missing_nav"]["action"] == "deferred"
        else:
            assert plan["missing_nav"]["held"] == ["CCC"]
            assert plan["nav_gate"]["decided_as_is"] == ["AAA"] and plan["nav_gate"]["held"] == []
            (args, kw), = calls
            assert list(kw["nav_hold"]["names"]) == ["CCC"]       # gate 5's hold only


# ------------------------------------------------------------- the scheduler's slots

def _session_firings(day: dt.date) -> list:
    """The session job's firings on `day` (ET), from the installed schedule itself
    (install_prod.JOBS, which the VM's units are derived from: install_vm `_book_job` gives
    C4 the same schedule)."""
    from quantt.deploy import install_prod as ip
    job = next(j for j in ip.JOBS if j.label == "com.quantt.alpaca.cef.session")
    launchd_wd = (day.isoweekday() % 7)               # launchd: 0 and 7 are Sunday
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


@pytest.mark.parametrize("close", ["16:00", "13:00"])
def test_a_deferred_evening_leaves_the_morning_the_final_check_and_the_send(tmp_path, close):
    """Every firing of the session job from the as-of evening to the session's close, run
    in order on a panel whose repeat never changes and CEFConnect never answering: every
    evening and morning slot before the final check WAITS; the first slot at or after it
    DECIDES on the panel as it is; later decide slots idle; the first send firing in the late
    window SENDS once; nothing else trades. On a 13:00 close the final check is 11:30 and the
    send window 12:52-12:58."""
    session_day = D
    close_t = dt.time(*map(int, close.split(":")))
    cal = [{"date": d, "open": "09:30", "close": close if d == session_day else "16:00"}
           for d in (dt.date(2026, 9, 25), ASOF, session_day, dt.date(2026, 9, 30))]
    firings = [t for t in _session_firings(ASOF) + _session_firings(session_day)
               if dt.datetime.combine(ASOF, dt.time(21, 0), tzinfo=ET) <= t
               < dt.datetime.combine(session_day, close_t, tzinfo=ET)]
    c, deps, state, seen, out = make(tmp_path, clock_ts=firings[0], now_utc=firings[0],
                                     execution=LATE, calendar=cal)
    p = tmp_path / "cef_nav.parquet"
    write_nav(p, UNI3)
    deps.stale_nav = ng.WAIT
    deps.nav_gate = gate_for(tmp_path, p, {**CC3, "AAA": (9.98, None), "BBB": (20.0, None)})
    (state / "AUTO_ARMED").touch()
    deps.env = {**deps.env, "DRY_RUN": "0"}
    final_at = ng.final_check_at(session_day, close)
    window = rn.gt.late_window_et(session_day, close, LATE["window_minutes_before_close"])
    got = []
    for t in firings:
        to_send_time(c, deps, t)
        got.append((t.strftime("%m-%d %H:%M"), rn.EXIT_NAMES[rn.run_session(BOOK, SPEC, deps,
                                                                            scheduled=True)]))
    by = dict(got)
    waited = [k for k, v in got if v == "REFUSED"]
    decided = [k for k, v in got if v == "PLANNED"]
    sent = [k for k, v in got if v == "SENT"]
    assert decided == [final_at.strftime("%m-%d %H:%M")], got     # one decide, at the final check
    assert sent == [window[0].strftime("%m-%d %H:%M")], got       # one send, at the window's open
    assert waited and all(k < decided[0] for k in waited), got   # every earlier slot waited
    evening = [k for k in waited if k.startswith(ASOF.strftime("%m-%d"))]
    assert evening == ["09-28 22:00", "09-28 22:30", "09-28 23:00", "09-28 23:30"], got
    assert "09-29 00:00" in waited and "09-29 00:30" in waited and "09-29 06:00" in waited
    assert all(v == "IDLE" for k, v in got if k not in waited + decided + sent), got
    assert by["09-29 01:00"] == "IDLE" and by["09-29 05:30"] == "IDLE"   # nothing 01:00-06:00
    retry = (final_at + dt.timedelta(minutes=30)).strftime("%m-%d %H:%M")
    assert by[retry] == "IDLE"                    # the retry slot is there, and idles once decided
    plan = plan_of(state)
    assert plan["nav_gate"]["decided_as_is"] == ["AAA", "BBB", "CCC"] and len(c.submits()) > 0


# ------------------------------------------------------------- the released books

def test_the_released_books_wait_and_only_the_core_reads_cefconnect(monkeypatch):
    from quantt.broker import alpaca
    monkeypatch.setattr(alpaca.AlpacaClient, "from_environment",
                        classmethod(lambda cls, name, **kw: object()))
    core_spec = rn.load_spec(rn.BOOKS["cef"].spec_path)
    core = rn.default_deps(rn.BOOKS["cef"], core_spec, {"QUANTT_ENV_FILE": "unused"})
    assert core.stale_nav == ng.WAIT and core.nav_gate.reader is ng.cefconnect_navs
    assert core.nav_gate.nav_path == rn.core_panel().nav
    c4_spec = rn.load_spec(rn.BOOKS["c4"].spec_path)
    c4 = rn.default_deps(rn.BOOKS["c4"], c4_spec, {"QUANTT_ENV_FILE": "unused"})
    assert c4.stale_nav == ng.WAIT and c4.nav_gate.reader is None
    assert not rn.stale_nav_reads_cefconnect(c4.nav_gate.nav_path)


def test_wait_on_a_book_reading_two_nav_files_is_refused():
    a = rn.Panel(rn.REPO / "x" / "p.parquet", rn.REPO / "x" / "n.parquet")
    b = rn.Panel(rn.REPO / "y" / "p.parquet", rn.REPO / "y" / "n.parquet")
    panels = rn.BookPanels((("one", a, ("AAA",)), ("two", b, ("BBB",))))
    with pytest.raises(rn.SessionError, match="2 NAV files"):
        rn.stale_nav_panel(panels, ng.WAIT)
    assert rn.stale_nav_panel(rn.BookPanels((("one", a, ("AAA",)),)), ng.WAIT) == a.nav
