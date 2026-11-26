"""The two halves of the revert barrier agree on the files they share.

WHY. The twin (`quantt/twin/books.py`) reads the switch's files the way
`quantt/session/switch.py` writes them, without importing it, so that a change of format there
stops the twin loudly (books.py, "The two files"). The two were built on separate branches and
first meet in the weekend release (2026-11-28), so this test writes each file with the SWITCH's
own writer and reads it with the TWIN's reader. If either side's format drifts, this fails.
"""
from __future__ import annotations

import datetime as dt

from quantt.session import records as rec
from quantt.session import switch as sw
from quantt.twin import books

F = dt.date(2026, 11, 30)


def _open_segment(state, first="2026-11-30"):
    sw.write_sources(state, [
        {"source": "alpaca_eod_history", "label": "fixture", "first": "2026-09-28", "last": "2026-11-27"},
        {"source": sw.SOURCE_TWIN, "label": "fixture", "first": first, "last": None},
    ], note="fixture")


def _plan(state, marker):
    (state / F.isoformat()).mkdir(parents=True)
    doc = {"book": "cef", "status": "decided"}
    if marker is not None:
        doc["broker"] = marker
    rec.write_json_atomic(state / F.isoformat() / "plan.json", doc)


def _setting():
    return sw.parse({"broker": {"name": "ibkr", "from": "2026-11-30", "_note": "fixture"}},
                    book="cef", where="fixture")


def test_both_readers_see_the_same_open_segment(tmp_path):
    _open_segment(tmp_path)
    assert sw.at_ibkr_since(tmp_path) == dt.date(2026, 11, 30)
    assert books.open_ibkr_segment(tmp_path) == "2026-11-30"


def test_a_plan_marked_by_the_switch_passes_the_twins_barrier(tmp_path):
    _open_segment(tmp_path)
    _plan(tmp_path, sw.record(_setting(), F))
    assert books.revert_barrier("cef", tmp_path, F) is None


def test_a_plan_without_the_marker_holds_at_the_twin(tmp_path):
    _open_segment(tmp_path)
    _plan(tmp_path, None)
    why = books.revert_barrier("cef", tmp_path, F)
    assert why and "revert barrier" in why


def test_no_sources_file_means_no_barrier_on_either_side(tmp_path):
    _plan(tmp_path, None)
    assert sw.at_ibkr_since(tmp_path) is None
    assert books.open_ibkr_segment(tmp_path) is None
    assert books.revert_barrier("cef", tmp_path, F) is None


def test_a_closed_segment_is_not_open_on_either_side(tmp_path):
    sw.write_sources(tmp_path, [
        {"source": "alpaca_eod_history", "label": "fixture", "first": "2026-09-28", "last": "2026-11-27"},
        {"source": "ibkr_twin_ledger", "label": "fixture", "first": "2026-11-30", "last": "2026-12-04"},
        {"source": "alpaca_eod_history", "label": "fixture", "first": "2026-12-07", "last": None},
    ], note="fixture")
    assert sw.at_ibkr_since(tmp_path) is None
    assert books.open_ibkr_segment(tmp_path) is None
