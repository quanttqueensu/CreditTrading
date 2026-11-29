"""risk_daily's traded-session count and the switch to IBKR (contract B9; quantt/session/switch.py).

WHAT THESE PIN (independent re-review, 2026-11-26, MAJOR 8)
  * Without eod_equity_sources.json the count is 727b5c7's, read from git and run beside this one
    (scripts/cef/tests/noop_base.py): scores.csv's traded ROWS, a re-run's duplicate row included.
    The first build of the switch counted distinct dates and broke that no-op; this fails on it.
  * For a book that trades at IBKR, the sessions the twin booked it that no traded row names are
    added to that count, and no more.
Synthetic files in tmp_path; they test the count, never the market.
"""
import datetime as dt

from quantt.session import switch as sw
from scripts.cef.tests.noop_base import load_at_base
from scripts.ops import risk_daily as rd

ASOF = dt.date(2026, 10, 2)
SCORES = ("date,traded,verdict,n_orders,n_filled,auction_pnl_usd\n"
          "2026-09-28,True,PASS,1,1,1.00\n"
          "2026-09-29,True,PASS,1,1,1.00\n"
          "2026-09-29,True,PASS,1,1,1.00\n"          # a re-run's duplicate row
          "2026-09-30,False,PASS,0,0,0.00\n")


def test_without_the_switch_the_count_is_727b5c7s_rows_duplicates_included(tmp_path, monkeypatch):
    base = load_at_base("scripts/ops/risk_daily.py", "risk_daily_727b5c7", tmp_path / "b", monkeypatch,
                        base="727b5c7")
    state = tmp_path / "cef"
    state.mkdir()
    (state / "scores.csv").write_text(SCORES)
    assert base.traded_sessions(state, ASOF) == 3
    assert rd.traded_sessions(state, ASOF) == 3


def test_a_switched_book_adds_only_the_twin_sessions_no_traded_row_names(tmp_path):
    state = tmp_path / "cef"
    state.mkdir()
    (state / "scores.csv").write_text(SCORES)
    sw.write_sources(state, [
        {"source": sw.SOURCE_ALPACA, "label": "a", "first": dt.date(2026, 9, 28), "last": dt.date(2026, 9, 28)},
        {"source": sw.SOURCE_TWIN, "label": "t", "first": dt.date(2026, 9, 29), "last": None,
         "traded_sessions": ["2026-09-29", "2026-10-01", "2026-10-05"]}], note="fixture")
    # 3 traded rows, plus 2026-10-01 (2026-09-29 is already a traded row; 2026-10-05 is after the as-of)
    assert rd.traded_sessions(state, ASOF) == 4
