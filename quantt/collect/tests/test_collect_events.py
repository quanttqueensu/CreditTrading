"""The events account's P&L of record through the collector (docs/ROADMAP.md 7.3; team lead
2026-11-25, "Build now, ship Saturday"), and the core and C4 unchanged since f1003a8.

WHAT THESE PIN
  * `--book events` runs `step_eod_equity`, the core's and C4's own function, and nothing
    else: no fetcher, no panel, no CEFConnect, no account snapshot. The file it writes is
    the same contract (`EOD_COLUMNS`), in the events state directory.
  * The freshest-row rule holds for events as for the others: a point is written only once
    its own stamp has passed by Alpaca's clock, and a half day's point (stamped 17:00 New
    York after a 13:00 close, the client's rule since PRs #83/#84) is written from its stamp.
  * Its account start is never guessed: without QUANTT_EOD_FROM the step fails naming the
    events installer, and reads nothing.
  * It refuses a state directory not named `events`, before anything is written.
  * The core and C4 are byte-identical to f1003a8 (the origin/main this was cut from) on the
    same fakes, with no events file anywhere: exit codes, printed lines, client calls,
    subprocess commands and every file written.

Each events test fails on f1003a8, where `--book events` does not exist (BOOKS has no
entry, argparse refuses the choice).

Hermetic: test_collect.py's fakes (GETs only; no transmit method exists), tmp_path only, and
netguard refuses any socket. Every equity value is synthetic: these test the code, not the
account.
"""
import datetime as dt
import json
from pathlib import Path

import pytest

from quantt.broker import alpaca as al
from quantt.collect import collect as co
from quantt.collect.tests.test_collect import D, FakeClient, FakeRun, et
from quantt.collect.tests.test_collect_books import (C4_DEP, PLANS, c4_client, c4_env, core_day,
                                                     snapshot)
from scripts.cef.tests.noop_base import load_at_base

BASE = "f1003a8"                      # origin/main when events-pnl-of-record was cut
FROZEN_UTC = "2026-09-30T01:30:00+00:00"


def events_ctx(state: Path, client=None, eod_from=dt.date(2026, 9, 28)):
    """The context build_ctx gives an account-only book, with a fake client."""
    ctx = co.Ctx(book="events", client=client or FakeClient(), state_dir=state, cef_dir=None,
                 repo=Path("/nonexistent"), book_path=None, deployed=[],
                 run=co.no_panels("events"), cefconnect_nav=co.no_panels("events"))
    ctx.eod_from = eod_from
    return ctx


def events_state(tmp_path) -> Path:
    s = tmp_path / "events"
    s.mkdir()
    return s


def test_events_runs_the_cores_eod_step_and_nothing_else(tmp_path):
    state = events_state(tmp_path)
    client = FakeClient()
    lines = []
    rc = co.collect(events_ctx(state, client), out=lines.append)
    assert rc == co.EXIT_OK and lines == [f"{D} DATA COMPLETE flags=0 gaps=0"]
    st = json.loads((state / "data" / D.isoformat() / "status.json").read_text())["steps"]
    assert list(st) == ["eod_equity"] and st["eod_equity"]["ok"]
    # GETs on the account's clock, calendar and EOD history only: no account snapshot,
    # no positions, no auction prints, no assets.
    kinds = {c if isinstance(c, str) else c[0] for c in client.calls}
    assert kinds == {"clock", "calendar", "eod"}, client.calls
    text = (state / co.EOD_FILE).read_text().splitlines()
    assert text[0] == ",".join(co.EOD_COLUMNS)
    assert text[1].startswith("2026-09-28,100000.0,,") and text[2].startswith("2026-09-29,100010.0,10.00,")
    assert sorted(p.name for p in state.iterdir()) == ["data", "data.log", "eod_equity.csv"]
    # idle on the next slot: one clock and one calendar read, nothing written
    client2 = FakeClient()
    assert co.collect(events_ctx(state, client2), out=lines.append) == co.EXIT_OK
    assert client2.calls == ["clock", "calendar"] and lines[-1] == f"IDLE {D} complete"


def test_events_without_its_account_start_fails_naming_its_installer_and_reads_nothing(tmp_path):
    state = events_state(tmp_path)
    client = FakeClient()
    rc = co.collect(events_ctx(state, client, eod_from=None))
    st = json.loads((state / "data" / D.isoformat() / "status.json").read_text())["steps"]
    assert rc == co.EXIT_INCOMPLETE and not st["eod_equity"]["ok"]
    assert "install_events_vm.sh --eod-from" in st["eod_equity"]["err"]
    assert not [c for c in client.calls if isinstance(c, tuple) and c[0] == "eod"]
    assert not (state / co.EOD_FILE).exists()


class HalfDayClient(FakeClient):
    """Alpaca's calendar with 2026-11-27 closing at 13:00, and its EOD point stamped as the
    client's rule reads it: 17:00 New York, its close plus four hours."""
    HALF = dt.date(2026, 11, 27)

    def calendar(self, start, end):
        rows = super().calendar(start, end)
        return [dict(r, close="13:00") if r["date"] == self.HALF else r for r in rows]

    def eod_equity_history(self, start, end):
        self.calls.append(("eod", start, end))
        pts = [al.EODPoint(dt.date(2026, 11, 25), 100_000.0, et(dt.date(2026, 11, 25), 20, 0)),
               al.EODPoint(dt.date(2026, 11, 27), 100_123.45, et(self.HALF, 17, 0))]
        return [p for p in pts if start <= p.date <= end]


def test_a_half_days_point_is_written_once_its_1700_stamp_has_passed_and_not_before(tmp_path):
    state = events_state(tmp_path)
    early = HalfDayClient(now=et(HalfDayClient.HALF, 16, 50), next_open=et(dt.date(2026, 11, 30), 9, 30))
    assert co.collect(events_ctx(state, early, dt.date(2026, 11, 25))) == co.EXIT_INCOMPLETE
    st = json.loads((state / "data" / "2026-11-27" / "status.json").read_text())["steps"]
    assert "stamped 2026-11-27T17:00:00-05:00" in st["eod_equity"]["err"]
    assert [r.split(",")[0] for r in (state / co.EOD_FILE).read_text().splitlines()[1:]] == ["2026-11-25"]
    late = HalfDayClient(now=et(HalfDayClient.HALF, 17, 20), next_open=et(dt.date(2026, 11, 30), 9, 30))
    assert co.collect(events_ctx(state, late, dt.date(2026, 11, 25))) == co.EXIT_OK
    rows = (state / co.EOD_FILE).read_text().splitlines()[1:]
    assert [r.split(",")[:3] for r in rows] == [["2026-11-25", "100000.0", ""],
                                                ["2026-11-27", "100123.45", "123.45"]]


def test_main_runs_events_in_its_own_directory_with_the_installers_start(tmp_path):
    own = events_state(tmp_path)
    client = FakeClient()
    built = []

    def make(book, sd):
        built.append((book, sd))
        return events_ctx(sd, client, eod_from=None)
    rc = co.main(["--book", "events"], env={"QUANTT_STATE_DIR": str(own),
                                             co.EOD_FROM_ENV: "2026-09-29"}, make_ctx=make)
    assert rc == co.EXIT_OK and built == [("events", own)]
    assert [c[1] for c in client.calls if isinstance(c, tuple) and c[0] == "eod"] == [dt.date(2026, 9, 29)]
    for name in ("cef", "c4", "events_old"):
        other = tmp_path / name
        other.mkdir()
        rc = co.main(["--book", "events"], env={"QUANTT_STATE_DIR": str(other), co.EOD_FROM_ENV: "2026-09-29"},
                     make_ctx=lambda *a: pytest.fail("built a context in another book's state dir"))
        assert rc == co.EXIT_UNEXPECTED and list(other.iterdir()) == [], name


def test_build_ctx_gives_events_the_account_and_no_panels(monkeypatch, tmp_path):
    from quantt.broker import alpaca

    class FakeAlpaca:
        @classmethod
        def from_environment(cls, book):
            return ("client for", book)
    monkeypatch.setattr(alpaca, "AlpacaClient", FakeAlpaca)
    ctx = co.build_ctx("events", tmp_path)
    assert (ctx.client, ctx.cef_dir, ctx.book_path, ctx.deployed) == (("client for", "events"), None, None, [])
    for f in (ctx.run, ctx.cefconnect_nav):
        with pytest.raises(RuntimeError, match="account-only book"):
            f(["python", "scripts/cef/fetch_daily.py"], 60)


def test_an_account_only_book_listing_a_panel_step_is_refused():
    with pytest.raises(RuntimeError, match="account-only book may run only"):
        co.check_account_only_books({"events": {"steps": ("eod_equity", "prices_nav")}})
    co.check_account_only_books()          # the released list passes


# ------------------------------------------------- the core and C4, unchanged since f1003a8

@pytest.mark.parametrize("name", list(PLANS))
def test_the_cef_collector_is_byte_identical_to_f1003a8(name, tmp_path, monkeypatch):
    base = load_at_base("quantt/collect/collect.py", "collect_f1003a8", tmp_path, monkeypatch, base=BASE)
    b = core_day(base, monkeypatch, tmp_path / "run_base", PLANS[name])
    n = core_day(co, monkeypatch, tmp_path / "run_new", PLANS[name])
    for i, what in enumerate(("exit codes", "printed lines", "subprocess commands",
                              "client calls", "files written")):
        assert n[i] == b[i], f"{name}: {what} differ from {BASE}"


def c4_day(mod, monkeypatch, root: Path, eod_from):
    """Two C4 slots through module `mod`: the step fails without a start, or completes."""
    env = c4_env(root)
    state, cef = env
    from scripts.cef import data_books as db
    monkeypatch.setattr(mod, "_utc_now", lambda: FROZEN_UTC)
    rcs, lines, cmds, calls = [], [], [], []
    for _ in range(2):
        client, run = c4_client(), FakeRun()
        ctx = mod.Ctx(book="c4", client=client, state_dir=state, cef_dir=cef, repo=Path("/nonexistent"),
                      book_path=None, deployed=list(C4_DEP), run=run,
                      cefconnect_nav=db.refuse_cefconnect("c4"))
        ctx.eod_from = eod_from
        rcs.append(mod.collect(ctx, out=lines.append))
        cmds.append(run.cmds)
        calls.append(client.calls)
    return rcs, lines, cmds, calls, snapshot(state, cef)


@pytest.mark.parametrize("eod_from", [None, dt.date(2026, 9, 29)])
def test_the_c4_collector_is_byte_identical_to_f1003a8(eod_from, tmp_path, monkeypatch):
    base = load_at_base("quantt/collect/collect.py", "collect_f1003a8_c4", tmp_path, monkeypatch, base=BASE)
    b = c4_day(base, monkeypatch, tmp_path / "base", eod_from)
    n = c4_day(co, monkeypatch, tmp_path / "new", eod_from)
    for i, what in enumerate(("exit codes", "printed lines", "subprocess commands",
                              "client calls", "files written")):
        assert n[i] == b[i], f"C4 (eod_from {eod_from}): {what} differ from {BASE}"
    if eod_from is None:
        assert any(b"install_vm --book c4 --eod-from" in v for v in b[4].values())
