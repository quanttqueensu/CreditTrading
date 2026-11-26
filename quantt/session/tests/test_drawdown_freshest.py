"""HALVE/KILL's own record reads the freshest EOD row, labelled (book json `risk.drawdown_read`).

THE RULING (team lead, 2026-11-24, by question prompt): "Previous close, labelled", still
report-only on paper. At the 22:00 decide Alpaca's EOD row for the as-of D is not there yet
(it lands overnight, after the decide), so step 2b's as-of reading was UNMEASURED on every session, and
its `would_on` said an acting mode would refuse every decide
(results/ops/HEALTH_CHECK_2026-11-24.md §2). With `risk.drawdown_read = "freshest"` the record
reads `drawdown.freshest`, the rule te4's K0 already reads by: the as-of's own row if it
exists, else the session before the as-of, labelled one session stale. What is pinned:

  * the reader: D's row first (0 sessions stale); D-1's only when D's has not landed (1
    session stale, labelled); an older newest row or a bad file is UNMEASURED; a "previous"
    that is not before the as-of raises;
  * the book-json switch: absent is the as-of reading; "freshest" is the rule; anything else,
    or the key without `risk.drawdown`, raises; both released books set it;
  * in the session: the record and the DRAWDOWN line carry the label, and the exit, orders,
    plan_sha and plan.json apart from `drawdown` are those of the key-absent session
    (report mode: nothing that trades reads it);
  * K0 reads through the same function, so its reading cannot drift from step 2b's.
Every test here fails on b912a56 (no `freshest`, no `drawdown_read`). With the key absent the
record is b912a56's byte for byte: test_rulings_20261124_noop.py.

Hermetic: synthetic eod_equity.csv files under tmp_path, test_run's FakeClient.
"""
import datetime as dt
import json
from pathlib import Path

import pytest

from quantt.session import drawdown as ddm
from quantt.session import run as rn
from quantt.session.tests.test_run import ASOF, BOOK, D, EVE, LATE, SPEC, make, to_send_time

ET = rn.gt.ET
PREV = dt.date(2026, 9, 25)                    # the NYSE session before ASOF (Monday 2026-09-28)
LEVELS = {"halve_drawdown": 0.12, "kill_drawdown": 0.18}
DSPEC = {**SPEC, "risk": {**SPEC["risk"], **LEVELS}}


def eod(state: Path, rows) -> None:
    (state / ddm.OFFICIAL_FILE).write_text(
        "date,equity,change_usd,read_at_utc\n"
        + "".join(f"{d.isoformat()},{e},,x\n" for d, e in rows))


# ------------------------------------------------------------- the reader

def test_the_as_ofs_own_row_is_read_first_labelled_zero_sessions_stale(tmp_path):
    eod(tmp_path, [(PREV, 100_000.0), (ASOF, 99_000.0)])
    rec = ddm.freshest(tmp_path, DSPEC, ASOF, ddm.REPORT, PREV)
    assert rec["status"] == ddm.OK and rec["read_through"] == ASOF
    assert rec["reading"]["stale"] == {"row_date": ASOF, "sessions": 0}
    assert "the as-of's own row, 2026-09-28: 0 sessions stale" in ddm.lines(rec)[0]


def test_at_22_00_the_session_before_is_read_and_labelled_one_session_stale(tmp_path):
    eod(tmp_path, [(dt.date(2026, 9, 24), 100_000.0), (PREV, 85_000.0)])
    assert ddm.check(tmp_path, DSPEC, ASOF, ddm.REPORT)["status"] == ddm.UNMEASURED   # as built
    rec = ddm.freshest(tmp_path, DSPEC, ASOF, ddm.REPORT, PREV)
    assert rec["status"] == ddm.HALVE and rec["read_through"] == PREV
    assert rec["reading"]["stale"] == {"row_date": PREV, "sessions": 1}
    assert rec["would_on"] == ddm.WOULD_ON[ddm.HALVE]                 # not "refuse the decide"
    line = ddm.lines(rec)[0]
    assert ("read through 2026-09-25: the newest row is 2026-09-25, 1 session before the as-of "
            "2026-09-28, labelled stale") in line and "HALVE LINE BREACHED" in line


def test_a_row_older_than_the_session_before_or_a_bad_file_is_unmeasured(tmp_path):
    eod(tmp_path, [(dt.date(2026, 9, 23), 100_000.0), (dt.date(2026, 9, 24), 99_000.0)])
    rec = ddm.freshest(tmp_path, DSPEC, ASOF, ddm.REPORT, PREV)
    assert rec["status"] == ddm.UNMEASURED and rec["read_through"] == PREV
    assert "2026-09-24" in rec["why"] and rec["would_on"] == ddm.WOULD_ON[ddm.UNMEASURED]
    (tmp_path / ddm.OFFICIAL_FILE).write_text("date,equity\n2026-09-28,abc\n")
    assert ddm.freshest(tmp_path, DSPEC, ASOF, ddm.REPORT, PREV)["status"] == ddm.UNMEASURED
    (tmp_path / ddm.OFFICIAL_FILE).unlink()
    assert "no eod_equity.csv" in ddm.freshest(tmp_path, DSPEC, ASOF, ddm.REPORT, PREV)["why"]


def test_a_bad_as_of_row_is_never_read_past(tmp_path):
    """The freshest row decides even when it is bad: no fallback past a row it has."""
    eod(tmp_path, [(PREV, 100_000.0), (ASOF, 99_000.0)])
    bad = {**DSPEC, "risk": {**DSPEC["risk"], "halve_drawdown": 12}}  # a percent: refused
    rec = ddm.freshest(tmp_path, bad, ASOF, ddm.REPORT, PREV)
    assert rec["status"] == ddm.UNMEASURED and rec["read_through"] == ASOF


@pytest.mark.parametrize("previous", [ASOF, dt.date(2026, 9, 29)])
def test_a_previous_session_not_before_the_as_of_raises(tmp_path, previous):
    eod(tmp_path, [(PREV, 100_000.0)])
    with pytest.raises(ValueError, match="cannot be"):
        ddm.freshest(tmp_path, DSPEC, ASOF, ddm.REPORT, previous)


def test_k0_reads_through_the_same_function(tmp_path, monkeypatch):
    """One definition for K0 and step 2b: `_thin_k0_drawdown` is `freshest` on the calendar's
    session before the as-of, and an error is still K0's fail-closed UNMEASURED."""
    eod(tmp_path, [(dt.date(2026, 9, 24), 100_000.0), (PREV, 99_000.0)])
    c = make(tmp_path / "x")[0]
    deps = rn.Deps(client=c, env={}, refresh=None, closes=None, navs=None, targets=None,
                   halts=None, drawdown=ddm.REPORT)
    cal = c.calendar(ASOF - dt.timedelta(days=14), ASOF + dt.timedelta(days=14))
    assert rn._thin_k0_drawdown(deps, tmp_path, DSPEC, ASOF, cal) == \
        ddm.freshest(tmp_path, DSPEC, ASOF, ddm.REPORT, PREV)
    seen = []
    monkeypatch.setattr(ddm, "freshest", lambda *a: seen.append(a) or {"status": "x"})
    assert rn._thin_k0_drawdown(deps, tmp_path, DSPEC, ASOF, cal) == {"status": "x"}
    assert seen == [(tmp_path, DSPEC, ASOF, ddm.REPORT, PREV)]
    assert rn._thin_k0_drawdown(deps, tmp_path, DSPEC, ASOF, [])["status"] == ddm.UNMEASURED


# ------------------------------------------------------------- the book-json switch

@pytest.mark.parametrize("risk, want", [({"drawdown": "report"}, None),
                                        ({"drawdown": "report", "drawdown_read": "freshest",
                                          "_drawdown_read_note": "x"}, "freshest")])
def test_drawdown_read_absent_is_the_as_of_reading(tmp_path, risk, want):
    path = tmp_path / "book.json"
    path.write_text(json.dumps({"book_id": "b", "risk": risk}))
    assert rn.drawdown_read_for(rn.Book("cef", "cef", Path("x"), path)) == want


@pytest.mark.parametrize("risk", [{"drawdown": "report", "drawdown_read": "as_of"},
                                  {"drawdown": "report", "drawdown_read": None},
                                  {"drawdown_read": "freshest"}])
def test_a_drawdown_read_that_is_not_a_rule_raises(tmp_path, risk):
    path = tmp_path / "book.json"
    path.write_text(json.dumps({"book_id": "b", "risk": risk}))
    with pytest.raises(rn.SessionError, match="drawdown_read"):
        rn.drawdown_read_for(rn.Book("cef", "cef", Path("x"), path))


def test_both_released_books_read_the_freshest_row(monkeypatch):
    from quantt.broker import alpaca
    monkeypatch.setattr(alpaca.AlpacaClient, "from_environment",
                        classmethod(lambda cls, name, **kw: object()))
    for name in ("cef", "c4"):
        book = rn.BOOKS[name]
        assert rn.drawdown_for(book) == ddm.REPORT and rn.drawdown_read_for(book) == ddm.FRESHEST
        deps = rn.default_deps(book, rn.load_spec(book.spec_path), {"QUANTT_ENV_FILE": "unused"})
        assert deps.drawdown_read == ddm.FRESHEST


# ------------------------------------------------------------- in the session

def _decide(tmp_path, read, rows):
    c, deps, state, seen, out = make(tmp_path, clock_ts=EVE, now_utc=EVE.astimezone(dt.timezone.utc),
                                     execution=LATE)
    eod(state, rows)
    deps.drawdown, deps.drawdown_read = ddm.REPORT, read
    code = rn.run_session(BOOK, DSPEC, deps)
    return code, json.loads((state / D.isoformat() / "plan.json").read_text()), "".join(out)


def test_the_22_00_decide_records_the_previous_close_labelled_and_trades_as_without_it(tmp_path):
    rows = [(dt.date(2026, 9, 24), 100_000.0), (PREV, 99_500.0)]
    c0, off, out0 = _decide(tmp_path / "absent", None, rows)
    c1, on, out1 = _decide(tmp_path / "freshest", ddm.FRESHEST, rows)
    assert off["drawdown"]["status"] == ddm.UNMEASURED and "read_through" not in off["drawdown"]
    d = on["drawdown"]
    assert d["status"] == ddm.OK and d["read_through"] == PREV.isoformat()
    assert d["reading"]["stale"] == {"row_date": PREV.isoformat(), "sessions": 1}
    assert d["would_on"] == "nothing" and d["acted"] is False
    assert "1 session before the as-of 2026-09-28, labelled stale" in out1
    # Report mode: nothing that trades reads it.
    assert c0 == c1 == rn.EXIT_PLANNED
    off.pop("drawdown"), on.pop("drawdown")
    assert on == off and on["orders"] and on["plan_sha"] == off["plan_sha"]


def test_the_morning_backstop_reads_the_as_ofs_own_row(tmp_path):
    c, deps, state, seen, out = make(tmp_path, clock_ts=EVE, now_utc=EVE.astimezone(dt.timezone.utc),
                                     execution=LATE)
    eod(state, [(PREV, 100_000.0), (ASOF, 80_000.0)])
    deps.drawdown, deps.drawdown_read = ddm.REPORT, ddm.FRESHEST
    to_send_time(c, deps, dt.datetime(2026, 9, 29, 9, 0, tzinfo=ET))
    assert rn.run_session(BOOK, DSPEC, deps) == rn.EXIT_PLANNED
    d = json.loads((state / D.isoformat() / "plan.json").read_text())["drawdown"]
    assert d["status"] == ddm.KILL and d["reading"]["stale"]["sessions"] == 0
