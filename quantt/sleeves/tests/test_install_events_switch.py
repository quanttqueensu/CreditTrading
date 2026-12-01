"""The events installer and the switch to IBKR (install_events_vm.sh `check_broker`; contract B9).

As test_install_events_collect.py does, the script's own functions and settings are cut out of the
file and run under `sh` with the unit directory in tmp_path; nothing reaches systemd, root or the
network. WHAT THESE PIN
  * With the key absent (TWIN_LINE empty), the plan, send, verify and collect services are the
    bytes 727b5c7's script writes (its functions read from git and run beside these).
  * With the key, the plan, verify and collect services carry exactly one more line,
    `Environment=QUANTT_TWIN_STATE_DIR=<state root>/twin`, after PYTHONUNBUFFERED; the send does
    not.
  * `check_broker` reads the key with the runner's own parser at the clone: absent -> nothing,
    set -> the line; a `from` that is not an NYSE trading session, or no twin directory, refuses.
    main() runs it after the book file is read and before any unit is written.
Each switched test fails on 727b5c7's script, which has no `check_broker` and writes no such line.
"""
import json
import subprocess
from pathlib import Path

import pytest

from quantt.sleeves.tests.test_install_events_collect import TEXT, assignments, function, sh

REPO = Path(__file__).resolve().parents[3]
REL = "quantt/sleeves/deploy/install_events_vm.sh"


def _old_text() -> str:
    p = subprocess.run(["git", "-C", str(REPO), "show", f"727b5c7:{REL}"], capture_output=True, text=True)
    assert p.returncode == 0, p.stderr
    return p.stdout


def _fn(text: str, name: str) -> str:
    import re
    m = re.search(rf"^{name}\(\) \{{\n.*?^\}}\n", text, flags=re.M | re.S) or \
        re.search(rf"^{name}\(\) \{{ .*\}}$", text, flags=re.M)
    assert m, name
    return m.group(0) + "\n"


def _render(tmp_path: Path, text: str, twin_line: str | None) -> dict:
    units = tmp_path / "units"
    units.mkdir(parents=True)
    body = [assignments(), f'UNIT_DIR="{units}"', 'TAG="release-test-1"', 'EOD_FROM="2026-11-19"']
    if twin_line is not None:
        body.append(f'TWIN_LINE="{twin_line}"')
    body += [_fn(text, "die"), _fn(text, "unit_file"), _fn(text, "job_service"), _fn(text, "collect_units"),
             'job_service plan "SuccessExitStatus=5 6"', 'job_service send "SuccessExitStatus=3 5 10"',
             'job_service verify "# verify exits 0 PASS or 1 FAIL"', "collect_units"]
    r = sh("\n".join(body), tmp_path)
    assert r.returncode == 0, r.stderr
    return {p.name: p.read_bytes() for p in sorted(units.iterdir())}


SERVICES = ("quantt-events-plan.service", "quantt-events-send.service", "quantt-events-verify.service",
            "quantt-events-collect.service")


def _write_units(tmp_path: Path, text: str, sets: str) -> dict:
    """write_units() itself, every unit the script writes, with the settings `sets`."""
    units = tmp_path / "units"
    units.mkdir(parents=True)
    body = [assignments(), f'UNIT_DIR="{units}"', 'TAG="release-test-1"', 'EOD_FROM="2026-11-19"',
            'VAULT="example-vault-x1"', sets, _fn(text, "die"), _fn(text, "step"), _fn(text, "unit_file"),
            _fn(text, "job_service"), _fn(text, "collect_units"), _fn(text, "write_units"), "write_units"]
    r = sh("\n".join(body), tmp_path)
    assert r.returncode == 0, r.stderr
    return {p.name: p.read_bytes() for p in sorted(units.iterdir())}


def test_with_the_key_absent_write_units_writes_727b5c7s_bytes_and_switched_adds_two_things(tmp_path):
    old = _write_units(tmp_path / "old", _old_text(), "")
    assert _write_units(tmp_path / "new", TEXT, "") == old
    assert len(old) >= 9 and not any(b"QUANTT_TWIN_STATE_DIR" in b or b"3 5 10 7" in b for b in old.values())
    line = "Environment=QUANTT_TWIN_STATE_DIR=/home/quantt/quantt_state/twin"
    new = _write_units(tmp_path / "sw", TEXT, f'TWIN_LINE="\n{line}"\nAT_IBKR_EXIT=" 7"')
    assert set(new) == set(old)
    for name in old:
        n, o = new[name].decode().splitlines(), old[name].decode().splitlines()
        if name in ("quantt-events-plan.service", "quantt-events-verify.service", "quantt-events-collect.service"):
            assert [ln for ln in n if ln != line] == o and n.count(line) == 1, name
        elif name == "quantt-events-send.service":
            assert "SuccessExitStatus=3 5 10 7" in n and line not in n
            assert [ln.replace("3 5 10 7", "3 5 10") for ln in n] == o
        else:
            assert n == o, name


def test_with_the_key_absent_every_unit_is_727b5c7s(tmp_path):
    old = _render(tmp_path / "old", _old_text(), None)
    assert _render(tmp_path / "new", TEXT, None) == old            # the script's own TWIN_LINE=""
    assert _render(tmp_path / "new2", TEXT, "") == old
    assert set(SERVICES) <= set(old) and not any(b"QUANTT_TWIN_STATE_DIR" in b for b in old.values())


def test_a_switched_books_plan_verify_and_collect_carry_the_line_and_its_send_does_not(tmp_path):
    old = _render(tmp_path / "old", TEXT, "")
    line = "Environment=QUANTT_TWIN_STATE_DIR=/home/quantt/quantt_state/twin"
    new = _render(tmp_path / "new", TEXT, "\n" + line)
    for name in SERVICES:
        lines = new[name].decode().splitlines()
        if name == "quantt-events-send.service":
            assert new[name] == old[name]
            continue
        assert lines.count(line) == 1
        assert lines[lines.index(line) - 1] == "Environment=PYTHONUNBUFFERED=1"
        assert [ln for ln in lines if ln != line] == old[name].decode().splitlines()
    assert {n: b for n, b in new.items() if n not in SERVICES} == {n: b for n, b in old.items() if n not in SERVICES}


def _check_broker(tmp_path: Path, broker, *, twin=True) -> subprocess.CompletedProcess:
    tmp_path.mkdir(parents=True, exist_ok=True)
    book = tmp_path / "events_sleeves.json"
    doc = json.loads((REPO / "ops/sleeves/events_sleeves.json").read_text())
    doc.pop("broker", None)            # the released file less the team lead's switch of 2026-11-30
    if broker is not None:
        doc["broker"] = broker
    book.write_text(json.dumps(doc))
    root = tmp_path / "state_root"
    root.mkdir()
    if twin:
        (root / "twin").mkdir()
    body = [assignments(), f'STATE_ROOT="{root}"', f'TWIN_STATE="{root}/twin"', f'PROD="{REPO}"',
            'PY="python3"', f'BOOK_FILE="{book}"', 'TAG="release-test-1"', 'TWIN_LINE=""', 'AT_IBKR_EXIT=""',
            'as_quantt() { "$@"; }', function("die"), function("step"), function("check_broker"),
            "check_broker", 'printf "TWIN_LINE=[%s]\\n" "${TWIN_LINE}"',
            'printf "AT_IBKR_EXIT=[%s]\\n" "${AT_IBKR_EXIT}"']
    return sh("\n".join(body), tmp_path)


def test_check_broker_reads_the_key_with_the_runners_parser(tmp_path):
    r = _check_broker(tmp_path / "a", None)
    assert r.returncode == 0 and "TWIN_LINE=[]" in r.stdout and "AT_IBKR_EXIT=[]" in r.stdout, r.stderr
    r = _check_broker(tmp_path / "b", {"name": "ibkr", "from": "2026-11-30", "capital_usd": 100000})
    assert r.returncode == 0, r.stderr
    assert "takes exit 7 AT_IBKR as normal" in r.stdout
    assert "AT_IBKR_EXIT=[ 7]" in r.stdout          # the variable write_units appends, not only the text
    assert f"Environment=QUANTT_TWIN_STATE_DIR={tmp_path / 'b' / 'state_root' / 'twin'}]" in r.stdout


@pytest.mark.parametrize("broker,twin,why", [
    ({"name": "ibkr", "from": "2026-11-28", "capital_usd": 100000}, True, "not an NYSE trading session"),
    ({"name": "ibkr", "from": "2026-11-30"}, True, "capital_usd is missing"),
    ({"name": "ibkr", "from": "2026-11-30", "capital_usd": 100000}, False, "install the twin first")])
def test_check_broker_refuses_a_bad_block_or_a_missing_twin_dir(tmp_path, broker, twin, why):
    r = _check_broker(tmp_path, broker, twin=twin)
    assert r.returncode == 2 and why in r.stderr and "REFUSED" in r.stderr, (r.stdout, r.stderr)
    assert "TWIN_LINE=" not in r.stdout                  # stopped: nothing after it ran


def test_main_checks_the_broker_after_the_book_file_and_before_any_unit():
    main = function("main")
    order = [ln.strip() for ln in main.splitlines()]
    assert order.index("read_slugs") < order.index("check_broker") < order.index("write_units")
