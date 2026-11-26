"""The events installer's units log to root's /var/log/quantt/events (install_events_vm.sh, THE LOGS
ARE ROOT'S; N8 in results/ops/IBKR_PAPER_MOVE_2026-11-25.md; team lead 2026-11-26, "Yes, in Sunday's
release").

As test_install_events_collect.py does, the script's own functions and settings are cut out of the
file and run under `sh` with every path in tmp_path; nothing reaches systemd, root or the network.
The test user stands in for root (LOG_OWNER) and its primary group for quantt's. WHAT THESE PIN
  * No unit the script writes appends under /home/quantt: every StandardOutput= and StandardError=
    target is /var/log/quantt/events/<unit>.{out,err}.log.
  * Against TODAY's script (e3aa8ee, sat-release-20261128's head, from git), write_units writes the
    same files and they differ only in those lines, each moved from <state>/logs/.
  * check_logs refuses a log directory that is a symlink, a file, the wrong owner or the wrong mode,
    and a /var/log that others can write, leaving it as it was; make_logs makes both levels 0750 and
    accepts them on a re-run; make_state no longer makes a log directory as quantt; main checks the
    logs before it changes anything and makes them before any unit is written.
Each fails on e3aa8ee's script, whose units log to <state>/logs and which has no check_logs.
"""
from __future__ import annotations

import grp
import os
import pwd
import stat
import subprocess
from pathlib import Path

import pytest

from quantt.sleeves.tests.test_install_events_collect import TEXT, assignments, function, sh

REPO = Path(__file__).resolve().parents[3]
REL = "quantt/sleeves/deploy/install_events_vm.sh"
TODAY = "e3aa8ee"
LOG_LINES = ("StandardOutput=append:", "StandardError=append:")
ME = pwd.getpwuid(os.getuid()).pw_name
MY_GROUP = grp.getgrgid(os.getgid()).gr_name


def _today_text() -> str:
    p = subprocess.run(["git", "-C", str(REPO), "show", f"{TODAY}:{REL}"], capture_output=True, text=True)
    assert p.returncode == 0, f"cannot read {REL} at {TODAY} from git: {p.stderr}"
    return p.stdout


def _fn(text: str, name: str) -> str:
    import re
    m = re.search(rf"^{name}\(\) \{{\n.*?^\}}\n", text, flags=re.M | re.S) or \
        re.search(rf"^{name}\(\) \{{ .*\}}$", text, flags=re.M)
    assert m, name
    return m.group(0) + "\n"


def _write_units(tmp_path: Path, text: str) -> dict:
    """write_units() of `text`, with `text`'s own settings, into tmp_path/units."""
    units = tmp_path / "units"
    units.mkdir(parents=True)
    body = [assignments(text), f'UNIT_DIR="{units}"', 'TAG="release-test-1"', 'EOD_FROM="2026-11-19"',
            'VAULT="example-vault-x1"', 'TWIN_LINE=""', 'AT_IBKR_EXIT=""'] + \
        [_fn(text, f) for f in ("die", "step", "unit_file", "job_service", "collect_units", "write_units")] + \
        ["write_units"]
    r = sh("\n".join(body), tmp_path)
    assert r.returncode == 0, r.stderr
    return {p.name: p.read_text() for p in sorted(units.iterdir())}


def test_no_unit_appends_under_the_quantt_home(tmp_path):
    units = _write_units(tmp_path, TEXT)
    services = [n for n in units if n.endswith(".service")]
    assert len(services) == 5
    for name in services:
        targets = [ln.split("append:", 1)[1] for ln in units[name].splitlines() if ln.startswith(LOG_LINES)]
        assert len(targets) == 2, name
        for t in targets:
            assert t.startswith("/var/log/quantt/events/") and "/home/" not in t and "quantt_state" not in t, (name, t)
    assert not any(ln.startswith(LOG_LINES) for n in units if n.endswith(".timer") for ln in units[n].splitlines())


def test_every_unit_differs_from_todays_script_only_in_its_log_lines(tmp_path):
    """Fails on e3aa8ee itself: nothing moves."""
    old = _write_units(tmp_path / "old", _today_text())
    new = _write_units(tmp_path / "new", TEXT)
    assert set(new) == set(old) and len(old) >= 9
    moved = 0
    for name in old:
        o, n = old[name].splitlines(), new[name].splitlines()
        assert len(o) == len(n), name
        for a, b in zip(o, n):
            if a == b:
                continue
            assert a.startswith(LOG_LINES), (name, a, b)
            assert b == a.replace("append:/home/quantt/quantt_state/events/logs/", "append:/var/log/quantt/events/"), (a, b)
            moved += 1
    assert moved == 2 * 5


def _logs(tmp_path: Path, *call, owner: str = ME) -> subprocess.CompletedProcess:
    """check_logs / make_logs with the log root under tmp_path/var/log and the test user as root."""
    root = tmp_path / "var" / "log" / "quantt"
    body = [assignments(), f'LOG_ROOT="{root}"', f'LOGS="{root}/events"', f'LOG_OWNER="{owner}"',
            f'RUN_USER="{MY_GROUP}"', f'STATE="{tmp_path}/state/events"'] + \
        [function(f) for f in ("die", "step", "is_log_dir", "check_logs", "make_logs")] + list(call)
    return sh("\n".join(body), tmp_path)


@pytest.fixture
def var_log(tmp_path):
    d = tmp_path / "var" / "log"
    d.mkdir(parents=True)
    os.chmod(d, 0o755)
    return d


def _mode(p: Path) -> tuple:
    st = os.lstat(p)
    return st.st_uid, st.st_gid, stat.S_IMODE(st.st_mode), stat.S_ISDIR(st.st_mode)


def test_make_logs_makes_both_levels_0750_and_accepts_them_again(tmp_path, var_log):
    r = _logs(tmp_path, "make_logs")
    assert r.returncode == 0, r.stderr
    for d in (var_log / "quantt", var_log / "quantt" / "events"):
        assert _mode(d) == (os.getuid(), os.getgid(), 0o750, True), d
    (var_log / "quantt" / "events" / "send.out.log").write_text("a day\n")
    r = _logs(tmp_path, "make_logs")
    assert r.returncode == 0, r.stderr
    assert (var_log / "quantt" / "events" / "send.out.log").read_text() == "a day\n"


def _plant_symlink(var_log, tmp_path):
    (var_log / "quantt").mkdir(mode=0o750)
    os.chmod(var_log / "quantt", 0o750)
    target = tmp_path / "planted"
    target.mkdir()
    (var_log / "quantt" / "events").symlink_to(target)
    return var_log / "quantt" / "events", "is a symlink"


def _plant_root_symlink(var_log, tmp_path):
    target = tmp_path / "planted"
    target.mkdir()
    (var_log / "quantt").symlink_to(target)
    return var_log / "quantt", "is a symlink"


def _wrong_mode(var_log, tmp_path):
    (var_log / "quantt").mkdir()
    os.chmod(var_log / "quantt", 0o750)
    (var_log / "quantt" / "events").mkdir()
    os.chmod(var_log / "quantt" / "events", 0o770)
    return var_log / "quantt" / "events", "0750 directory"


def _a_file(var_log, tmp_path):
    (var_log / "quantt").mkdir()
    os.chmod(var_log / "quantt", 0o750)
    (var_log / "quantt" / "events").write_text("")
    return var_log / "quantt" / "events", "0750 directory"


def _var_log_open(var_log, tmp_path):
    os.chmod(var_log, 0o777)
    return var_log, "can be written by others"


@pytest.mark.parametrize("plant", [_plant_symlink, _plant_root_symlink, _wrong_mode, _a_file, _var_log_open])
@pytest.mark.parametrize("call", ["check_logs", "make_logs"])
def test_a_bad_log_dir_is_refused_and_left_as_it_was(tmp_path, var_log, plant, call):
    path, why = plant(var_log, tmp_path)
    before = _mode(path)
    r = _logs(tmp_path, call)
    assert r.returncode == 2 and "REFUSED" in r.stderr and str(path) in r.stderr and why in r.stderr, r.stderr
    assert _mode(path) == before
    planted = tmp_path / "planted"
    assert not planted.exists() or list(planted.iterdir()) == []


def test_a_log_dir_with_the_wrong_owner_is_refused(tmp_path, var_log):
    (var_log / "quantt").mkdir()
    os.chmod(var_log / "quantt", 0o750)
    other = "root" if os.getuid() != 0 else "nobody"
    r = _logs(tmp_path, "make_logs", owner=other)
    assert r.returncode == 2 and f"{var_log / 'quantt'} is not a {other}:{MY_GROUP} 0750 directory" in r.stderr, r.stderr
    assert _mode(var_log / "quantt") == (os.getuid(), os.getgid(), 0o750, True)
    assert not (var_log / "quantt" / "events").exists()


def test_make_state_no_longer_makes_a_log_dir_as_quantt_and_main_orders_the_log_steps():
    assert "LOGS" not in function("make_state")
    order = [ln.strip() for ln in function("main").splitlines()]
    assert order.index("check_logs") < order.index("grant_acl"), "refuse before the first change"
    assert order.index("make_state") < order.index("make_logs") < order.index("write_units")
    assert "check_logs" in function("make_logs")
