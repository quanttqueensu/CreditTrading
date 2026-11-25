"""With `execution.bp_shortfall` absent the events runner is b4d4954's, byte for byte: pinned on that code.

THE KEY (team lead, 2026-11-25, "1.8x + send scales to buying power"): `"scale"` fits the
day's opening orders to the buying power read at SEND (quantt/sleeves/fit.py); ABSENT is the
send as it was, a set short of buying power refused whole. CLAUDE.md: a new key defaults to
current behaviour, and the no-op is proved by diffing the output with the key absent.

WHAT IS PROVED HERE. In test_run's fixture world, with the key absent, every output of four
scenarios is byte-identical to b4d4954's (the branch's HEAD before the fit): each exit code,
what reached the fake broker, every file the runner wrote under its state directory
(plan.json, send.json, STARTED, orders.jsonl, verify.json, ledger.json, sleeve_scores.csv,
the run records) and everything it printed:
  * FULL: an armed session with ample buying power (sent, verified, booked), then a rotation
    session whose openings need more buying power than the account has: refused whole, and
    VERIFY reads the day as MISSED;
  * TIGHT: buying power short already at PLAN (would_refuse_at_send shows it) and at SEND;
  * PREVIEW: `send --preview` on the short set;
  * NAN: a NaN buying_power at SEND. b4d4954's gate compares `need > nan`, which is False, and
    SENDS; with the key absent that is still so (the fit, with the key set, refuses it:
    test_bp_scale_at_send.py). It is pinned so the no-op claim covers it, not because it is right.
The released book file sets the key; this proof is about the code with it absent. The same
claim on a RECORDED events plan (the VM's 2026-11-24 plan.json, 205 orders, with buying power
ample and short) was checked on both trees by a scratch run on 2026-11-25 (docs/RUNNER.md
"As built (2026-11-24)", item 5); that plan is live state and is not in the repository.

HOW THE PINS WERE MADE. `git archive b4d4954` into a scratch directory, this file copied into
that tree, and `print_pins()` run there in a fresh process, unseeded and under
PYTHONHASHSEED 1 (identical); then on this tree (identical again). The tmp path is replaced by
`<WORK>` and STARTED's process id by 0 before hashing. To re-derive, do exactly that again;
never edit a hash by hand. This file uses only names that exist at b4d4954.

Synthetic data and fixtures test the code, never a claim about the market. Hermetic: the fake
client, fixed clocks, netguard on.
"""
import hashlib
import io
import json
import math
import re
import tempfile
from pathlib import Path

from quantt.sleeves import run as sr
from quantt.sleeves.tests import test_run as tr

PINS = {
    "full": "6f68f144b33274cd73dd55bd5f6fc6d1dd21b56569ebb7e759082c41ed5a42a2",
    "tight": "df9127b7b09cf3e0b520db555f48d43a9e2dd1a4673ad9c71fc448022eed7893",
    "preview": "441cc7910f3c90e5e63470f2314d41c56239a984907019c191091bec17ab22ba",
    "nan": "b17666260cd3e36c3c48fe051a8e62c7285b22d835c6bd215f8127314c9bc522",
}


def world(tmp: Path):
    """test_run's `w` fixture, built without pytest so print_pins can run it anywhere."""
    tmp.mkdir(parents=True, exist_ok=True)
    state, ddir = tmp / "events", tmp / "shadow_state"
    state.mkdir()
    ddir.mkdir()
    book = tmp / "events_sleeves.json"
    book.write_text(json.dumps(tr.BOOK))
    c = tr.FakeClient()
    out = io.StringIO()
    deps = sr.Deps(client=c, env={"DRY_RUN": "0", "QUANTT_SLEEVES_DECISIONS_DIR": str(ddir)}, state=state,
                   utcnow=lambda: c.now, out=out, book_path=book, sleep=lambda s: None, halts=lambda b: [])
    tr.decision(ddir, "a", {"AAA": 0.1, "IWM": -0.1})
    tr.decision(ddir, "b", {"BBB": 0.1, "IWM": -0.1})
    from types import SimpleNamespace
    return SimpleNamespace(c=c, deps=deps, state=state, ddir=ddir, book=book, out=out, day=state / str(tr.F))


def run_scenario(name: str, tmp: Path) -> list:
    w = world(tmp)
    codes = []
    tr.arm(w)
    if name == "full":
        codes += [tr.do_plan(w), tr.do_send(w), tr.do_verify(w)]
        tr.decide_next(w, a={"IWM": -0.1}, b={"BBB": 0.2, "IWM": -0.2})
        codes.append(tr.do_plan(w, tr.NXT))
        w.c.acct["buying_power"] = 1015.0
        codes += [tr.do_send(w, tr.NXT), tr.do_verify(w, tr.NXT)]
    elif name == "tight":
        w.c.acct["buying_power"] = 2030.0
        codes += [tr.do_plan(w), tr.do_send(w), tr.do_verify(w)]
    elif name == "preview":
        codes.append(tr.do_plan(w))
        w.c.acct["buying_power"] = 2030.0
        w.c.now, w.c.is_open = tr.at(tr.F, 15, 53), True
        codes.append(sr.send(w.deps, preview=True))
    elif name == "nan":
        codes.append(tr.do_plan(w))
        w.c.acct["buying_power"] = math.nan
        codes += [tr.do_send(w), tr.do_verify(w)]
    else:
        raise ValueError(name)
    work = str(tmp)

    def norm(text: str) -> str:
        return re.sub(r'"pid": \d+', '"pid": 0', text.replace(work, "<WORK>"))
    files = {str(p.relative_to(tmp)): hashlib.sha256(norm(p.read_text()).encode()).hexdigest()
             for p in sorted(tmp.rglob("*")) if p.is_file()}
    return [codes, w.c.submitted, files, norm(w.out.getvalue())]


def fingerprint(name: str) -> str:
    with tempfile.TemporaryDirectory() as d:
        got = run_scenario(name, Path(d))
    return hashlib.sha256(json.dumps(got, sort_keys=True, default=str).encode()).hexdigest()


def print_pins():
    for name in PINS:
        print(f'    "{name}": "{fingerprint(name)}",')


def test_the_runner_with_the_key_absent_is_b4d4954s():
    got = {name: fingerprint(name) for name in PINS}
    assert got == PINS


def test_the_scenarios_do_what_their_names_say(tmp_path):
    """So a pin cannot quietly cover a scenario that stopped exercising its case."""
    full = run_scenario("full", tmp_path / "f")
    assert full[0] == [6, 0, 0, 6, 11, 1]          # PLANNED SENT PASS, PLANNED REFUSED FAIL
    tight = run_scenario("tight", tmp_path / "t")
    assert tight[0] == [6, 11, 1] and "buying power" in tight[3]
    nan = run_scenario("nan", tmp_path / "n")
    assert nan[0][1] == 0 and len(nan[1]) == 3     # the gap pinned as it is: NaN sends with the key absent


def test_the_pins_are_of_the_key_absent_and_move_when_it_is_set(monkeypatch):
    """The fixture BOOK has no `bp_shortfall`, so the pins above are of the key ABSENT; and a
    pin that did not move with the key set would prove nothing."""
    assert "bp_shortfall" not in tr.BOOK["execution"]
    monkeypatch.setitem(tr.BOOK, "execution", {**tr.BOOK["execution"], "bp_shortfall": "scale",
                                                "bp_fit_fraction": 0.97})
    assert all(fingerprint(name) != pin for name, pin in PINS.items())


def test_an_explicit_refuse_is_the_key_absent(monkeypatch, tmp_path):
    """Everything but the book file's own bytes is the same with `"refuse"` written out."""
    def run(name, sub):
        got = run_scenario(name, tmp_path / sub)
        got[2] = {k.replace(sub, "X"): v for k, v in got[2].items() if not k.endswith("events_sleeves.json")}
        return got
    absent = {name: run(name, f"a_{name}") for name in PINS}
    monkeypatch.setitem(tr.BOOK, "execution", {**tr.BOOK["execution"], "bp_shortfall": "refuse"})
    for name in PINS:
        assert run(name, f"r_{name}") == absent[name], name
