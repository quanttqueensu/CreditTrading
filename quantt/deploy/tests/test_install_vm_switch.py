"""The VM installer and the switch to IBKR (contract B9; install_vm.py, THE SWITCH TO IBKR).

WHAT THESE PIN
  * With no `broker` key in the book json at the tag, the dry run's whole printed output and every
    unit file written are 727b5c7's installer's, byte for byte (read from git,
    scripts/cef/tests/noop_base.py), for the core and for C4, on test_install_vm's stub release and
    on a release carrying the real book json (which parses and has no key); but for the log lines
    and the directory step that THE LOGS ARE ROOT'S moved (install_vm, 2026-11-26;
    test_install_vm `moved_logs`).
  * With the key, the book's session, verify and collect services carry exactly one more line,
    `Environment=QUANTT_TWIN_STATE_DIR=<state root>/twin`, after their last Environment= line;
    their timers and key service do not, and another book installed beside it never does.
  * A `from` that is not an NYSE trading session, a block that is not the ibkr one, or a missing
    twin state directory refuses before anything is written. Drop-ins are refused as before.
Each switched test fails on 727b5c7, whose installer never writes the line.
Hermetic: test_install_vm's fake VM (local git, tmp dirs, a recording systemd).
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from quantt.deploy import install_vm as iv
from quantt.deploy.tests.test_install_vm import CLOCK, NOW, REAL_REPO, assert_only_logs_moved, moved_logs, values
from quantt.deploy.tests.test_install_vm import world  # noqa: F401  (the fixture)
from quantt.deploy.tests.test_install_vm_books import C4World, _unit_bytes, own_layout

BASE = "727b5c7"
FROM = "2026-11-30"                                     # a Monday


def _base(tmp_path, monkeypatch):
    from scripts.cef.tests.noop_base import load_at_base
    return load_at_base("quantt/deploy/install_vm.py", f"install_vm_{BASE}", tmp_path, monkeypatch, base=BASE)


def _run(mod, w, argv, capsys):
    rc = mod.main(argv, layout=own_layout(mod, w.layout), origin_url=str(w.origin), localtime=w.localtime,
                  run_cmd=w.cmds, as_user=[], euid=0, dont_write_bytecode=True,
                  user_ids=lambda u: (os.getuid(), os.getgid()), now_utc=NOW,
                  read_environ=w.cmds.read_environ, clock=lambda: CLOCK)
    return rc, capsys.readouterr().out


def _book_json(rel: str, broker=None):
    doc = json.loads((REAL_REPO / rel).read_text())
    doc.pop("broker", None)            # the released file less the team lead's switch of 2026-11-30
    if broker is not None:
        doc["broker"] = broker
    return lambda d: (d / rel).write_text(json.dumps(doc, indent=1))


def _core(w, tag, *extra):
    return ["--tag", tag, "--vault", "example-vault-x1", "--seed-from", str(w.seed), *extra]


def _c4(w, tag, *extra):
    return ["--tag", tag, "--vault", "example-vault-x1", "--book", "c4", "--eod-from", "2026-09-29",
            "--seed-from", str(w.c4_seed), *extra]


@pytest.fixture
def c4world(tmp_path):
    return C4World(tmp_path)


def test_the_constants_are_the_runners():
    from quantt.session import run as rn
    from quantt.session import switch as sw
    assert (iv.TWIN_STATE_ENV, iv.TWIN_STATE_DIR_NAME, iv.BROKER_KEY, iv.BROKER_NAMES) == \
        (sw.TWIN_STATE_ENV, sw.TWIN_STATE_DIR_NAME, sw.KEY, sw.NAMES)
    assert iv.AT_IBKR_EXIT == rn.EXIT_AT_IBKR and rn.EXIT_NAMES[rn.EXIT_AT_IBKR] == "AT_IBKR"
    assert iv.AT_IBKR_EXIT not in iv.SESSION_SUCCESS_EXIT             # a dormant unit never lists it
    assert {b: REAL_REPO / p for b, p in iv.BOOK_JSON.items()} == \
        {b: rn.BOOKS[b].book_path for b in iv.BOOK_JSON}


# ------------------------------------------------------------------ the key absent: 727b5c7's bytes

@pytest.mark.parametrize("real_json", [False, True])
def test_without_the_key_the_cores_install_is_727b5c7s(world, capsys, tmp_path, monkeypatch, real_json):
    tag = "v1"
    if real_json:
        world.commit_and_tag("v2", _book_json("ops/books/cef_discount_book.json"))
        tag = "v2"
    base = _base(tmp_path / "base", monkeypatch)
    rc_b, out_b = _run(base, world, _core(world, tag), capsys)
    rc_n, out_n = _run(iv, world, _core(world, tag), capsys)
    assert rc_b == rc_n == 0
    assert_only_logs_moved(out_b, out_n, world.layout)          # install_vm THE LOGS ARE ROOT'S
    assert _run(base, world, _core(world, tag, "--apply"), capsys)[0] == 0
    written = _unit_bytes(world, iv.ALL_UNIT_FILES)
    assert _run(iv, world, _core(world, tag, "--apply"), capsys)[0] == 0
    assert _unit_bytes(world, iv.ALL_UNIT_FILES) == {n: moved_logs(b.decode(), world.layout).encode()
                                                     for n, b in written.items()}
    assert not any(iv.TWIN_STATE_ENV.encode() in b for b in written.values())


def test_without_the_key_c4s_install_is_727b5c7s(c4world, capsys, tmp_path, monkeypatch):
    w = c4world
    assert w.run("--apply", capsys=capsys)[0] == 0
    base = _base(tmp_path / "base", monkeypatch)
    rc_b, out_b = _run(base, w, _c4(w, "v1"), capsys)
    rc_n, out_n = _run(iv, w, _c4(w, "v1"), capsys)
    assert rc_b == rc_n == 0
    assert_only_logs_moved(out_b, out_n, w.layout)
    assert _run(base, w, _c4(w, "v1", "--apply"), capsys)[0] == 0
    written = _unit_bytes(w, iv.C4_VM.unit_files)
    assert _run(iv, w, _c4(w, "v1", "--apply"), capsys)[0] == 0
    assert _unit_bytes(w, iv.C4_VM.unit_files) == {n: moved_logs(b.decode(), w.layout).encode()
                                                   for n, b in written.items()}


# ------------------------------------------------------------------ the key set

def _switch_core(w, *, frm=FROM, twin=True, broker=None):
    w.commit_and_tag("v2", _book_json("ops/books/cef_discount_book.json",
                                      broker or {"name": "ibkr", "from": frm, "_note": "fixture"}))
    if twin:
        (w.layout.state_root / "twin").mkdir(parents=True, exist_ok=True)


def test_a_switched_books_job_units_carry_the_twin_dir_and_nothing_else_changes(world, capsys):
    assert world.run("--apply", capsys=capsys)[0] == 0                  # v1: no key
    before = _unit_bytes(world, iv.ALL_UNIT_FILES)
    _switch_core(world)
    rc, out = world.run("--apply", tag="v2", capsys=capsys)
    assert rc == 0, out
    assert f"cef trades at IBKR from {FROM}" in out
    twin = world.layout.state_root / "twin"
    line = f"Environment={iv.TWIN_STATE_ENV}={twin}"
    after = _unit_bytes(world, iv.ALL_UNIT_FILES)
    for vj in iv.VM_JOBS:
        env = values(world.unit(vj.service), "Service", "Environment")
        assert env[-1] == f"{iv.TWIN_STATE_ENV}={twin}" and env.count(f"{iv.TWIN_STATE_ENV}={twin}") == 1
        # the same unit with exactly that one line added (the release tag in its text aside), and
        # the session unit's SuccessExitStatus also listing 7, AT_IBKR (its Alpaca send stands down)
        old = before[vj.service].decode().replace("v1", "v2")
        if vj.job.log_stem == "session":
            assert values(world.unit(vj.service), "Service", "SuccessExitStatus") == ["3 4 5 6 10 7"]
            old = old.replace("SuccessExitStatus=3 4 5 6 10", "SuccessExitStatus=3 4 5 6 10 7")
        else:
            assert "7" not in " ".join(values(world.unit(vj.service), "Service", "SuccessExitStatus"))
        new = after[vj.service].decode()
        assert [ln for ln in new.splitlines() if ln != line] == old.splitlines()
    for name in (iv.SECRET_UNIT, *(vj.timer for vj in iv.VM_JOBS)):
        assert iv.TWIN_STATE_ENV.encode() not in after[name], name


def test_another_book_installed_beside_a_switched_one_never_gets_the_line(c4world, capsys):
    w = c4world
    _switch_core(w)
    assert w.run("--apply", tag="v2", capsys=capsys)[0] == 0
    rc, out = _run(iv, w, _c4(w, "v2", "--apply"), capsys)
    assert rc == 0, out
    assert not any(iv.TWIN_STATE_ENV.encode() in b for b in _unit_bytes(w, iv.C4_VM.unit_files).values())
    assert values(w.unit("quantt-c4-session.service"), "Service", "SuccessExitStatus") == ["3 4 5 6 10"]
    assert all(iv.TWIN_STATE_ENV in values(w.unit(vj.service), "Service", "Environment")[-1]
               for vj in iv.VM_JOBS)


def test_a_switched_c4_carries_the_line_after_its_eod_from(c4world, capsys):
    w = c4world
    w.commit_and_tag("v2", _book_json("ops/books/c4_families_book.json",
                                      {"name": "ibkr", "from": FROM}))
    (w.layout.state_root / "twin").mkdir(parents=True)
    assert w.run("--apply", tag="v2", capsys=capsys)[0] == 0
    rc, out = _run(iv, w, _c4(w, "v2", "--apply"), capsys)
    assert rc == 0, out
    env = values(w.unit("quantt-c4-collect.service"), "Service", "Environment")
    assert env[-2:] == ["QUANTT_EOD_FROM=2026-09-29", f"{iv.TWIN_STATE_ENV}={w.layout.state_root / 'twin'}"]
    assert not any(iv.TWIN_STATE_ENV.encode() in b for b in _unit_bytes(w, iv.ALL_UNIT_FILES).values())


@pytest.mark.parametrize("frm,why", [("2026-11-28", "not an NYSE trading session"),      # Saturday
                                     ("2026-11-26", "not an NYSE trading session"),      # Thanksgiving
                                     ("30/11/2026", "not an ISO date")])
def test_a_from_that_is_not_a_session_is_refused_before_anything_is_written(world, capsys, frm, why):
    _switch_core(world, frm=frm)
    rc, out = world.run("--apply", tag="v2", capsys=capsys)
    assert rc == 2 and why in out, out
    assert not world.layout.units_dir.exists() or not list(world.layout.units_dir.iterdir())
    assert world.cmds.mutating() == []


def test_a_block_that_is_not_ibkrs_or_no_twin_dir_is_refused(world, capsys, tmp_path):
    _switch_core(world, broker={"name": "alpaca", "from": FROM})
    rc, out = world.run("--apply", tag="v2", capsys=capsys)
    assert rc == 2 and "absent = Alpaca" in out
    w2 = type(world)(tmp_path / "w2")
    _switch_core(w2, twin=False)
    rc, out = w2.run("--apply", tag="v2", capsys=capsys)
    assert rc == 2 and "install the twin first" in out
    assert w2.cmds.mutating() == []


def test_drop_ins_are_still_refused_for_a_switched_book(world, capsys):
    _switch_core(world)
    world.cmds.drop_ins["quantt-cef-session.service"] = [
        "/etc/systemd/system/quantt-cef-session.service.d/override.conf"]
    rc, out = world.run("--apply", tag="v2", capsys=capsys)
    assert rc == 2 and "drop-in" in out and world.cmds.mutating() == []


def test_the_runner_and_the_installer_agree_on_the_from_rule():
    from quantt.session import switch as sw
    for frm in ("2026-11-30", "2026-11-27", "2026-11-28", "2026-11-26", "2026-12-25"):
        doc = {"broker": {"name": "ibkr", "from": frm}}
        try:
            sw.parse(doc, book="cef", where="x")
            runner = True
        except sw.SwitchError:
            runner = False
        try:
            iv.broker_from_at_tag(json.dumps(doc), "x")
            installer = True
        except iv.InstallRefused:
            installer = False
        assert runner == installer, frm
    assert iv.broker_from_at_tag("# stub ops/books/cef_discount_book.json\n", "x") is None
    import datetime as _dt                # the team lead's switch of 2026-11-30, "Tue 1 Dec"
    assert iv.broker_from_at_tag(Path(REAL_REPO / "ops/books/cef_discount_book.json").read_text(), "x") \
        == _dt.date(2026, 12, 2)
