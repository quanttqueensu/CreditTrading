"""The P&L record restarts at IBKR (team lead, 2026-12-02: "we should restart pnl from ibkr
perspective alone", then "2 Dec, from zero" and a portfolio line "in our own tools").

ops/orient.py `official_pnl` restarts a switched book's record at its first IBKR row, from a base of
the ledger's value at the close before; the rows before are an earlier record, never added.
`pnl_portfolio` sums the three books' records at IBKR. ops/daily_page.py `newest_source` starts the
IBKR record from the same base, so the first IBKR session counts. Synthetic series only: these test
the code, never a claim about the accounts."""
import contextlib
import datetime as dt
import io
import json

import pytest

from ops import daily_page as dp
from ops import orient, prod_state

D = dt.date.fromisoformat
ALPACA, TWIN = "alpaca_eod_history", "ibkr_twin_ledger"

# Alpaca's record funded 2026-11-27, two sessions on it; the twin's ledger from 2026-12-02. The
# ledger's value at the 2026-12-01 close is 99,756.55 (capital 100,000 less 243.45 booked in the
# side-by-side sessions), so 2026-12-02's row is 99,856.55 with change +100.
CEF_ROWS = [["2026-11-27", "100000.0", ""], ["2026-11-30", "99800.0", "-200.0"],
            ["2026-12-01", "99700.0", "-100.0"], ["2026-12-02", "99856.55", "100.0"],
            ["2026-12-03", "99806.55", "-50.0"]]
SEGS = [[ALPACA, "2026-11-27", "2026-12-01"], [TWIN, "2026-12-02", None]]


def _files(rows, segs=SEGS):
    name = prod_state.PNL_FILES["eod_equity"][0]
    raw = {"eod_equity": {"rows": rows, "n_rows": len(rows), "file": name},
           "scores": {"absent": "scores.csv"}, "dist": {"absent": "distribution_scores.csv"}}
    if segs is not None:
        raw["eod_sources"] = {"segments": segs}
    return prod_state.pnl_readings(raw, "quantt-vm:/s")


def _official(rows, segs=SEGS):
    files = _files(rows, segs)
    return orient.official_pnl(files["eod_equity"], source_changes=orient.source_changes(files))


def test_the_names_are_the_runners_own():
    from quantt.session import switch
    assert orient.SOURCE_TWIN == switch.SOURCE_TWIN == dp.SOURCE_TWIN
    assert switch.SOURCE_ALPACA == ALPACA
    assert orient.PORTFOLIO_BOOKS == switch.BOOKS


def test_the_record_restarts_at_ibkr_from_the_ledgers_base_and_the_earlier_record_is_apart():
    o = _official(CEF_ROWS)
    # Chained across the switch (the old rule) the cumulative was -200 -100 +100 -50 = -250.
    assert o["cumulative_usd"] == pytest.approx(50.0)
    assert o["n_sessions"] == 2
    assert o["restart"]["date"] == "2026-12-02"
    assert o["restart"]["base"] == {"date": "2026-12-01", "equity": pytest.approx(99756.55)}
    assert o["first_funded"]["date"] == "2026-12-01"
    assert o["restart"]["earlier"] == {"first": "2026-11-27", "first_equity": 100000.0, "last": "2026-12-01",
                                       "last_equity": 99700.0, "n_sessions": 2,
                                       "cumulative_usd": pytest.approx(-300.0)}
    assert o["hwm"]["date"] == "2026-12-02" and o["drawdown_usd"] == pytest.approx(-50.0)
    assert [s["date"] for s in o["sessions"]] == ["2026-12-02", "2026-12-03"]
    assert o["vol"]["n"] == 2                      # 2026-12-02's return is over the ledger's own base
    assert o["disagreements"] == [] and "source_changes" not in o
    assert [d for d, _ in o["series"]] == ["2026-12-01", "2026-12-02", "2026-12-03"]


def test_before_the_first_ibkr_row_the_record_is_unmeasured_never_the_earlier_one():
    with pytest.raises(orient.Unmeasured, match="restarts at IBKR on 2026-12-02 .* no row for it yet"):
        _official(CEF_ROWS[:3])


@pytest.mark.parametrize("rows, match", [
    (CEF_ROWS[:3] + [["2026-12-03", "99806.55", "-50.0"]], "has no row for that session"),
    (CEF_ROWS[:3] + [["2026-12-02", "99856.55", ""]], "no change_usd"),
])
def test_without_its_first_row_or_its_change_the_base_is_not_known(rows, match):
    with pytest.raises(orient.Unmeasured, match=match):
        _official(rows)


def test_a_book_that_never_switched_reads_exactly_as_before():
    rows = CEF_ROWS[:3]
    o = _official(rows, segs=None)
    assert "restart" not in o and "series" not in o and "source_changes" not in o
    assert o["first_funded"] == {"date": "2026-11-27", "equity": 100000.0}
    assert o["cumulative_usd"] == pytest.approx(-300.0) and o["n_sessions"] == 2
    assert list(o) == ["source", "first_funded", "last", "n_sessions", "cumulative_usd", "hwm", "drawdown_usd",
                       "drawdown_frac", "vol", "disagreements", "sessions"]


def _restarted(base_eq, changes, restart="2026-12-02", base="2026-12-01"):
    days = ["2026-12-02", "2026-12-03", "2026-12-04"][:len(changes)]
    eq, series = base_eq, [[base, base_eq]]
    for d, c in zip(days, changes):
        eq += c
        series.append([d, eq])
    return {"restart": {"date": restart, "base": {"date": base, "equity": base_eq}, "earlier": None},
            "series": series}


def test_the_portfolio_sums_the_three_records_at_ibkr():
    pf = orient.pnl_portfolio({"cef": _restarted(99756.55, [100.0, -50.0]),
                               "c4": _restarted(99275.08, [-300.0, 200.0]),
                               "events": _restarted(171245.04, [500.0, 100.0])})
    assert pf["books"] == ["c4", "cef", "events"] and pf["restart"] == "2026-12-02"
    assert pf["base"] == {"date": "2026-12-01", "equity": pytest.approx(370276.67)}
    assert pf["cumulative_usd"] == pytest.approx(550.0) and pf["n_sessions"] == 2
    assert pf["day_change_usd"] == pytest.approx(250.0)
    assert pf["return"] == pytest.approx(550.0 / 370276.67)
    assert pf["hwm"]["date"] == "2026-12-03" and pf["behind"] == []


def test_a_book_behind_is_named_and_the_sum_stops_at_the_shared_date():
    pf = orient.pnl_portfolio({"cef": _restarted(100000.0, [100.0, -50.0]),
                               "c4": _restarted(100000.0, [-300.0]),
                               "events": _restarted(170000.0, [500.0, 100.0])})
    assert pf["last"]["date"] == "2026-12-02" and pf["cumulative_usd"] == pytest.approx(300.0)
    assert pf["behind"] == ["c4"]


@pytest.mark.parametrize("c4, match", [
    ({"UNMEASURED": "eod_equity.csv: gone"}, "c4 \\(eod_equity.csv: gone\\)"),
    ({"cumulative_usd": 1.0}, "c4 \\(its record has not restarted at IBKR\\)"),
    (_restarted(100000.0, [1.0], restart="2026-12-03", base="2026-12-02"), "restarted on different dates"),
])
def test_a_partial_sum_is_never_the_portfolio(c4, match):
    pf = orient.pnl_portfolio({"cef": _restarted(100000.0, [1.0]), "c4": c4, "events": _restarted(1.0, [1.0])})
    assert set(pf) == {"UNMEASURED"} and pf["UNMEASURED"] and __import__("re").search(match, pf["UNMEASURED"])


def test_before_any_record_restarts_the_portfolio_says_so():
    pf = orient._portfolio({"cumulative_usd": 1.0}, {"c4": {"official": {"cumulative_usd": 1.0}}})
    assert "no book's record has restarted at IBKR yet" in pf["UNMEASURED"]


def test_the_renderer_prints_the_record_at_ibkr_the_earlier_record_and_the_portfolio():
    o = _official(CEF_ROWS)
    sec = {"prod": "vm", "official": o, "vol_target": None,
           "table": {"rows": [], "sums": {}, "notes": [], "file_gaps": []}, "books": {},
           "portfolio": orient.pnl_portfolio({"cef": o, "c4": _restarted(99275.08, [-300.0, 200.0]),
                                              "events": _restarted(171245.04, [500.0, 100.0])})}
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        orient._render_pnl(sec)
    text = buf.getvalue()
    assert "restarted from zero at IBKR on 2026-12-02" in text
    assert "cumulative at IBKR" in text and "+$50.00" in text and "from the 2026-12-01 close ($99,756.55" in text
    assert "earlier record" in text and "-$300.00 over 2 session(s)" in text and "never added" in text
    assert "portfolio at IBKR" in text and "+$550.00" in text
    assert "Alpaca's docs say neither" not in text


# ---------------------------------------------------------------- the daily page

HDR = "date,equity,change_usd,read_at_utc"


def _eod(rows):
    return "\n".join([HDR] + [f"{d},{e},{c},2026-01-01T00:00:00+00:00" for d, e, c in rows])


def _src(segs=SEGS):
    return json.dumps({"segments": [{"source": s, "label": s, "first": f, "last": la} for s, f, la in segs]})


def test_the_daily_page_counts_the_first_ibkr_session_from_the_base():
    rows = dp.eod_rows(_eod(CEF_ROWS), "x")
    kept, rec = dp.newest_source(_src(), rows, "x")
    # Before 2026-12-02 the segment's first row was the start: to date 2026-12-03 was -50, not +50.
    assert kept[0] == ("2026-12-01", pytest.approx(99756.55), None)
    assert [d for d, _, _ in kept] == ["2026-12-01", "2026-12-02", "2026-12-03"]
    assert rec["base"] == "2026-12-01" and rec["rows_before_it"] == 3
    assert kept[-1][1] - kept[0][1] == pytest.approx(50.0)


def test_the_daily_page_combined_line_prints_from_the_first_ibkr_session():
    one = CEF_ROWS[:4]
    parts = {f"eod_{b}": _eod(one) for b in ("cef", "c4")}
    parts.update({f"src_{b}": _src() for b in ("cef", "c4")})
    out = []
    for k, v in parts.items():
        out += [dp.BEGIN + k, v, "", dp.END + k]
    page = dp.build("\n".join(out + [dp.DONE]) + "\n")
    c = page["combined"]
    assert "unmeasured" not in c, c
    assert (c["first"], c["last"], c["sessions"]) == ("2026-12-01", "2026-12-02", 1)
    assert c["to_date"] == pytest.approx(200.0)


@pytest.mark.parametrize("segs, rows, match", [
    ([[TWIN, "2026-12-02", None]], CEF_ROWS, "no closed segment ends before"),
    (SEGS, CEF_ROWS[:3] + [["2026-12-02", "99856.55", ""]], "no change_usd"),
])
def test_the_daily_page_never_starts_the_ibkr_record_from_a_nearer_row(segs, rows, match):
    with pytest.raises(ValueError, match=match):
        dp.newest_source(_src(segs), dp.eod_rows(_eod(rows), "x"), "x")


def test_the_daily_page_leaves_an_alpaca_segment_as_it_was():
    segs = [[TWIN, "2026-11-27", "2026-11-30"], [ALPACA, "2026-12-01", None]]
    rows = dp.eod_rows(_eod(CEF_ROWS), "x")
    kept, rec = dp.newest_source(_src(segs), rows, "x")
    assert [d for d, _, _ in kept] == ["2026-12-01", "2026-12-02", "2026-12-03"] and "base" not in rec


def test_the_events_book_restarts_at_ibkr_through_prod_states_own_reading():
    """2026-12-03: prod_state's events reading dropped the sources file it read, so orient chained
    the events record across its move to IBKR (100,319.48 Alpaca, then 170,702.215 at the ledger)
    and the portfolio line stayed UNMEASURED. The reading must carry the segments, as the core's does."""
    rows = [["2026-11-20", "100000.0", ""], ["2026-12-01", "100319.48", "319.48"],
            ["2026-12-02", "170702.215", "-542.18"]]
    raw = {"eod_equity": {"rows": rows, "n_rows": len(rows), "file": "eod_equity.csv"},
           "sleeve_scores": {"rows": [], "n_rows": 0, "file": "sleeve_scores.csv"},
           "eod_sources": {"segments": [[ALPACA, "2026-11-20", "2026-12-01"], [TWIN, "2026-12-02", None]]}}
    files = prod_state.events_pnl_readings(raw, "quantt-vm:/e")
    sc = orient.source_changes(files)
    assert sc == ((D("2026-12-02"), TWIN),)
    o = orient.official_pnl(files["eod_equity"], source_changes=sc)
    assert o["restart"]["base"] == {"date": "2026-12-01", "equity": pytest.approx(171244.395)}
    assert o["cumulative_usd"] == pytest.approx(-542.18) and o["n_sessions"] == 1
