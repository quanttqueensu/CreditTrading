"""The events installer never follows a link as root (team lead 2026-11-26, "Yes, in Sunday's release").

It runs as root. Its state folder sits in a directory quantt owns, and the decisions directories it
sets ACLs on belong to the shadow user, so a symlink planted in place of either would have root re-own,
re-mode or set an ACL on whatever it points to. The state folder now goes through
quantt/deploy/vm/own_dir.py (a descriptor walk that refuses a link at any component), and every setfacl
call is guarded by `no_link` and runs with -P. These tests fail on e3aa8ee's script.
"""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

from quantt.sleeves.tests.test_install_events_collect import TEXT, function, sh

REPO = Path(__file__).resolve().parents[3]


def test_make_state_never_uses_install_d_and_goes_through_own_dir():
    code = [ln for ln in function("make_state").splitlines() if not ln.strip().startswith("#")]
    assert not any("install -d" in ln for ln in code) and any("own_dir.py" in ln for ln in code)


def test_every_setfacl_call_is_physical_and_follows_a_no_link_check():
    calls = [ln.strip() for ln in TEXT.splitlines()
             if re.search(r"\bsetfacl\b", ln) and not ln.strip().startswith("#") and "command -v" not in ln
             and not re.search(r"\becho\b", ln)]
    assert calls, "no setfacl call found"
    assert all("setfacl -P " in c for c in calls), [c for c in calls if "setfacl -P " not in c]
    assert "no_link" in function("grant_acl")


def test_no_link_refuses_a_symlink_and_passes_a_real_directory(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    os.symlink(real, tmp_path / "link")
    body = [function("die"), function("no_link")]
    ok = sh("\n".join(body + [f'no_link "{real}"']), tmp_path)
    assert ok.returncode == 0, ok.stderr
    bad = sh("\n".join(body + [f'no_link "{real}" "{tmp_path / "link"}"']), tmp_path)
    assert bad.returncode != 0 and "is a symlink" in (bad.stdout + bad.stderr)


def test_own_dir_refuses_a_link_at_the_folder_and_at_its_parent(tmp_path):
    own = REPO / "quantt" / "deploy" / "vm" / "own_dir.py"
    root = Path(os.path.realpath(tmp_path))
    victim = root / "victim"
    victim.mkdir(mode=0o755)
    os.symlink(victim, root / "events")
    os.symlink(victim, root / "parent")
    me, grp_ = os.getuid(), os.getgid()
    import grp, pwd
    user, group = pwd.getpwuid(me).pw_name, grp.getgrgid(grp_).gr_name
    for target in (root / "events", root / "parent" / "events"):
        r = subprocess.run(["python3", "-I", "-B", str(own), str(target), user, group, "700"],
                           capture_output=True, text=True)
        assert r.returncode == 1 and "REFUSED" in r.stderr, (target, r.stdout, r.stderr)
    assert oct(victim.stat().st_mode & 0o777) == oct(0o755) and not (victim / "events").exists()
