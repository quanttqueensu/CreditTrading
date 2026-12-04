"""The Event Book on the public site switches from its after-close readings to its official end-of-day
history as soon as the collector has written `events/eod_equity.csv` (docs/ROADMAP.md 7.3; team lead
2026-11-25, "Build now, ship Saturday"). No site code changed for it: the exporter reads every book's
`eod_equity.csv` by the same `official()`, and the portfolio prefers an official history whenever one
is readable (dashboard/build.py `portfolio`). These pin that, through the exporter and the real file
formats (dashboard/tests/synth.py), so a later change that keeps the Event Book on its readings, or
falls back to them when its official file is unreadable, fails here. The look of the page is not
touched and not tested here.

From 2026-12-03 the page shows the record at IBKR only (team lead, "make our site only ibkr pnl"): a
book whose record is not the twin's is left out, so the Event Book's account readings are never shown.

Every number is synthetic.
"""
import datetime as dt

import pytest

from dashboard import build as B, export as E
from dashboard.tests import synth

NOW = dt.datetime(2026, 11, 25, 13, 20, tzinfo=dt.timezone.utc)


@pytest.fixture(autouse=True)
def record_from_the_event_books_first_send(monkeypatch):
    """The synthetic Event Book first sends on 2026-11-23 and is verified only on that day; the shipped
    RECORD_START (2026-11-24) would leave it no session. 2026-11-20 starts it at its first send."""
    monkeypatch.setattr(B, "RECORD_START", "2026-11-20")


def events_snapshot(tmp_path, eod_rows=None, eod_text=None):
    st, sb = synth.make_state(tmp_path)
    if eod_rows is not None:
        (st / "events" / "eod_equity.csv").write_text(synth.eod(eod_rows))
    if eod_text is not None:
        (st / "events" / "eod_equity.csv").write_text(eod_text)
    snap = E.export(st, sb, NOW)
    assert E.check(snap) == [], E.check(snap)
    snap["books"] = [b for b in snap["books"] if b["name"] == "events"]     # the Event Book alone
    return snap


def event_book(pf):
    (x,) = [x for x in pf["books"] if x["b"]["name"] == "events"]
    return x


def at_ibkr(snap):
    """The book's record as the exporter writes it once the collector has opened its IBKR segment
    (test_export_ibkr.py pins that shape): the twin's record_source, from the first row after the base."""
    b = snap["books"][0]
    v = b["official"]["value"]
    v.update(record_source=E.SOURCE_TWIN, since=v["rows"][1]["date"], earlier=[])
    b["session"]["value"]["record_source"] = E.SOURCE_TWIN
    return snap


def test_without_a_record_at_ibkr_the_event_book_is_left_out_never_on_its_readings(tmp_path):
    """Team lead 2026-12-03, "make our site only ibkr pnl": its account's after-close readings (Alpaca's),
    and an Alpaca end-of-day history, are not shown; the book is left out and named."""
    for snap in (events_snapshot(tmp_path / "a"),
                 events_snapshot(tmp_path / "b", [("2026-11-20", 100000.0, None), ("2026-11-23", 100005.0, 5.0)])):
        pf = B.portfolio(snap)
        assert not pf["books"]
        assert [(b["name"], why) for b, why in pf["excluded"]] == [("events", B.NOT_AT_IBKR)]
        assert B.newest_row(snap["books"][0])[0] is None


def test_once_its_record_is_at_ibkr_the_event_book_is_on_it(tmp_path):
    rows = [("2026-11-19", 100000.0, None), ("2026-11-20", 100000.0, 0.0), ("2026-11-23", 100005.0, 5.0)]
    snap = at_ibkr(events_snapshot(tmp_path, rows))
    x = event_book(B.portfolio(snap))
    assert x["kind"] == "official" and x["pending"] is None
    assert x["dated"][-1][2] == 5.0, "the record's change, not the after-close reading's +10"
    row, kind, _ = B.newest_row(snap["books"][0])
    assert (row["date"], row["change_usd"], kind) == ("2026-11-23", 5.0, "official")


def test_until_the_newest_point_lands_the_evenings_reading_joins_the_record(tmp_path):
    """The same join as the core books (pending_reading): the reading's base must be the last close of
    the record (100,000 at 2026-11-20 here, as verify's last_equity), and from the same source."""
    snap = at_ibkr(events_snapshot(tmp_path, [("2026-11-19", 100000.0, None), ("2026-11-20", 100000.0, 0.0)]))
    x = event_book(B.portfolio(snap))
    assert x["kind"] == "official" and x["pending"] == "2026-11-23" and x["dated"][-1][2] == 10.0


def test_an_unreadable_official_file_leaves_the_book_out_and_never_falls_back_to_its_readings(tmp_path):
    snap = events_snapshot(tmp_path, eod_text=synth.EOD_HEAD + "2026-11-20,abc,,2026-11-21T08:40:04+00:00\n")
    assert "UNMEASURED" in snap["books"][0]["official"]
    pf = B.portfolio(snap)
    assert not pf["books"]
    assert [(b["name"], why) for b, why in pf["blocked"]] == [("events", "its official history could not be read")]
