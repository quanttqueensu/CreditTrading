"""The events account on the state surfaces (docs/ROADMAP.md 7.2; team lead 2026-11-25, "Build now,
ship Saturday"): `ops.prod_state` and orient's PROD and PNL sections, and `ops.daily_page`.

WHAT THESE PIN
  * prod_state reads the events book in the SAME ssh call, after C4 and before the shadow part:
    armed or not by the runner's gates 1 and 2 on its SEND unit, its four timers, the newest
    verify.json's verdict and account reading (a snapshot), its plan, and its P&L files, the
    record (eod_equity.csv) read by the core's own selector. A reply cut inside it leaves the core
    and C4 measured and the events book UNMEASURED.
  * orient's PNL prints the events book's official cumulative, high-water mark, drawdown and
    realised vol from its eod_equity.csv through the core's `official_pnl`, and a table of the
    columns its records have (official, snapshot, ledger) under its own legend; it is never summed
    with another book, and the snapshot never stands in for a missing official figure.
  * daily_page reads the third account's official history, sums the accounts over the sessions
    all of them have, says the events account has no risk report, and names it as left out of the
    combined line while it has no history.
  * NO-OP: with no events record anywhere, the core's and C4's readings, PNL blocks and daily-page
    sections are exactly f1003a8's (the origin/main this was cut from), loaded from git.
Each events test fails on f1003a8, where none of these surfaces names the events book.

Synthetic rows throughout: they test the readers, not any account.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from ops import daily_page as dp
from ops import orient
from ops import prod_state as ps
from ops.tests.test_daily_page import C4, CEF, eod, full, reply
from ops.tests.test_prod_state import (LABELS, FakeRun, book_part, laptop_run, make_laptop,
                                       shadow_part, ssh_config, vm_reply, vm_run)  # noqa: F401
from scripts.cef.tests.noop_base import load_at_base

REPO = Path(__file__).resolve().parents[2]
BASE = "f1003a8"                      # origin/main when events-pnl-of-record was cut

VERIFY_SUM = json.dumps({"dir": "2026-11-24", "session_date": "2026-11-24", "ok": True,
                         "reason": "9 symbol(s) filled; ledger booked to 2026-11-24",
                         "read_at": "2026-11-24T17:35:04-05:00", "equity": 100010.0,
                         "last_equity": 100000.0, "change_usd": 10.0, "n_fails": 0, "watch": None})
EV_PLAN = json.dumps({"session_date": "2026-11-25", "status": "decided", "orders": 12, "sent": False,
                      "preflight": None, "shock_usd": None})
EV_EOD = [["2026-11-19", "100000.0", ""], ["2026-11-20", "100000.0", "0.00"],
          ["2026-11-23", "99970.14", "-29.86"], ["2026-11-24", "100010.0", "39.86"]]
EV_SCORES = [["2026-11-23", "cef_exdate_after", "-12.0000", ""], ["2026-11-23", "_book", "-31.5000", "-29.8600"],
             ["2026-11-24", "cef_exdate_after", "20.0000", ""], ["2026-11-24", "_book", "41.2500", "39.8600"]]


def ev_pnl_raw(eod_rows=EV_EOD, scores=EV_SCORES, scores_n=None):
    return {"eod_equity": ({"absent": "eod_equity.csv"} if eod_rows is None else
                           {"rows": eod_rows, "n_rows": len(eod_rows), "file": "eod_equity.csv"}),
            "sleeve_scores": {"rows": scores, "n_rows": len(scores) if scores_n is None else scores_n,
                              "file": "sleeve_scores.csv"}}


def events_part(dry="DRY_RUN=0", auto="present", timers="active active active active",
                enabled="enabled enabled enabled enabled", verify=VERIFY_SUM, plan=EV_PLAN,
                pnl=None, end=True) -> str:
    """`enabled` is one word per timer in EVENTS_TIMERS order ("" for a word is-enabled did not
    give), sent as the per-timer loop prints it: `<timer>=<word>`."""
    pnl = (0, json.dumps(ev_pnl_raw())) if pnl is None else pnl
    words = enabled.split(" ")
    per_timer = " ".join(f"{t}={w}" for t, w in zip(ps.EVENTS_TIMERS, words))
    rows = [("events.load_state", 0, "loaded"), ("events.dry_run", 0, dry),
            ("events.timers", 0 if set(timers.split()) == {"active"} else 3, timers),
            ("events.timers_enabled", 0, per_timer), ("events.auto_armed", 0, auto),
            ("events.verify", 0, verify), ("events.newest_plan", 0, plan), ("events.pnl", *pnl)]
    if end:
        rows.append(("events.END", 0, "quantt-prod-state"))
    return "".join(f"{k}\t{rc}\t{v}\n" for k, rc, v in rows)


def full_reply(**ev) -> str:
    return vm_reply() + book_part(vm_reply(dry="DRY_RUN=1")) + events_part(**ev) + shadow_part()


# ------------------------------------------------------------------ prod_state --

def test_the_events_names_are_the_installers_and_the_runners():
    from quantt.sleeves import run as ev_run
    sh = (REPO / "quantt" / "sleeves" / "deploy" / "install_events_vm.sh").read_text()
    assert 'RUN_USER="quantt"' in sh and 'RUN_HOME="/home/${RUN_USER}"' in sh
    assert 'STATE_ROOT="${RUN_HOME}/quantt_state"' in sh and 'STATE="${STATE_ROOT}/events"' in sh
    assert str(ps.EVENTS_LAYOUT.state_dir) == "/home/quantt/quantt_state/events"
    timers = sh.split('TIMERS="', 1)[1].split('"', 1)[0].split()
    assert set(ps.EVENTS_TIMERS) == set(timers) and len(timers) == 4
    assert f"/etc/systemd/system/{ps.EVENTS_SEND}" in sh.replace("${UNIT_DIR}", "/etc/systemd/system"), \
        "the send unit is the one the installer's arming step edits"
    assert "s/^Environment=DRY_RUN=1\\$/Environment=DRY_RUN=0/' ${UNIT_DIR}/quantt-events-send.service" in sh
    assert ps.EVENTS_SEND_TIMER == ps.EVENTS_SEND.replace(".service", ".timer")
    assert ps.EVENTS_BOOK_ROW == ev_run.BOOK_ROW
    assert set(ps.EVENTS_PNL_FILES["sleeve_scores"][1]) <= set(ev_run.SCORES_COLUMNS)


def test_the_events_part_rides_in_the_one_call_after_the_books_and_before_the_shadow(ssh_config):
    run = vm_run(full_reply())
    ps.vm(ssh_config=ssh_config, run=run)
    sent = run.calls[0][1]["input"]
    assert sent == ps.REMOTE_SCRIPT + ps.remote_script("c4", prefix="c4.") + ps.EVENTS_SCRIPT + ps.SHADOW_SCRIPT
    assert "/run/" not in ps.EVENTS_SCRIPT and "alpaca.env" not in ps.EVENTS_SCRIPT
    keyed = [ln.split()[1] for ln in ps.EVENTS_SCRIPT.splitlines() if ln.startswith(("q ", "qw "))]
    assert keyed and all(k.startswith("events.") for k in keyed)
    assert "S=/home/quantt/quantt_state/events\n" in ps.EVENTS_SCRIPT


@pytest.mark.parametrize("ev, arming", [
    ({}, ps.ARMED),
    ({"auto": "absent"}, ps.PER_DAY),
    ({"dry": "DRY_RUN=1"}, ps.DRY),
    ({"timers": "inactive inactive inactive inactive", "enabled": "disabled disabled disabled disabled"}, ps.OFF),
])
def test_the_events_book_is_armed_or_not_by_its_send_unit(ssh_config, ev, arming):
    m = ps.vm(ssh_config=ssh_config, run=vm_run(full_reply(**ev)))
    b = m["books"]["events"]
    assert b["arming"] == arming and b["kind"] == "sleeves", b["arming_why"]
    assert m["arming"] == ps.ARMED and m["books"]["c4"]["arming"] == ps.DRY, "the core and C4 stand on their own"
    if arming != ps.OFF:
        assert b["scheduled"]["why"] == "quantt-events-send.timer active"


def test_the_verdict_and_the_account_reading_come_from_the_newest_verify_json(ssh_config):
    b = ps.vm(ssh_config=ssh_config, run=vm_run(full_reply()))["books"]["events"]
    v = b["verify_last"]["value"]
    assert (v["date"], v["verdict"]) == ("2026-11-24", "PASS") and " events 9 symbol(s)" in v["line"]
    e = b["equity"]["value"]
    assert (e["date"], e["equity"]) == ("2026-11-24", "100010.0")
    assert e["source"].endswith("/quantt_state/events/2026-11-24/verify.json")
    assert "snapshot read after the 2026-11-24 close" in ps.equity_text(b["equity"])
    none = ps.vm(ssh_config=ssh_config, run=vm_run(full_reply(verify="NO-VERIFY")))["books"]["events"]
    assert "absent" in none["verify_last"] and "absent" in none["equity"]
    junk = ps.vm(ssh_config=ssh_config, run=vm_run(full_reply(verify='{"ok": "yes"}')))["books"]["events"]
    assert ps.UNMEASURED in junk["verify_last"] and ps.UNMEASURED in junk["equity"]


def test_the_events_pnl_keeps_the_book_rows_and_marks_a_cut_file():
    r = ps.events_pnl_readings(ev_pnl_raw(), "vm:/s")
    assert r["eod_equity"]["value"]["rows"] == EV_EOD
    b = r["book_scores"]["value"]
    assert b["rows"] == [["2026-11-23", "-31.5000", "-29.8600"], ["2026-11-24", "41.2500", "39.8600"]]
    assert b["n_rows"] == 2 and b["columns"] == ["date", "day_change", "equity_change"]
    cut = ps.events_pnl_readings(ev_pnl_raw(scores_n=40), "vm:/s")["book_scores"]["value"]
    assert cut["n_rows"] > len(cut["rows"]), "a cut file stays marked as cut"
    gone = ps.events_pnl_readings(ev_pnl_raw(eod_rows=None), "vm:/s")
    assert gone["eod_equity"] == {"absent": "no eod_equity.csv in vm:/s"}


def test_the_real_selector_and_verify_summary_run_on_the_runners_own_files(tmp_path):
    """The python the VM runs, run here on a state dir in quantt/sleeves/run.py's own formats."""
    from quantt.collect.collect import EOD_COLUMNS
    from quantt.sleeves import run as ev_run
    st = tmp_path / "events"
    (st / "2026-11-24").mkdir(parents=True)
    (st / "eod_equity.csv").write_text(",".join(EOD_COLUMNS) + "\n2026-11-24,100010.0,39.86,2026-11-25T08:40:00+00:00\n")
    head = ",".join(ev_run.SCORES_COLUMNS)
    (st / "sleeve_scores.csv").write_text(
        head + "\n2026-11-24,cef_exdate_after,-210.0,213.5,3.5,3.5,1,,,33000.0000\n"
        "2026-11-24,_book,0,0,3.5,3.5,1,10.0,6.5,\n")
    (st / "2026-11-24" / "verify.json").write_text(json.dumps({
        "session_date": "2026-11-24", "ok": False, "reason": "x" * 400, "read_at": "t",
        "positions_after": {"ZZQQ": -7}, "orders": [{"client_order_id": "events-20261124-ZZQQ-1"}],
        "equity": {"equity": 100010.0, "last_equity": 100000.0, "change_usd": 10.0}}))
    sel = subprocess.run([sys.executable, "-I", "-c", ps._EVENTS_PNL_PY, str(st)],
                         capture_output=True, text=True, timeout=30)
    got = ps.events_pnl_readings(json.loads(sel.stdout), "vm")
    assert got["book_scores"]["value"]["rows"] == [["2026-11-24", "3.5", "10.0"]]
    assert got["eod_equity"]["value"]["rows"] == [["2026-11-24", "100010.0", "39.86"]]
    ver = subprocess.run([sys.executable, "-I", "-c", ps._EVENTS_VERIFY_PY, str(st)],
                         capture_output=True, text=True, timeout=30)
    s = json.loads(ver.stdout)
    assert s["ok"] is False and len(s["reason"]) == 150 and s["equity"] == 100010.0
    assert "ZZQQ" not in ver.stdout and "ZZQQ" not in sel.stdout, "no position or order id leaves the VM"


def test_a_reply_cut_inside_the_events_part_leaves_the_core_and_c4_measured(ssh_config):
    m = ps.vm(ssh_config=ssh_config, run=vm_run(vm_reply() + book_part(vm_reply()) + events_part(end=False)))
    assert m["arming"] == ps.ARMED and m["books"]["c4"]["arming"] == ps.ARMED
    b = m["books"]["events"]
    assert b["arming"] == ps.UNMEASURED and "events.END" in b[ps.UNMEASURED] and b["kind"] == "sleeves"


def test_render_prints_the_events_book_beside_c4(tmp_path, ssh_config):
    make_laptop(tmp_path, auto_armed=False)
    run = FakeRun(**laptop_run(loaded=(), disabled=LABELS).answers, ssh=(0, full_reply(), ""))
    d = ps.measure(run=run, home=tmp_path, ssh_config=ssh_config)
    lines = []
    ps.render_lines(d, lambda label, value="": lines.append(f"{label} {value}"))
    out = "\n".join(lines)
    assert "VM book events ARMED" in out and "DRY_RUN (send unit, loaded) 0" in out
    assert "plan active/enabled, send active/enabled, verify active/enabled, collect active/enabled" in out
    assert "(newest verify.json)" in out and "quantt_state/events/AUTO_ARMED" in out
    assert "eod_equity.csv 4 row(s), to 2026-11-24 · sleeve_scores.csv 2 row(s), to 2026-11-24" in out
    assert "newest plan 2026-11-25: decided, 12 order(s), not sent yet" in out
    assert d["verdict"]["prod"] == "vm", "the one-prod verdict is still the core's"


FAKE_SYSTEMCTL = """#!/bin/sh
# systemctl as the VM answers before the events installer writes the collect timer: LoadState
# not-found for it, and is-enabled failing on it exactly as one `is-enabled A B C D` did.
case "$1" in
  show) case "$5" in *collect*) echo not-found ;; *) echo loaded ;; esac ;;
  is-enabled)
    for u in "$@"; do
      case "$u" in
        is-enabled) ;;
        *collect*) echo "Failed to get unit file state for $u: No such file or directory" >&2; exit 1 ;;
        *verify*) echo disabled ;;
        *) echo enabled ;;
      esac
    done ;;
esac
"""


def test_the_real_timer_line_reads_each_timer_and_a_missing_collect_timer_is_not_installed_yet(tmp_path):
    """Release check of 573a1a4: one `systemctl is-enabled` of all four stopped at the missing
    collect timer, so the whole reading went UNMEASURED and printed raw dicts. The line the VM
    runs, run here under sh with a fake systemctl on PATH."""
    import os
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    (bin_ / "systemctl").write_text(FAKE_SYSTEMCTL)
    (bin_ / "systemctl").chmod(0o755)
    q_def = ps._REMOTE_TEMPLATE.splitlines()[0]
    line = next(ln for ln in ps.EVENTS_SCRIPT.splitlines() if ln.startswith("q events.timers_enabled"))
    r = subprocess.run(["sh", "-c", q_def + "\n" + line], capture_output=True, text=True, timeout=30,
                       env={**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}"})
    key, rc, text = r.stdout.rstrip("\n").split("\t", 2)
    got = {"load_state": (0, "loaded"), "dry_run": (0, "DRY_RUN=0"), "auto_armed": (0, "present"),
           "timers": (3, "active active active inactive"), key.split(".", 1)[1]: (int(rc), text)}
    b = ps._events_from_readings(got, "quantt-vm")
    assert b["timers_enabled"]["value"] == {"quantt-events-plan.timer": "enabled", "quantt-events-send.timer": "enabled",
                                            "quantt-events-verify.timer": "disabled",
                                            "quantt-events-collect.timer": ps.EVENTS_NOT_INSTALLED}
    assert b["arming"] == ps.ARMED and b["scheduled"]["why"] == "quantt-events-send.timer active"
    lines = []
    ps._render_events_book(lambda label, value="": lines.append(f"{label} {value}"), b, "VM book events")
    t = next(ln for ln in lines if ln.startswith("  timers"))
    assert t == ("  timers (active/enabled) plan active/enabled, send active/enabled, verify active/disabled, "
                 "collect not installed yet"), t
    assert "{" not in "\n".join(lines), "no raw dict on the page"


def test_a_timer_is_enabled_cannot_answer_is_that_timers_gap_alone(ssh_config):
    m = ps.vm(ssh_config=ssh_config, run=vm_run(full_reply(enabled="enabled enabled  enabled")))
    b = m["books"]["events"]
    assert b["timers_enabled"]["value"]["quantt-events-verify.timer"] is None
    assert b["arming"] == ps.ARMED, "arming is read from the send timer"
    lines = []
    ps._render_events_book(lambda label, value="": lines.append(f"{label} {value}"), b, "VM book events")
    assert "verify active/UNMEASURED, collect active/enabled" in "\n".join(lines)


# ---------------------------------------------------------------------- orient --

def _prod(events_files=None, events=True):
    from ops.tests.test_orient import _m, _pnl_files, _prod_section, EOD_UP_DOWN
    books = {"c4": {**_m("DRY"), "pnl": _pnl_files(eod=[["2026-01-02", "500.00", "0"], ["2026-01-05", "493.00", "-7.00"]])}}
    if events:
        books["events"] = {**_m("ARMED"), "kind": "sleeves",
                           "pnl": ps.events_pnl_readings(ev_pnl_raw() if events_files is None else events_files, "quantt-vm:/e")}
    return _prod_section(_m("OFF"), {**_m("ARMED"), "pnl": _pnl_files(eod=EOD_UP_DOWN), "books": books})


def test_orient_prints_the_events_record_with_its_own_columns_never_summed(capsys):
    from ops.tests.test_orient import _render_with
    import numpy as np
    sec = orient.pnl(_prod())
    e = sec["books"]["events"]
    o = e["official"]
    assert o["first_funded"] == {"date": "2026-11-19", "equity": 100000.0}
    assert o["cumulative_usd"] == pytest.approx(10.0) and o["n_sessions"] == 3
    assert o["hwm"] == {"date": "2026-11-24", "equity": 100010.0, "cumulative_usd": pytest.approx(10.0)}
    r = np.array([0.0, -29.86 / 100000.0, 39.86 / 99970.14])
    assert o["vol"]["annual"] == pytest.approx(r.std(ddof=1) * np.sqrt(252))
    rows = {x["date"]: x for x in e["table"]["rows"]}
    assert rows["2026-11-24"] == {"date": "2026-11-24", "official": 39.86, "snapshot": 39.86, "ledger": 41.25}
    assert rows["2026-11-20"]["snapshot"] == "no row" and "verdict" not in rows["2026-11-20"]
    assert sec["official"]["cumulative_usd"] == pytest.approx(30.0), "the core's, unchanged"
    assert sec["books"]["c4"]["official"]["cumulative_usd"] == pytest.approx(-7.0)
    out = _render_with(capsys, PNL=sec)
    assert "book events: official P&L" in out and "its own columns below; never summed" in out
    assert "+$10.00 over 3 session(s)" in out and "realised vol (official)" in out
    head = next(ln for ln in out.splitlines() if "official" in ln and "ledger" in ln and "date" in ln)
    assert "verdict" not in head and "auction" not in head
    assert "the runner's attribution, not the record" in out
    assert out.count("a SNAPSHOT, not the record") == 1, "the core's legend once, the events legend its own"


def test_orient_without_the_events_record_says_unmeasured_and_the_snapshot_stands_alone(capsys):
    from ops.tests.test_orient import _render_with
    sec = orient.pnl(_prod(events_files=ev_pnl_raw(eod_rows=None)))
    e = sec["books"]["events"]
    assert e["official"] == {"UNMEASURED": "no eod_equity.csv in quantt-vm:/e"}
    assert [(x["official"], x["snapshot"]) for x in e["table"]["rows"]] == [("UNMEASURED", -29.86), ("UNMEASURED", 39.86)]
    out = _render_with(capsys, PNL=sec)
    assert "UNMEASURED — no eod_equity.csv in quantt-vm:/e" in out


# ------------------------------------------------------------------ daily_page --

EV = [("2026-01-06", 50000.0, None), ("2026-01-07", 50100.0, 100.0)]


def test_the_page_reads_the_third_account_and_sums_all_three_over_their_common_sessions():
    page = dp.build(reply(full(eod_events=eod(EV))))
    ev = page["books"][2]
    assert ev["book"] == "events" and ev["official"]["equity"] == 50100.0 and ev["official"]["sessions"] == 1
    assert "risk" not in ev and "none is built for this account" in ev["unmeasured"][0]
    c = page["combined"]
    assert (c["books"], c["first"], c["last"], c["sessions"]) == (["cef", "c4", "events"], "2026-01-06", "2026-01-07", 1)
    assert c["equity"] == 100200.0 + 99800.0 + 50100.0 and c["left_out"] == []
    text = dp.render(page)
    assert "over the 1 session(s) all 3 have an official row for" in text and "## events" in text
    assert "emit eod_events /home/quantt/quantt_state/events/eod_equity.csv" in dp.REMOTE_SCRIPT
    assert "risk_events" not in dp.REMOTE_SCRIPT


def test_the_combined_line_restarts_when_the_events_history_begins_and_says_where_the_rest_is():
    """Team lead, 2026-11-25, "All three only": the line sums every account over the sessions all
    share, so it starts on the events account's first official session (2026-01-06 here, a session
    after cef's and c4's first), and one plain line says so."""
    page = dp.build(reply(full(eod_events=eod(EV))))
    r = page["combined"]["restart"]
    assert r == {"on": "2026-01-06", "by": ["events"], "before": ["cef", "c4"], "core_first": "2026-01-05"}
    text = dp.render(page)
    assert ("- The combined line restarts on 2026-01-06, when the events account's official history begins: it sums every "
            "account over the sessions all of them share (team lead, 2026-11-25). The cef + c4 record before "
            "that date is in each book's own section.") in text
    same_day = dp.build(reply(full(eod_events=eod([("2026-01-05", 50000.0, None)] + EV))))
    assert same_day["combined"]["restart"] is None and "restarts on" not in dp.render(same_day)


def test_a_book_behind_names_the_account_actually_ahead():
    """Release check of 573a1a4: with cef and c4 a session behind events, each read as "behind the
    other accounts". The account ahead is named."""
    page = dp.build(reply(full(eod_events=eod(EV + [("2026-01-08", 50200.0, 100.0)]))))
    assert page["combined"]["ahead"] == ["events"] and page["combined"]["last"] == "2026-01-07"
    text = dp.render(page)
    assert "- NOTE: cef (newest official row 2026-01-07) is behind events; the combined line stops" in text
    assert "- NOTE: c4 (newest official row 2026-01-07) is behind events; the combined line stops" in text
    assert "the other accounts" not in text


def test_without_its_history_the_events_account_is_named_and_left_out_of_the_combined_line():
    page = dp.build(reply(full(), missing={"eod_events": "/home/quantt/quantt_state/events/eod_equity.csv"}))
    assert page["combined"]["books"] == ["cef", "c4"] and page["combined"]["left_out"] == ["events"]
    text = dp.render(page)
    assert "- NOTE: events has no readable official history (its section says why); the combined line leaves it out" in text
    assert "- UNMEASURED: official P&L: /home/quantt/quantt_state/events/eod_equity.csv could not be read" in text


# ------------------------------------------- the events VERIFY word: PASS, WATCH or FAIL --
# Team lead, 2026-11-25: a day whose buying-power fit kept less than half the opening notional reads
# WATCH, "so it shows on the morning page". The runner branch (runner-rulings-20261124, a815f31)
# prints `<date> WATCH events <reason>`, exit 0, `ok` true and a `watch` list in verify.json. Before
# it merges the word is PASS or FAIL only. Both must read right, and WATCH is never shown as PASS.

WATCH_ITEM = "WATCH: the buying-power fit sent 31.2% of the opening notional, under 50% (team lead 2026-11-25)"


def summary(ok=True, watch=None, n_fails=0, reason="205 symbol(s) filled; ledger booked to 2026-11-25"):
    return json.dumps({"dir": "2026-11-25", "session_date": "2026-11-25", "ok": ok, "reason": reason,
                       "read_at": "2026-11-25T17:35:04-05:00", "equity": 100010.0, "last_equity": 100000.0,
                       "change_usd": 10.0, "n_fails": n_fails, "watch": watch})


@pytest.mark.parametrize("ok, watch, n_fails, word", [
    (True, None, 0, "PASS"),                 # today's runner: no `watch` key
    (False, None, 2, "FAIL"),
    (True, [], 0, "PASS"),                   # the runner branch: a fit ran and kept half or more
    (True, [WATCH_ITEM], 0, "WATCH"),
    (False, [WATCH_ITEM], 1, "FAIL"),        # FAIL outranks WATCH
])
def test_orient_shows_the_events_verdict_word_as_verify_wrote_it(ssh_config, ok, watch, n_fails, word):
    reason = (WATCH_ITEM + " | 205 symbol(s) filled") if word == "WATCH" else "205 symbol(s) filled"
    b = ps.vm(ssh_config=ssh_config, run=vm_run(full_reply(verify=summary(ok, watch, n_fails, reason))))["books"]["events"]
    v = b["verify_last"]["value"]
    assert (v["date"], v["verdict"]) == ("2026-11-25", word)
    assert v["line"].startswith(f"2026-11-25 {word} events ")
    lines = []
    ps._render_events_book(lambda label, value="": lines.append(f"{label} {value}"), b, "VM book events")
    verdict = next(ln for ln in lines if ln.startswith("  last verdict"))
    assert f"2026-11-25 {word} events" in verdict and (word == "PASS" or " PASS " not in verdict)
    # The items verify.json holds are listed whatever the word: under a FAIL they stay beside it.
    assert [ln for ln in lines if ln.startswith("  watch")] == ([f"  watch {WATCH_ITEM}"] if watch else [])


def test_the_events_word_is_the_runners_own_rule():
    """quantt/sleeves/run.py `_verdict` once the runner branch is merged; before it, the runner
    prints PASS when `ok` and FAIL otherwise, and writes no `watch`."""
    from quantt.sleeves import run as ev_run
    for ok in (True, False):
        for watch in (None, [], [WATCH_ITEM]):
            mine = ps.events_verdict_word({"ok": ok, "watch": watch, "n_fails": 0 if ok else 1})
            if hasattr(ev_run, "_verdict"):
                assert mine == ev_run._verdict(ok, watch), (ok, watch)
            elif not watch:
                assert mine == ("PASS" if ok else "FAIL"), (ok, watch)
            else:
                assert mine == ("WATCH" if ok else "FAIL")


@pytest.mark.parametrize("bad, why", [
    (summary(ok=True, n_fails=2), "`ok` is true beside 2 fail(s)"),
    (summary(watch="WATCH"), "`watch` is str, not a list"),
    (json.dumps({"ok": True, "session_date": "2026-11-25"}), "no count of `fails`"),
])
def test_a_verify_record_that_contradicts_itself_is_unmeasured_never_a_word(ssh_config, bad, why):
    b = ps.vm(ssh_config=ssh_config, run=vm_run(full_reply(verify=bad)))["books"]["events"]
    assert ps.UNMEASURED in b["verify_last"] and why in b["verify_last"][ps.UNMEASURED]


def test_the_real_verify_summary_carries_watch_as_the_runner_branch_writes_it(tmp_path):
    st = tmp_path / "events"
    (st / "2026-11-25").mkdir(parents=True)
    (st / "2026-11-25" / "verify.json").write_text(json.dumps({
        "session_date": "2026-11-25", "book": "events", "ok": True, "reason": WATCH_ITEM + " | booked",
        "fails": [], "problems": [], "watch": [WATCH_ITEM], "positions_after": {"ZZQQ": 5},
        "equity": {"equity": 100010.0, "last_equity": 100000.0, "change_usd": 10.0}}))
    ver = subprocess.run([sys.executable, "-I", "-c", ps._EVENTS_VERIFY_PY, str(st)],
                         capture_output=True, text=True, timeout=30)
    s = json.loads(ver.stdout)
    assert (s["n_fails"], s["watch"]) == (0, [WATCH_ITEM]) and ps.events_verdict_word(s) == "WATCH"
    assert "ZZQQ" not in ver.stdout


def test_the_runner_prints_its_verdict_in_the_shape_the_daily_page_reads():
    """daily_page reads `<date> <WORD> <book> <reason>` from the log; every verdict print of the
    events VERIFY has that shape (a word expression or PASS, then the book)."""
    import re as _re
    src = (REPO / "quantt" / "sleeves" / "run.py").read_text()
    prints = _re.findall(r'print\(f"\{F\} (\{[^}]*\}|PASS) \{cfg\.book\} ', src)
    assert len(prints) >= 3, prints


def _page(verdict_line=None, missing_log=False):
    parts = full(eod_events=eod(EV))
    if verdict_line is not None:
        parts["verify_events"] = verdict_line
    miss = {"verify_events": "/var/log/quantt/events/verify.out.log"} if missing_log else None
    return dp.build(reply(parts, missing=miss))


@pytest.mark.parametrize("line, word", [
    ("2026-01-07 PASS events 9 symbol(s) filled, 9 booking(s) (0 crossed inside the account); ledger booked to 2026-01-07", "PASS"),
    ("2026-01-07 FAIL events CCC holds ['CCC'] with no close on 2026-01-07 | ledger booked", "FAIL"),
    (f"2026-01-07 WATCH events {WATCH_ITEM} | 205 symbol(s) filled", "WATCH"),
])
def test_the_daily_page_shows_the_events_verdict_word_as_written(line, word):
    page = _page(line)
    ev = page["books"][2]
    assert ev["verify"]["word"] == word and ev["verify"]["date"] == "2026-01-07"
    text = dp.render(page)
    shown = next(ln for ln in text.splitlines() if ln.startswith("- Last VERIFY"))
    assert shown.startswith(f"- Last VERIFY 2026-01-07: **{word}** (")
    if word == "WATCH":
        assert "PASS" not in shown and "31.2% of the opening notional" in shown


@pytest.mark.parametrize("kw, why", [
    ({"verdict_line": ""}, "verify: no verdict line in /var/log/quantt/events/verify.out.log yet"),
    ({"missing_log": True}, "verify: /var/log/quantt/events/verify.out.log could not be read"),
    ({"verdict_line": "2026-01-07 OK events fine"}, "verify: the newest verdict line is not"),
    ({"verdict_line": "2026-01-07 PASS cef traded"}, "verify: the newest verdict line is not"),
])
def test_no_readable_events_verdict_is_unmeasured_and_named(kw, why):
    ev = _page(**kw)["books"][2]
    assert "verify" not in ev and any(u.startswith(why) for u in ev["unmeasured"]), ev["unmeasured"]


def test_the_real_remote_line_ships_only_the_newest_verdict_line(tmp_path):
    """The daily page's own line for the events verdict, run under sh against a log in the runner's
    output: verdict lines, a REFUSED run and a traceback that ends in an empty line. `sudo` is a fake
    that runs its arguments; the log root (root's /var/log/quantt since 2026-11-26) is moved under
    tmp_path."""
    import os
    log = tmp_path / "var_log_quantt" / "events" / "verify.out.log"
    log.parent.mkdir(parents=True)
    log.write_text("2026-11-23 PASS events 46 symbol(s) filled\n"
                   f"2026-11-24 WATCH events {WATCH_ITEM} | 205 symbol(s) filled\n"
                   "REFUSED verify: Refused: not verifiable now\n"
                   "FAIL verify: ValueError: x\nTraceback (most recent call last):\n  File x\nValueError: x\n\n")
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    (bin_ / "sudo").write_text('#!/bin/sh\nexec "$@"\n')
    (bin_ / "sudo").chmod(0o755)
    line = next(ln for ln in dp.REMOTE_SCRIPT.splitlines() if "verify_events" in ln)
    line = line.replace(dp.LOG_ROOT, str(tmp_path / "var_log_quantt"))
    r = subprocess.run(["sh", "-c", line], capture_output=True, text=True, timeout=30,
                       env={**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}"})
    got, missing = dp.sections(r.stdout)
    assert got == {"verify_events": f"2026-11-24 WATCH events {WATCH_ITEM} | 205 symbol(s) filled"} and not missing
    ev = dp.verdict_reading({"book": "events", "unmeasured": []}, got, missing)
    assert ev["verify"]["word"] == "WATCH"


def test_the_verdict_is_read_from_roots_log_dir_and_never_from_the_old_one(tmp_path):
    """THE LOG MOVED (daily_page docstring; team lead 2026-11-26): the events VERIFY's stdout is in root's
    /var/log/quantt/events. A verdict only in the old `<state>/events/logs/verify.out.log` is history and
    is not read in its place: the page says UNMEASURED and names the new file. Once the new file has a
    verdict, that is the one shown. Fails on the reader before the move, which read the old file."""
    import os
    state, logs = tmp_path / "quantt_state", tmp_path / "var_log_quantt"
    old = state / "events" / "logs" / "verify.out.log"
    old.parent.mkdir(parents=True)
    old.write_text("2026-11-27 PASS events 46 symbol(s) filled\n")
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    (bin_ / "sudo").write_text('#!/bin/sh\nexec "$@"\n')
    (bin_ / "sudo").chmod(0o755)
    line = next(ln for ln in dp.REMOTE_SCRIPT.splitlines() if "verify_events" in ln)
    assert "/var/log/quantt/events/verify.out.log" in line and "/home/quantt" not in line and "/logs/" not in line
    line = line.replace(dp.STATE_ROOT, str(state)).replace(dp.LOG_ROOT, str(logs))
    env = {**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}"}

    def read():
        r = subprocess.run(["sh", "-c", line], capture_output=True, text=True, timeout=30, env=env)
        got, missing = dp.sections(r.stdout)
        return dp.verdict_reading({"book": "events", "unmeasured": []}, got, missing)

    ev = read()
    assert "verify" not in ev and ev["unmeasured"] == [f"verify: {logs}/events/verify.out.log could not be read"]
    (logs / "events").mkdir(parents=True)
    (logs / "events" / "verify.out.log").write_text("2026-11-30 FAIL events CCC holds ['CCC'] | booked\n")
    ev = read()
    assert ev["verify"] == {"date": "2026-11-30", "word": "FAIL", "reason": "CCC holds ['CCC'] | booked"}


# ------------------------------------------- NO-OP: the core and C4 unchanged since f1003a8 --

def _without_events_block(lines: list) -> list:
    out, skipping = [], False
    for ln in lines:
        if ln.startswith("VM book events"):
            skipping = True
            continue
        if skipping and ln.startswith("  "):
            continue
        skipping = False
        out.append(ln)
    return out


def test_prod_state_core_and_c4_are_f1003a8s_with_no_events_record(tmp_path, ssh_config, monkeypatch):
    old = load_at_base("ops/prod_state.py", "prod_state_f1003a8", tmp_path, monkeypatch, base=BASE)
    reply_ = vm_reply() + book_part(vm_reply(dry="DRY_RUN=1")) + shadow_part()      # what the VM says today
    vo = old.vm(ssh_config=ssh_config, run=vm_run(reply_))
    vn = ps.vm(ssh_config=ssh_config, run=vm_run(reply_))
    assert vn["books"]["events"]["arming"] == ps.UNMEASURED
    vn = {**vn, "books": {k: b for k, b in vn["books"].items() if k != "events"}}
    assert vn == vo
    home = tmp_path / "home"
    make_laptop(home, auto_armed=False)
    lines = {}
    for name, mod in (("old", old), ("new", ps)):
        run = FakeRun(**laptop_run(loaded=(), disabled=LABELS).answers, ssh=(0, reply_, ""))
        d = mod.measure(run=run, home=home, ssh_config=ssh_config)
        got = []
        mod.render_lines(d, lambda label, value="": got.append(f"{label} {value}"))
        lines[name] = got
    assert any(ln.startswith("VM book events UNMEASURED") for ln in lines["new"])
    assert _without_events_block(lines["new"]) == lines["old"]


def test_orient_pnl_for_the_core_and_c4_is_f1003a8s_with_no_events_book(tmp_path, monkeypatch, capsys):
    new = orient.pnl(_prod(events=False))                 # first: it imports the spec reader both use
    old_mod = load_at_base("ops/orient.py", "orient_f1003a8", tmp_path, monkeypatch, base=BASE)
    old = old_mod.pnl(_prod(events=False))
    assert json.loads(json.dumps(new, default=str)) == json.loads(json.dumps(old, default=str))
    orient._render_pnl(new)
    a = capsys.readouterr().out
    old_mod._render_pnl(old)
    assert a == capsys.readouterr().out
    with_ev = orient.pnl(_prod())
    assert with_ev["books"]["c4"] == new["books"]["c4"] and with_ev["official"] == new["official"]
    assert with_ev["table"] == new["table"]


def _sections(text: str) -> dict:
    out, name = {}, None
    for ln in text.splitlines():
        if ln.startswith("## "):
            name = ln[3:]
            out[name] = []
        elif name is not None:
            out[name].append(ln)
    return out


def test_daily_page_core_c4_and_combined_are_f1003a8s_with_no_events_record(tmp_path, monkeypatch):
    old = load_at_base("ops/daily_page.py", "daily_page_f1003a8", tmp_path, monkeypatch, base=BASE)
    raw = reply(full(eod_c4=eod(C4), eod_cef=eod(CEF)))
    po, pn = old.build(raw), dp.build(raw)
    assert pn["books"][:2] == po["books"] and pn["books"][2]["book"] == "events"
    new_keys = ("left_out", "ahead", "restart")
    assert {k: v for k, v in pn["combined"].items() if k not in new_keys} == po["combined"]
    assert (pn["combined"]["left_out"], pn["combined"]["restart"]) == (["events"], None)
    so, sn = _sections(old.render(po)), _sections(dp.render(pn))
    assert sn["cef"] == so["cef"] and sn["c4"] == so["c4"]
    assert [ln for ln in sn["Combined"] if "events" not in ln] == so["Combined"]
    assert [ln for ln in sn["Combined"] if "events" in ln] == [
        "- NOTE: events has no readable official history (its section says why); the combined line leaves it out"]
