"""Root never follows a link into a path quantt owns (team lead 2026-11-26, "Yes, in Sunday's release").

The installer runs as root. The state folders, the data folders and seed.log sit inside directories
quantt can write, so a symlink planted at any component of such a path would have root re-own, re-mode
or write wherever it points. These tests plant the link and check that nothing is made, owned or
written through it; on the code before this fix `_mkdir_owned` followed the link. They run as the test
user, so the owner set is the test user's own uid and gid.
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from quantt.deploy import install_vm as iv

UID, GID = os.getuid(), os.getgid()


def _tree(tmp_path):
    root = Path(os.path.realpath(tmp_path))
    victim = root / "victim"
    victim.mkdir(mode=0o755)
    return root, victim


def test_a_symlinked_state_folder_is_refused_and_its_target_never_re_moded(tmp_path):
    root, victim = _tree(tmp_path)
    (root / "quantt_state").mkdir()
    os.symlink(victim, root / "quantt_state" / "cef")
    with pytest.raises(iv.InstallRefused, match="symlink in its place is refused"):
        iv._mkdir_owned(root / "quantt_state" / "cef", UID, GID)
    assert oct(victim.stat().st_mode & 0o777) == oct(0o755)          # not re-moded to 0700


def test_a_symlinked_parent_is_refused_and_nothing_is_made_through_it(tmp_path):
    root, victim = _tree(tmp_path)
    os.symlink(victim, root / "quantt_state")                         # the parent itself is the link
    with pytest.raises(iv.InstallRefused, match="never followed"):
        iv._mkdir_owned(root / "quantt_state" / "cef", UID, GID)
    assert not (victim / "cef").exists()


def test_a_real_folder_is_made_owned_and_moded(tmp_path):
    root, _ = _tree(tmp_path)
    iv._mkdir_owned(root / "s", UID, GID)
    assert (root / "s").is_dir() and oct((root / "s").stat().st_mode & 0o777) == oct(0o700)


def test_only_if_absent_leaves_an_existing_folder_exactly_as_it_is(tmp_path):
    root, _ = _tree(tmp_path)
    (root / "data").mkdir(mode=0o755)
    iv._mkdir_owned(root / "data", UID, GID, mode=None, only_if_absent=True)
    assert oct((root / "data").stat().st_mode & 0o777) == oct(0o755)


def test_seed_log_through_a_planted_link_is_refused_and_the_target_untouched(tmp_path):
    root, victim = _tree(tmp_path)
    target = victim / "shadow"
    target.write_text("root:x:0:0\n")
    (root / "state").mkdir()
    os.symlink(target, root / "state" / "seed.log")
    with pytest.raises(iv.InstallRefused, match="never followed"):
        iv._append_owned(root / "state" / "seed.log", "seeded x\n", UID, GID)
    assert target.read_text() == "root:x:0:0\n"


def test_a_seed_copy_never_writes_through_a_planted_temp_name(tmp_path):
    root, victim = _tree(tmp_path)
    src = root / "src.parquet"
    src.write_bytes(b"panel bytes")
    import hashlib
    digest = hashlib.sha256(b"panel bytes").hexdigest()
    (root / "data").mkdir()
    target = victim / "passwd"
    target.write_text("keep\n")
    os.symlink(target, root / "data" / "p.parquet.installing")
    with pytest.raises(iv.InstallRefused, match="never written through"):
        iv._seed_copy_owned(src, root / "data" / "p.parquet", digest, UID, GID)
    assert target.read_text() == "keep\n"


def test_a_seed_copy_lands_whole_and_refuses_an_existing_destination(tmp_path):
    root, _ = _tree(tmp_path)
    src = root / "src.parquet"
    src.write_bytes(b"panel bytes")
    import hashlib
    digest = hashlib.sha256(b"panel bytes").hexdigest()
    (root / "data").mkdir()
    assert iv._seed_copy_owned(src, root / "data" / "p.parquet", digest, UID, GID) is True
    assert (root / "data" / "p.parquet").read_bytes() == b"panel bytes"
    assert iv._seed_copy_owned(src, root / "data" / "p.parquet", digest, UID, GID) is False
    with pytest.raises(iv.InstallRefused, match="has sha256"):
        iv._seed_copy_owned(src, root / "data" / "q.parquet", "0" * 64, UID, GID)
    assert not (root / "data" / "q.parquet").exists() and not (root / "data" / "q.parquet.installing").exists()
