"""The C4 plan feed: only the feed's fields leave, C4's state is never written, and it refuses outside its sandbox."""
import ast
import datetime as dt
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from scripts.ops import c4_shadow_feed as feed

REPO = Path(__file__).resolve().parents[3]
INSTALLER = REPO / "scripts" / "ops" / "deploy" / "install_c4_shadow_feed_vm.sh"
FEED_KEYS = {"book", "session_date", "asof", "plan_sha", "equity", "targets", "plan_json_sha256"}


def _plan(session="2026-12-01", asof="2026-11-30", status="decided", **over):
    """A plan.json in the shape quantt/session/run.py writes for a late-market decide."""
    p = {"book": "c4", "spec_id": "c4_families.v5.20261103", "session_date": session, "asof": asof,
         "equity": 101_340.55, "opening_session": False, "plan_sha": "f" * 64, "mode": "scheduled",
         "orders": [{"symbol": "AAA", "side": "buy", "qty": 10, "client_order_id": "c4-20261201-AAA-1"}],
         "targets": {"AAA": {"current": 90, "target": 100, "kind": "weight", "reason": "cef discount"},
                     "BBB": {"current": -40, "target": -40, "kind": "qty", "reason": "cef band hold"},
                     "CCC": {"current": 0, "target": 0, "kind": "flat", "reason": "cef illiquid"}},
         "notes": {}, "refusals": [], "borrow_warnings": [], "execution": "late_market",
         "send_window": ["2026-12-01T15:52:00-05:00", "2026-12-01T15:58:00-05:00"],
         "closes": {"AAA": 20.5, "CCC": 9.25}, "status": status, "preflight": {"worst_day_usd": 1.0}}
    p.update(over)
    return p


def _state(tmp_path, *plans):
    st = tmp_path / "quantt_state" / "c4"
    for p in plans:
        d = st / p["session_date"]
        d.mkdir(parents=True, exist_ok=True)
        (d / "plan.json").write_text(json.dumps(p, indent=1, sort_keys=True))
        (d / "DECIDED").write_text("PLANNED at x\n")
    out = tmp_path / "feed" / "c4"
    out.mkdir(parents=True)
    return st, out


SINCE = dt.date(2026, 11, 1)


def _tree(root):
    return {str(p.relative_to(root)): (hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns,
                                       stat.S_IMODE(p.stat().st_mode))
            for p in sorted(root.rglob("*")) if p.is_file()}


def test_only_the_feeds_fields_leave_c4s_plan(tmp_path):
    st, out = _state(tmp_path, _plan())
    lines, rc = feed.export(st, out, since=SINCE)
    assert rc == 0 and "wrote" in lines[0]
    rec = json.loads((out / "2026-12-01.json").read_text())
    assert set(rec) == FEED_KEYS
    assert rec["targets"] == {"AAA": {"shares": 100, "close": 20.5}, "BBB": {"shares": -40, "close": None},
                              "CCC": {"shares": 0, "close": 9.25}}
    assert rec["asof"] == "2026-11-30" and rec["equity"] == 101_340.55 and rec["plan_sha"] == "f" * 64
    assert rec["plan_json_sha256"] == hashlib.sha256((st / "2026-12-01" / "plan.json").read_bytes()).hexdigest()
    text = (out / "2026-12-01.json").read_text()
    for private in ("orders", "current", "client_order_id", "preflight", "spec_id", "send_window"):
        assert private not in text


def test_c4s_state_is_byte_identical_after_an_export(tmp_path):
    st, out = _state(tmp_path, _plan(), _plan(session="2026-12-02", asof="2026-12-01", status="refused"))
    before = _tree(st)
    feed.export(st, out, since=SINCE)
    feed.export(st, out, since=SINCE)
    assert _tree(st) == before
    assert sorted(p.name for p in out.iterdir()) == ["2026-12-01.json"]


def test_a_feed_file_is_0640_with_the_directorys_group(tmp_path):
    st, out = _state(tmp_path, _plan())
    old = os.umask(0o077)                       # a narrower umask than the unit's must not narrow the file
    try:
        feed.export(st, out, since=SINCE)
    finally:
        os.umask(old)
    s = os.stat(out / "2026-12-01.json")
    assert stat.S_IMODE(s.st_mode) == 0o640 and s.st_gid == os.stat(out).st_gid


def test_a_file_that_did_not_take_the_directorys_group_refuses(tmp_path):
    out = tmp_path / "o"
    out.mkdir()
    with pytest.raises(feed.FeedError, match="setgid"):
        feed._write(out / "2026-12-01.json", "{}\n", gid=os.stat(out).st_gid + 1)


def test_it_is_idempotent_and_follows_a_deliberate_re_decide(tmp_path):
    st, out = _state(tmp_path, _plan())
    feed.export(st, out, since=SINCE)
    first = (out / "2026-12-01.json").read_bytes()
    lines, rc = feed.export(st, out, since=SINCE)
    assert rc == 0 and "unchanged" in lines[0] and (out / "2026-12-01.json").read_bytes() == first
    (st / "2026-12-01" / "plan.json").write_text(json.dumps(_plan(plan_sha="e" * 64)))
    lines, rc = feed.export(st, out, since=SINCE)
    assert rc == 0 and "replaced plan_sha ffffffffffff" in lines[0]
    assert json.loads((out / "2026-12-01.json").read_text())["plan_sha"] == "e" * 64


def test_a_decided_plan_that_disappears_is_kept_and_flagged(tmp_path):
    st, out = _state(tmp_path, _plan())
    feed.export(st, out, since=SINCE)
    (st / "2026-12-01" / "plan.json").unlink()
    lines, rc = feed.export(st, out, since=SINCE)
    assert rc == 3 and lines[0].startswith("WARNING") and (out / "2026-12-01.json").exists()


def test_refused_plans_are_not_exported_and_a_plan_without_status_refuses(tmp_path):
    st, out = _state(tmp_path, _plan(status="refused"))
    lines, rc = feed.export(st, out, since=SINCE)
    assert rc == 0 and lines == ["2026-12-01: refused, not exported"] and not list(out.iterdir())
    p = _plan()
    del p["status"]
    (st / "2026-12-01" / "plan.json").write_text(json.dumps(p))
    with pytest.raises(feed.FeedError, match="no status"):
        feed.export(st, out, since=SINCE)


def test_sessions_before_the_window_are_not_read(tmp_path):
    st, out = _state(tmp_path, _plan())
    (st / "2026-12-01" / "plan.json").write_text("not json")
    lines, rc = feed.export(st, out, since=dt.date(2026, 12, 2))
    assert (lines, rc) == ([], 0)
    with pytest.raises(feed.FeedError, match="not JSON"):
        feed.export(st, out, since=SINCE)


@pytest.mark.parametrize("over, match", [
    ({"book": "cef"}, "not c4"),
    ({"session_date": "2026-12-02"}, "not its directory"),
    ({"asof": "2026-12-01"}, "not before"),
    ({"equity": 0}, "equity"),
    ({"plan_sha": ""}, "plan_sha"),
    ({"targets": {"AAA": {"target": 1.5}}}, "whole shares"),
    ({"targets": {"AAA": {"target": True}}}, "whole shares"),
    ({"closes": {"AAA": -1.0}}, "close"),
    ({"closes": None}, "closes"),
    ({"targets": {"AAA1": {"target": 1}}}, "ticker"),
    ({"targets": {"brk.b": {"target": 1}}}, "ticker"),
])
def test_a_malformed_plan_refuses_by_name(tmp_path, over, match):
    p = _plan(**over)
    st, out = _state(tmp_path, {**p, "session_date": "2026-12-01"})
    (st / "2026-12-01" / "plan.json").write_text(json.dumps(p))
    with pytest.raises(feed.FeedError, match=match):
        feed.export(st, out, since=SINCE)


def test_it_refuses_a_feed_inside_the_state_or_a_state_not_named_c4(tmp_path):
    st, _ = _state(tmp_path, _plan())
    with pytest.raises(feed.FeedError, match="outside C4's state"):
        feed.export(st, st / "2026-12-01", since=SINCE)
    other = tmp_path / "cef"
    other.mkdir()
    with pytest.raises(feed.FeedError, match="its name must be"):
        feed.export(other, tmp_path / "feed" / "c4", since=SINCE)


def test_outside_its_sandbox_it_refuses(tmp_path, monkeypatch, capsys):
    st, out = _state(tmp_path, _plan())
    rc = feed.main(["--state", str(st), "--out", str(out), "--days", "7", "--require-sandbox"])
    assert rc == 2 and "writable" in capsys.readouterr().err and not list(out.iterdir())
    keys = tmp_path / "run" / "quantt-c4"
    keys.mkdir(parents=True)
    monkeypatch.setattr(feed, "KEY_GLOB", str(tmp_path / "run" / "quantt*"))
    monkeypatch.setattr(feed.os, "access", lambda p, mode: Path(p) == keys)
    monkeypatch.setattr(feed, "_inet_socket_opens", lambda: False)
    assert feed.sandbox_problems(st) == [f"runtime directories that hold keys are reachable: {[str(keys)]}"]
    monkeypatch.setattr(feed.os, "access", lambda p, mode: False)
    assert feed.sandbox_problems(st) == []
    monkeypatch.setattr(feed, "_inet_socket_opens", lambda: True)
    assert feed.sandbox_problems(st) == ["an internet socket can be opened"]


def test_the_symbol_pattern_is_the_shadow_readers():
    """The same literal is pinned on the shadow branch against shadow/fetch/c4_plans.py's _SYMBOL."""
    assert feed._SYMBOL.pattern == r"[A-Z]{1,5}(?:[./][A-Z])?"


def test_it_imports_only_the_standard_library():
    tree = ast.parse(Path(feed.__file__).read_text())
    mods = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    mods |= {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
    assert mods <= set(sys.stdlib_module_names) | {"__future__"}, mods


def _units():
    out = subprocess.run(["sh", str(INSTALLER), "print-units", "--tag", "release-20990101-1"],
                         capture_output=True, text=True, check=True).stdout
    service, timer = out.split("-----\n")
    kv = lambda t: [ln.split("=", 1) for ln in t.splitlines() if "=" in ln and not ln.startswith("#")]   # noqa: E731
    return dict(kv(service)), kv(timer)


def test_the_unit_is_sandboxed_and_runs_the_script_with_its_check():
    s, _ = _units()
    assert s["User"] == "quantt" and s["Type"] == "oneshot"
    assert s["ExecStart"].endswith("--require-sandbox") and " -I " in s["ExecStart"]
    assert "/home/quantt/prod/quantt-alpaca/scripts/ops/c4_shadow_feed.py" in s["ExecStart"]
    want = {"PrivateNetwork": "yes", "RestrictAddressFamilies": "AF_UNIX", "ProtectSystem": "strict",
            "ProtectHome": "tmpfs", "ReadWritePaths": "/srv/quantt-shadow-feed/c4", "NoNewPrivileges": "yes",
            "ProtectProc": "invisible", "ProcSubset": "pid"}
    assert {k: s[k] for k in want} == want
    assert s["BindReadOnlyPaths"].split()[0] == "/home/quantt/quantt_state/c4"
    assert "ReadWritePaths" in s and "/home" not in s["ReadWritePaths"]


def test_every_key_directory_on_the_vm_is_inaccessible_to_it():
    """Pinned to the runtime directories the other installers create (the script's check refuses on any other)."""
    from quantt.deploy import install_vm as iv
    s, _ = _units()
    hidden = {p.lstrip("-") for p in s["InaccessiblePaths"].split()}
    known = {iv.CORE_VM.runtime_dir, iv.C4_VM.runtime_dir, iv.REPORT_RUNTIME_DIR, "quantt-events", "quantt-shadow",
             "quantt-site"} | {k.runtime_dir for k in iv.REPORT_PNL_KEYS.values()}
    # the IBKR twin's (2026-11-29): its two secret folders, the Gateway's IBC folder (the rendered config
    # carries the paper login) and the firewall status the probe writes
    known |= {"quantt-ibgw", "quantt-ibgw-ibc", "quantt-ibgw-status", "quantt-twin"}
    assert hidden == {f"/run/{d}" for d in known}
    twin = (REPO / "quantt/deploy/install_twin_vm.sh").read_text()
    assert "RuntimeDirectory=quantt-ibgw-ibc" in twin
    assert 'STATUS_DIR="/run/quantt-ibgw-status"' in (REPO / "quantt/deploy/vm/ibgw_check_firewall.sh").read_text()
    assert "quantt-ibgw" in twin and "quantt-twin" in twin
    for sh, name in (("quantt/sleeves/deploy/install_events_vm.sh", 'RUN_NAME="quantt-events"'),
                     ("shadow/deploy/install_shadow_vm.sh", "RuntimeDirectory=quantt-shadow"),
                     ("dashboard/deploy/install_site_vm.sh", "RuntimeDirectory=quantt-site")):
        assert name in (REPO / sh).read_text(), sh


def test_the_timer_runs_after_c4s_evening_slots_and_before_the_shadow_runs_0720():
    _, timer = _units()
    cal = [v for k, v in timer if k == "OnCalendar"]
    assert cal == ["*-*-* 22,23,00:15,45:00", "*-*-* 01:15:00", "*-*-* 06:15,45:00", "*-*-* 07:15:00"]
    shadow = (REPO / "shadow" / "deploy" / "install_shadow_vm.sh").read_text()
    assert "OnCalendar=Mon..Sat *-*-* 07:20:00" in shadow                # Monday too: a 06:00 Monday decide is read
    assert dict(timer)["Persistent"] == "false"


def test_nothing_that_leaves_the_vm_reads_the_private_scoreboard_or_the_feed():
    """The site copies SCOREBOARD.md only (team lead, 2026-11-25: keep the C4 books off the site)."""
    site = (REPO / "dashboard" / "deploy" / "install_site_vm.sh").read_text()
    assert 'SHADOW_SCOREBOARD="/home/quantt-shadow/shadow_state/SCOREBOARD.md"' in site
    for p in [*(REPO / "dashboard").rglob("*.py"), *(REPO / "dashboard").rglob("*.sh"), *(REPO / "dashboard").rglob("*.js")]:
        text = p.read_text()
        assert "SCOREBOARD_ALL" not in text and "quantt-shadow-feed" not in text, p


def test_the_installer_has_a_dry_run_and_writes_only_its_two_units():
    sh = INSTALLER.read_text()
    assert re.search(r"^\s*--dry-run\) DRY=1", sh, flags=re.M)
    assert re.findall(r'^SERVICE="([^"]+)"', sh, flags=re.M) == ["quantt-c4-shadow-feed.service"]
    body = sh.split("set -eu", 1)[1]                      # it is run under sudo; it never calls it itself
    assert not re.search(r"(^|[;&|(`]\s*)sudo\s", body, flags=re.M)
    assert subprocess.run(["sh", "-n", str(INSTALLER)]).returncode == 0
    un = body.split("do_uninstall() {", 1)[1].split("\n}\n", 1)[0]
    assert 'if [ "${DRY}" -eq 1 ]; then\n    step "dry run: nothing was removed"' in un   # no "units removed" in a dry run


def test_the_installer_never_touches_the_files_in_the_feed_as_root_and_refuses_a_link():
    """Release check of 2ad5fa9: make_feed_dir ran chgrp/chmod as root over ${FEED}/*.json, files
    in a directory quantt owns, and both follow a planted link ([ -f ] is true for one): root
    writing through a quantt-owned path, which this release's installer fix forbids."""
    from pathlib import Path
    body = (Path(__file__).resolve().parents[1] / "deploy" / "install_c4_shadow_feed_vm.sh").read_text()
    fn = body[body.index("make_feed_dir() {"):]
    fn = fn[:fn.index("\n}\n")]
    assert '"${FEED}"/' not in fn and "chgrp" not in fn and "for f in" not in fn
    assert '[ -L "${d}" ]' in fn and 'for d in "${FEED_ROOT}" "${FEED}"' in fn


def test_the_feed_unit_hides_every_runtime_folder_an_installer_can_make():
    """2026-11-29: the exporter refused (correctly) on the VM because the twin's /run/quantt-ibgw and
    /run/quantt-twin were reachable from its unit: KEY_DIRS predated the twin. The Gateway's
    /run/quantt-ibgw-ibc holds its rendered config with the paper login, 0700 to quantt, the user the
    feed runs as. Every /run/quantt* folder an installer names must be in KEY_DIRS."""
    import re as _re
    from pathlib import Path
    repo = Path(__file__).resolve().parents[3]
    body = (repo / "scripts/ops/deploy/install_c4_shadow_feed_vm.sh").read_text()
    key_dirs = set(_re.search(r'^KEY_DIRS="([^"]+)"', body, _re.M).group(1).split())
    named = set()
    for f in [*repo.glob("quantt/**/*.sh"), *repo.glob("quantt/**/*.py"), *repo.glob("scripts/ops/deploy/*.sh"),
              *repo.glob("shadow/deploy/*.sh"), *repo.glob("dashboard/deploy/*.sh"), *repo.glob("ops/*.py")]:
        if "/tests/" in str(f):
            continue
        t = f.read_text(errors="replace")
        named |= set(_re.findall(r"/run/(quantt(?:-[a-z0-9]+)*)\b(?![-{$])", t))
        named |= set(_re.findall(r"^RuntimeDirectory=(quantt(?:-[a-z0-9]+)*)\s*$", t, _re.M))
    missing = sorted(f"/run/{n}" for n in named if f"/run/{n}" not in key_dirs)
    assert not missing, missing
    assert {"/run/quantt-ibgw", "/run/quantt-ibgw-ibc", "/run/quantt-twin"} <= key_dirs


def test_the_always_on_gateway_is_not_a_running_job_but_every_other_service_is():
    """2026-11-29: the feed installer refused at the release because quantt-ibgw.service, the IBKR
    Gateway, runs all the time by design. It is skipped by its exact name, and nothing else is."""
    from pathlib import Path
    body = (Path(__file__).resolve().parents[1] / "deploy" / "install_c4_shadow_feed_vm.sh").read_text()
    line = next(ln for ln in body.splitlines() if ln.lstrip().startswith('active="$(printf'))
    assert "'NF && $1 != \"quantt-ibgw.service\" {print $1}'" in line
