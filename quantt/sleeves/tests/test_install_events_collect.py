"""The events installer's P&L-of-record unit (quantt/sleeves/deploy/install_events_vm.sh, THE P&L OF
RECORD; docs/ROADMAP.md 7.3; team lead 2026-11-25, "Build now, ship Saturday").

The installer is a root shell script and is never run here. These tests cut its own functions and
variable assignments out of the file and run them under `sh` with the unit directory pointed at
tmp_path: the rendered collect service and timer are the ones the script writes, the parse is the
one it runs, and nothing reaches systemd, root or the network.

WHAT THESE PIN
  * The collect service runs `python -m quantt.collect --book events` as quantt, in the events state
    directory (the name the collector requires), with the events key file, the installer's
    --eod-from as QUANTT_EOD_FROM, DRY_RUN=1, and the clone read-only.
  * Its timer fires only between 17:20 and 08:50 New York: never in the trading day, so never beside
    an events PLAN or SEND on the same account's request budget.
  * --eod-from is required on install, checked for shape and refused when after today; uninstall
    needs none. The collect units are in the lists uninstall removes and enable starts.
  * main() checks the date with the collector's own parser after the clone is checked and before
    any unit is written.
Each fails on f1003a8's installer, which had no collect unit and refused `--eod-from` as unknown.
"""
import datetime as dt
import re
import subprocess
from pathlib import Path

import pytest

from quantt.collect import collect as co

SCRIPT = Path(__file__).resolve().parents[1] / "deploy" / "install_events_vm.sh"
TEXT = SCRIPT.read_text()


def function(name: str) -> str:
    """The script's own definition of `name`: a one-line `name() { ...; }` or a block to `}`."""
    m = (re.search(rf"^{name}\(\) \{{ .*\}}$", TEXT, flags=re.M)
         or re.search(rf"^{name}\(\) \{{\n.*?^\}}\n", TEXT, flags=re.M | re.S))
    assert m, f"no function {name}() in {SCRIPT.name}"
    return m.group(0) + "\n"


def assignments(text: str = TEXT) -> str:
    """The script's own top-level settings (RUN_USER, PROD, STATE, ENV_FILE, ...), in order; `text`
    is another version of the script (a no-op proof's base, read from git)."""
    pat = re.compile(r'([A-Z_]+="[^"`$]*(?:\$\{[A-Z_]+\}[^"`$]*)*")\s*(?:#.*)?')
    lines = [m.group(1) for ln in text.splitlines() if (m := pat.fullmatch(ln))]
    assert any(ln.startswith("STATE=") for ln in lines) and any(ln.startswith("ENV_FILE=") for ln in lines)
    return "\n".join(lines)


def sh(body: str, tmp_path: Path) -> subprocess.CompletedProcess:
    script = tmp_path / "run.sh"
    script.write_text("set -eu\n" + body + "\n")
    return subprocess.run(["sh", str(script)], capture_output=True, text=True, timeout=30)


def render(tmp_path: Path, eod_from="2026-11-19") -> dict:
    units = tmp_path / "units"
    units.mkdir()
    r = sh("\n".join([assignments(), f'UNIT_DIR="{units}"', 'TAG="release-test-1"', f'EOD_FROM="{eod_from}"',
                      function("die"), function("unit_file"), function("collect_units"), "collect_units"]),
           tmp_path)
    assert r.returncode == 0, r.stderr
    return {p.name: p.read_text() for p in units.iterdir()}


def keys(unit: str, key: str) -> list:
    return [ln.split("=", 1)[1] for ln in unit.splitlines() if ln.startswith(key + "=")]


def test_the_collect_service_runs_the_collectors_events_book_read_only_and_disarmed(tmp_path):
    u = render(tmp_path)
    assert sorted(u) == ["quantt-events-collect.service", "quantt-events-collect.timer"]
    svc = u["quantt-events-collect.service"]
    env = dict(e.split("=", 1) for e in keys(svc, "Environment"))
    assert keys(svc, "Environment").count("DRY_RUN=1") == 1 and env["DRY_RUN"] == "1"
    assert env["QUANTT_STATE_DIR"] == "/home/quantt/quantt_state/events"
    assert Path(env["QUANTT_STATE_DIR"]).name == co.BOOKS["events"]["state_dir_name"]
    assert env["QUANTT_ENV_FILE"] == "/run/quantt-events/alpaca.env"
    assert env["QUANTT_EOD_FROM"] == "2026-11-19"
    assert co.eod_from_from_env("events", env) == dt.date(2026, 11, 19)
    (cmd,) = keys(svc, "ExecStart")
    assert cmd == "/home/quantt/venv/bin/python -B -m quantt.collect --book events"
    assert "events" in co.BOOKS and co.BOOKS["events"]["steps"] == ("eod_equity",)
    assert keys(svc, "User") == ["quantt"] and keys(svc, "ReadOnlyPaths") == ["/home/quantt/prod/quantt-alpaca"]
    assert keys(svc, "Wants") == keys(svc, "After") == ["quantt-events-secret.service"]
    assert not keys(svc, "Requires"), "Wants= only: a key rotation must never stop a run"
    assert keys(svc, "StandardOutput") == ["append:/var/log/quantt/events/collect.out.log"]     # root's (THE LOGS ARE ROOT'S)
    assert "QUANTT_SLEEVES_DECISIONS_DIR" not in svc, "the collector reads no shadow decision"


def expand(spec: str) -> list:
    """`*-*-* 17..23:20:00` -> [(17, 20), ..., (23, 20)]: the only shapes the timer uses."""
    m = re.fullmatch(r"\*-\*-\* (\d\d)\.\.(\d\d):(\d\d):00", spec)
    assert m, spec
    return [(h, int(m.group(3))) for h in range(int(m.group(1)), int(m.group(2)) + 1)]


def test_the_timer_fires_from_1720_to_0850_and_never_in_the_trading_day(tmp_path):
    t = render(tmp_path)["quantt-events-collect.timer"]
    slots = sorted(s for spec in keys(t, "OnCalendar") for s in expand(spec))
    assert len(slots) == 2 * (7 + 9) and len(set(slots)) == len(slots)
    assert min(s for s in slots if s[0] >= 12) == (17, 20), "the first slot after a half day's 17:00 stamp"
    assert max(s for s in slots if s[0] < 12) == (8, 50), "the last slot before the 09:45 plan"
    assert not [s for s in slots if 9 <= s[0] < 17], "a slot inside the trading day"
    assert {m for _h, m in slots} == {20, 50}, "clear of :00/:30 sessions, :10/:40 collectors, :15/:45 plans"
    assert keys(t, "Persistent") == ["false"] and keys(t, "AccuracySec") == ["1s"]
    assert keys(t, "Unit") == ["quantt-events-collect.service"]


def parse(tmp_path: Path, *args) -> subprocess.CompletedProcess:
    quoted = " ".join(f"'{a}'" for a in args)
    return sh("\n".join([assignments(), 'MODE="install"', 'VAULT=""', 'EOD_FROM=""', "KEEP_STATE=0",
                         function("die"), function("usage"), function("check_eod_from_shape"),
                         function("parse"), f"parse {quoted}", 'echo "EOD_FROM=${EOD_FROM} MODE=${MODE}"']),
              tmp_path)


@pytest.mark.parametrize("args, why", [
    (("--vault", "v"), "--eod-from YYYY-MM-DD is required"),
    (("--vault", "v", "--eod-from"), "--eod-from needs a date"),
    (("--vault", "v", "--eod-from", "26-11-19"), "is not a date YYYY-MM-DD"),
    (("--vault", "v", "--eod-from", "2026-11-19x"), "is not a date YYYY-MM-DD"),
    (("--vault", "v", "--eod-from", "2026-13-01"), "is not a calendar date"),
    (("--vault", "v", "--eod-from", "2026-11-00"), "is not a calendar date"),
    (("--vault", "v", "--eod-from", (dt.date.today() + dt.timedelta(days=2)).isoformat()), "is after today"),
])
def test_install_refuses_a_missing_or_malformed_account_start(tmp_path, args, why):
    r = parse(tmp_path, *args)
    assert r.returncode == 2 and why in r.stderr and "REFUSED" in r.stderr, (r.stdout, r.stderr)


def test_install_takes_the_account_start_and_uninstall_needs_none(tmp_path):
    r = parse(tmp_path, "--vault", "v", "--eod-from", "2026-11-19", "--keep-state")
    assert r.returncode == 0 and r.stdout.strip() == "EOD_FROM=2026-11-19 MODE=install", r.stderr
    r = parse(tmp_path, "uninstall")
    assert r.returncode == 0 and r.stdout.strip() == "EOD_FROM= MODE=uninstall", r.stderr


def test_the_collect_units_are_enabled_checked_and_removed_with_the_rest():
    timers = re.search(r'^TIMERS="([^"]+)"$', TEXT, flags=re.M).group(1).split()
    services = re.search(r'^SERVICES="([^"]+)"$', TEXT, flags=re.M).group(1).split()
    assert "quantt-events-collect.timer" in timers and "quantt-events-collect.service" in services
    w = function("write_units")
    assert "collect_units" in w and w.index("collect_units") < w.index("for u in ${SERVICES}"), \
        "the DRY_RUN=1 check must cover the collect service"
    assert "${TIMERS}" in function("enable_units") and "${TIMERS} ${SERVICES}" in function("uninstall")


def test_main_checks_the_start_with_the_collectors_parser_before_writing_a_unit():
    body = function("main")
    order = [body.index(s) for s in ("check_release", "check_eod_from", "write_units")]
    assert order == sorted(order), body
    chk = function("check_eod_from")
    assert "eod_from_from_env(\"events\"" in chk and "${COLLECT_FILE}" in function("check_release")
    assert 'COLLECT_FILE="quantt/collect/collect.py"' in TEXT
