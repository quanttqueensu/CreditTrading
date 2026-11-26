"""The units' logs are root's (install_vm, THE LOGS ARE ROOT'S; N8 in
results/ops/IBKR_PAPER_MOVE_2026-11-25.md; team lead 2026-11-26, "Yes, in Sunday's release").

systemd opens a unit's StandardOutput=append: file as root. Until this change every book and report
unit appended into <state>/<book>/logs, which quantt owns, so a symlink quantt planted there would
have had root append to any file. WHAT THESE PIN
  * No unit the installer writes, for the core, C4 or `--reports`, appends to a path under the quantt
    home or a state directory; every one appends under LOG_ROOT/<book>. The contracts say the same
    for the real layout (/home/quantt): /var/log/quantt/<book>.
  * Against TODAY's installer (e3aa8ee, the head of sat-release-20261128, from git), the dry run's
    whole printed output and every unit file written differ only in their StandardOutput= and
    StandardError= lines and in the one directory step, which moved and say so.
  * The directories are made root:quantt 0750 (the test user stands in for both) and <state>/logs is
    left exactly as it was, a planted symlink in it included, its target never written.
  * A log directory that is a symlink, a file, the wrong owner or the wrong mode, or a /var/log others
    can write, is REFUSED at planning: in a dry run too, before any systemctl call or unit write, and
    the thing found is left as it was (never re-owned or followed).
  * Every reader follows: the event book's installer and the daily page name the same LOG_ROOT, and no
    RUNBOOK command reads a unit log under the state directory any more.
Each fails on e3aa8ee, whose units append to <state>/<book>/logs, but one guard that held before and
must keep holding: every template takes its log path from ${LOG_DIR}. The planted paths are spelled
out (`_root`), not read from the Layout, so an installer from before the change runs against them and
fails by not refusing.
Hermetic: test_install_vm's fake VM (local git, tmp dirs, a recording systemd).
"""
from __future__ import annotations

import os
import re
import stat
from dataclasses import replace
from pathlib import Path

import pytest

from quantt.deploy import install_vm as iv
from quantt.deploy.tests.test_install_vm import LOG_LINES, REAL_REPO, assert_only_logs_moved, moved_logs
from quantt.deploy.tests.test_install_vm_books import EOD, _run_with, _unit_bytes
from quantt.deploy.tests.test_install_vm_reports import ReportsWorld

TODAY = "e3aa8ee"          # sat-release-20261128's head when this was cut: the units the VM runs from Sunday


@pytest.fixture
def rw(tmp_path):
    return ReportsWorld(tmp_path)


def _all_three(w, capsys, mod=iv):
    """Core, then C4, then the report units, applied, through `mod`'s installer."""
    core = ["--tag", "v1", "--vault", "example-vault-x1", "--seed-from", str(w.seed), "--apply"]
    c4 = ["--tag", "v1", "--vault", "example-vault-x1", "--book", "c4", "--eod-from", EOD,
          "--seed-from", str(w.c4_seed), "--apply"]
    reports = ["--tag", "v1", "--vault", "example-vault-x1", "--reports", "--apply"]
    outs = []
    for argv in (core, c4, reports):
        rc, out = _run_with(mod, w, argv, capsys)
        assert rc == 0, out
        outs.append(out)
    return outs


EVERY_UNIT = iv.ALL_UNIT_FILES + iv.C4_VM.unit_files + iv.REPORT_UNIT_FILES


def _root(w) -> Path:
    """/var/log/quantt in the fake VM, spelled out (the module docstring says why)."""
    return w.tmp / "var" / "log" / "quantt"


def _log_targets(text: str) -> list:
    return [ln.split("append:", 1)[1] for ln in text.splitlines() if ln.startswith(LOG_LINES)]


# ------------------------------------------------------------------ no unit appends under /home/quantt

def test_no_rendered_unit_appends_under_the_quantt_home_or_a_state_dir(rw, capsys):
    _all_three(rw, capsys)
    lay = rw.layout
    seen = 0
    for name in EVERY_UNIT:
        text = lay.unit_path(name).read_text()
        targets = _log_targets(text)
        assert len(targets) == 2 or name.endswith(".timer"), name
        for t in targets:
            seen += 1
            assert not t.startswith(str(lay.home)) and "quantt_state" not in t and "/logs/" not in t, (name, t)
            book = Path(t).parent.name
            assert Path(t).parent == lay.log_root / book and book in iv.VM_BOOKS, (name, t)
    assert seen == 2 * sum(1 for n in EVERY_UNIT if n.endswith(".service"))


def test_the_contracts_on_the_real_layout_name_var_log_quantt():
    """What check_unit holds every rendered unit to, on the VM's own paths: /var/log/quantt/<book>."""
    lay = iv.Layout(Path("/home/quantt"))
    assert str(iv.LOG_ROOT) == "/var/log/quantt" and lay.log_root == iv.LOG_ROOT and iv.LOG_DIR_MODE == 0o750
    py, env = lay.venv_python, {"PATH": "/x", "PYTHONUNBUFFERED": "1", "DRY_RUN": "1"}
    contracts = []
    for vb in (iv.CORE_VM, iv.C4_VM):
        lb = replace(lay, book=vb.name)
        contracts.append(iv.expected_secret_service(python=py, layout=lb, env=env, vault="v", book=vb))
        contracts += [iv.expected_job_service(vj, python=py, layout=lb, env=env) for vj in vb.jobs]
    contracts += [iv.expected_report_service(vj, python=py, layout=lay, env=env) for vj in iv.REPORT_JOBS]
    targets = [v.split("append:", 1)[1] for c in contracts for k, v in c["Service"]
               if k in ("StandardOutput", "StandardError")]
    assert len(targets) == 2 * len(contracts)
    for t in targets:
        assert t.startswith("/var/log/quantt/") and not t.startswith("/home/"), t
    for b in iv.VM_BOOKS:
        assert replace(lay, book=b).log_dir == Path("/var/log/quantt") / b


def test_the_templates_take_their_log_paths_from_the_installer():
    """A template that wrote a literal path would bypass LOG_DIR: every log line uses ${LOG_DIR}."""
    tdir = REAL_REPO / iv.TEMPLATE_DIR
    lines = [(p.name, ln) for p in sorted(tdir.glob("*.service.tmpl")) for ln in p.read_text().splitlines()
             if ln.startswith(LOG_LINES)]
    assert lines and all("append:${LOG_DIR}/" in ln for _, ln in lines), lines


# ------------------------------------------------------------------ only the log lines differ from today's

def _today(tmp_path, monkeypatch):
    from scripts.cef.tests.noop_base import load_at_base
    return load_at_base("quantt/deploy/install_vm.py", f"install_vm_{TODAY}", tmp_path, monkeypatch, base=TODAY)


def test_every_unit_differs_from_todays_installer_only_in_its_log_lines(rw, tmp_path, monkeypatch, capsys):
    """Today's installer and this one in the same fake VM, as the older no-op proofs run theirs: the dry
    run for the core, C4 and the report units, then every unit each writes. Fails on e3aa8ee itself:
    nothing moves, and `assert_only_logs_moved` says so."""
    base = _today(tmp_path / "base", monkeypatch)
    w = rw
    core = ["--tag", "v1", "--vault", "example-vault-x1", "--seed-from", str(w.seed)]
    c4 = ["--tag", "v1", "--vault", "example-vault-x1", "--book", "c4", "--eod-from", EOD,
          "--seed-from", str(w.c4_seed)]
    reports = ["--tag", "v1", "--vault", "example-vault-x1", "--reports"]
    for argv in (core, c4, reports):
        if argv is c4:                                  # C4 installs beside an installed core
            assert _run_with(base, w, core + ["--apply"], capsys)[0] == 0
        rb, ob = _run_with(base, w, argv, capsys)
        rn, on = _run_with(iv, w, argv, capsys)
        assert rb == rn == 0, (ob, on)
        assert_only_logs_moved(ob, on, w.layout)
    _all_three(w, capsys, base)
    old = _unit_bytes(w, EVERY_UNIT)
    _all_three(w, capsys)
    new = _unit_bytes(w, EVERY_UNIT)
    for name in EVERY_UNIT:
        if name.endswith(".timer"):
            assert new[name] == old[name], name         # a timer has no log line: byte for byte
        else:
            assert_only_logs_moved(old[name].decode(), new[name].decode(), w.layout)
    assert new == {n: moved_logs(b.decode(), w.layout).encode() for n, b in old.items()}


# ------------------------------------------------------------------ made root's; the old logs left alone

def test_the_log_dirs_are_made_0750_and_the_old_logs_are_left_exactly_as_they_were(rw, capsys, tmp_path):
    lay = rw.layout
    old = lay.state_dir / "logs"                        # what a VM installed before this has
    old.mkdir(parents=True)
    (old / "session.out.log").write_text("the logs before the move\n")
    target = tmp_path / "elsewhere.txt"
    target.write_text("not a log\n")
    (old / "verify.out.log").symlink_to(target)        # planted, as the hole allowed
    before = {p.name: (os.lstat(p).st_mode, p.read_bytes() if not p.is_symlink() else os.readlink(p))
              for p in old.iterdir()}
    _all_three(rw, capsys)
    for d in (_root(rw), *(_root(rw) / b for b in iv.VM_BOOKS)):
        st = os.lstat(d)
        assert stat.S_ISDIR(st.st_mode) and not stat.S_ISLNK(st.st_mode), d
        assert (st.st_uid, st.st_gid, stat.S_IMODE(st.st_mode)) == (os.getuid(), os.getgid(), 0o750), d
    assert {p.name: (os.lstat(p).st_mode, p.read_bytes() if not p.is_symlink() else os.readlink(p))
            for p in old.iterdir()} == before
    assert target.read_text() == "not a log\n"
    assert not (lay.state_root / "c4" / "logs").exists()      # never made for a book installed after it


def test_the_step_says_where_the_logs_go_and_that_the_old_ones_stay(rw, capsys):
    rc, out = rw.run(capsys=capsys)
    assert rc == 0, out
    step = next(ln for ln in out.splitlines() if ln.startswith("WOULD") and " mkdir " in ln)
    assert step.endswith(iv.state_step_text(rw.layout))
    assert f"mkdir {rw.layout.log_dir} (the units' logs), root:quantt 0750" in step
    assert f"{rw.layout.old_log_dir} is left as it is" in step


# ------------------------------------------------------------------ refused at planning

def _symlink_book_dir(w, tmp):
    _root(w).mkdir(mode=0o750)
    os.chmod(_root(w), 0o750)
    target = tmp / "planted"
    target.mkdir()
    (_root(w) / "cef").symlink_to(target)
    return _root(w) / "cef", "is a symlink"


def _symlink_root(w, tmp):
    target = tmp / "planted"
    target.mkdir()
    _root(w).symlink_to(target)
    return _root(w), "is a symlink"


def _wrong_mode(w, tmp):
    _root(w).mkdir()
    os.chmod(_root(w), 0o750)
    (_root(w) / "cef").mkdir()
    os.chmod(_root(w) / "cef", 0o770)
    return _root(w) / "cef", "mode 0770, not root:quantt 0750"


def _a_file(w, tmp):
    _root(w).mkdir()
    os.chmod(_root(w), 0o750)
    (_root(w) / "cef").write_text("")
    return _root(w) / "cef", "is not a directory"


def _others_can_write_var_log(w, tmp):
    os.chmod(_root(w).parent, 0o777)
    return _root(w).parent, "others or quantt's group can write it"


@pytest.mark.parametrize("plant", [_symlink_book_dir, _symlink_root, _wrong_mode, _a_file,
                                   _others_can_write_var_log])
@pytest.mark.parametrize("apply", [False, True])
def test_a_bad_log_dir_is_refused_at_planning_and_left_as_it_was(rw, capsys, tmp_path, plant, apply):
    path, why = plant(rw, tmp_path)
    before = os.lstat(path)
    rc, out = rw.run(*(["--apply"] if apply else []), capsys=capsys)
    assert rc == 2 and "REFUSED:" in out and str(path) in out and why in out, out
    assert "WOULD 1." not in out and "DOING 1." not in out            # refused before any step
    assert rw.cmds.mutating() == []
    assert not rw.layout.units_dir.exists() or not list(rw.layout.units_dir.iterdir())
    after = os.lstat(path)
    assert (after.st_mode, after.st_uid, after.st_gid) == (before.st_mode, before.st_uid, before.st_gid)
    planted = tmp_path / "planted"
    assert not planted.exists() or list(planted.iterdir()) == []


def test_a_log_dir_with_the_wrong_owner_is_refused(rw, capsys):
    """The test user is root's stand-in, so a directory it owns has the wrong owner once root is
    someone else: the refusal names the owner it found, and nothing is re-owned."""
    _root(rw).mkdir()
    os.chmod(_root(rw), 0o750)
    me, gid = os.getuid(), os.getgid()
    rc, out = rw.run("--apply", capsys=capsys,
                     user_ids=lambda u: (me + 1, gid) if u == "root" else (me, gid))
    assert rc == 2 and f"{_root(rw)} is uid {me} gid {gid} mode 0750, not root:quantt 0750 " \
                       f"(uid {me + 1} gid {gid})" in out, out
    assert rw.cmds.mutating() == [] and os.lstat(_root(rw)).st_uid == me


@pytest.mark.parametrize("which", ["c4", "reports"])
def test_c4_and_the_report_units_refuse_a_planted_log_dir_too(rw, capsys, tmp_path, which):
    assert rw.run("--apply", capsys=capsys)[0] == 0                   # the core, as on the VM
    calls = len(rw.cmds.mutating())
    target = tmp_path / "planted"
    target.mkdir()
    _root(rw).mkdir(exist_ok=True)
    (_root(rw) / "c4").symlink_to(target)
    rc, out = (rw.c4("--apply", capsys=capsys) if which == "c4" else rw.reports("--apply", capsys=capsys))
    assert rc == 2 and f"{_root(rw) / 'c4'} is a symlink" in out, out
    assert len(rw.cmds.mutating()) == calls and list(target.iterdir()) == []


def test_an_install_over_a_correct_log_dir_goes_through_and_changes_nothing_there(rw, capsys):
    assert rw.run("--apply", capsys=capsys)[0] == 0
    d = _root(rw) / "cef"
    (d / "session.out.log").write_text("a day's output\n")
    st = os.lstat(d)
    assert rw.run("--apply", capsys=capsys)[0] == 0
    after = os.lstat(d)
    assert (after.st_ino, stat.S_IMODE(after.st_mode)) == (st.st_ino, 0o750)
    assert (d / "session.out.log").read_text() == "a day's output\n"


# ------------------------------------------------------------------ the readers follow

def test_the_event_installer_and_the_daily_page_name_the_same_log_root():
    from ops import daily_page as dp
    text = (REAL_REPO / "quantt/sleeves/deploy/install_events_vm.sh").read_text()
    assert re.search(r'^LOG_ROOT="([^"]+)"$', text, re.M).group(1) == str(iv.LOG_ROOT)
    assert re.search(r'^LOGS="([^"]+)"$', text, re.M).group(1) == "${LOG_ROOT}/events"
    assert f'-m {iv.LOG_DIR_MODE:o} "${{d}}"' in text and f"-perm {iv.LOG_DIR_MODE:o} " in text
    assert dp.LOG_ROOT == str(iv.LOG_ROOT)


RUNBOOK_READ = re.compile(r"\bsudo\b.*\b(tail|cat|less|grep|head)\b")


def test_no_runbook_command_reads_a_unit_log_under_a_state_dir():
    """The operator's commands are readers too (docs/RUNBOOK.md 8.3, 8.11, 8.12; the events README)."""
    for rel in ("docs/RUNBOOK.md", "quantt/sleeves/deploy/README.md"):
        bad = [(n, ln) for n, ln in enumerate((REAL_REPO / rel).read_text().splitlines(), 1)
               if RUNBOOK_READ.search(ln) and re.search(r"quantt_state/[^/\s]+/logs/|<state>/logs/", ln)]
        assert bad == [], (rel, bad)
    text = (REAL_REPO / "docs/RUNBOOK.md").read_text()
    for b in ("cef",):
        assert f"sudo tail -n 20 /var/log/quantt/{b}/secret.err.log" in text
