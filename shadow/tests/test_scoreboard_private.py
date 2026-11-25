"""The private page: a session held on an older decision is counted, and a pair is compared only where it is like for like."""
import csv
import json

import pytest

from shadow import book as book_mod
from shadow import engine, scoreboard
from shadow.tests.test_engine import _book, _days, _evening, _px, _state

FIELDS = engine.SCORE_FIELDS


def _scores(st, slug, rows):
    d = st / slug
    (d / "decisions").mkdir(parents=True, exist_ok=True)
    with open(d / "scores.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in FIELDS})


def _decision(st, slug, asof, panels):
    (st / slug / "decisions" / f"{asof}.json").write_text(json.dumps({"asof": asof, "weights": {}, "panel_sha256": panels}))


def test_a_missing_decision_makes_one_stale_session(tmp_path):
    """Fails if the count reads only UNMEASURED rows: the book is SCORED throughout, on an older decision once."""
    days = _days(12)
    px = _px(days, seed=8)
    st = _state(tmp_path, px)
    b = _book(tmp_path, days)
    skip = days[5]
    for d in days[1:-1]:
        if d != skip:
            engine.decide(b, st, d, now=_evening(d))
    engine.mark(b, st, px)
    df = scoreboard.read_scores(st, b)
    assert (df["status"] != "UNMEASURED").all()
    assert scoreboard.stale_decisions(df) == 1
    row = df.set_index("date").loc[days[7]]
    assert row["decision_asof"] == str(days[4])          # held over days[6] -> days[7] on the as-of before the skip


def test_no_stale_session_when_every_decision_is_there(tmp_path):
    days = _days(10)
    px = _px(days, seed=9)
    st = _state(tmp_path, px)
    b = _book(tmp_path, days)
    for d in days[1:-1]:
        engine.decide(b, st, d, now=_evening(d))
    engine.mark(b, st, px)
    assert scoreboard.stale_decisions(scoreboard.read_scores(st, b)) == 0


def _pair_books(tmp_path):
    out = []
    for slug, cmp in (("pa", "pb"), ("pb", None)):
        raw = {"slug": slug, "card": "none", "signal": "shadow.tests._signals:last_return", "fill": "next_close",
               "panels": {}, "refresh": [], "notional_usd": 1_000_000, "started": "2026-01-02", "enabled": True,
               "public": False, **({"compare_to": cmp} if cmp else {})}
        (tmp_path / f"{slug}.json").write_text(json.dumps(raw))
    return {b.slug: b for b in book_mod.load_all(tmp_path)}


def test_a_pair_is_compared_only_on_sessions_both_scored_on_the_same_decision_and_panels(tmp_path):
    st = tmp_path / "state"
    books = _pair_books(tmp_path)
    row = lambda d, s, a, p, t: {"date": d, "status": s, "decision_asof": a, "pnl_price_usd": p, "pnl_total_usd": t}  # noqa: E731
    _scores(st, "pa", [row("2026-01-06", "SCORED", "2026-01-02", 10, 11), row("2026-01-07", "SCORED", "2026-01-05", 5, 5),
                       row("2026-01-08", "SCORED", "2026-01-06", 7, 7), row("2026-01-09", "SCORED", "2026-01-07", 1, 1),
                       row("2026-01-12", "UNMEASURED", "2026-01-08", "", "")])
    _scores(st, "pb", [row("2026-01-06", "SCORED", "2026-01-02", 4, 4), row("2026-01-07", "SCORED", "2026-01-05", 2, 3),
                       row("2026-01-08", "SCORED", "2026-01-05", 9, 9), row("2026-01-09", "SCORED", "2026-01-07", 1, 1),
                       row("2026-01-12", "SCORED", "2026-01-08", 3, 3)])
    for slug in ("pa", "pb"):
        for a in ("2026-01-02", "2026-01-05", "2026-01-06", "2026-01-08"):
            _decision(st, slug, a, {"plans": "x", "px": "y"})
        _decision(st, slug, "2026-01-07", {"plans": "x", "px": "y" if slug == "pa" else "z"})
    pr, why = scoreboard.paired(st, books["pa"], books["pb"])
    assert list(pr["date"].astype(str)) == ["2026-01-06", "2026-01-07"]
    assert why == {"not both scored": 1, "different decision": 1, "different panels": 1}
    page = scoreboard.render(list(books.values()), st, late={}, today=__import__("datetime").date(2026, 1, 12),
                             private=True)
    assert "| pa | pb | 2 | not both scored 1, different decision 1, different panels 1 | +9 | +9 |" in page


def test_the_public_page_has_no_pairs_and_no_stale_column(tmp_path):
    st = tmp_path / "state"
    books = _pair_books(tmp_path)
    _scores(st, "pa", [])
    _scores(st, "pb", [])
    import datetime as dt
    page = scoreboard.render(list(books.values()), st, late={}, today=dt.date(2026, 1, 12))
    assert "Pairs" not in page and "stale" not in page and "PRIVATE" not in page


@pytest.mark.parametrize("private", [False, True])
def test_both_pages_keep_the_columns_the_daily_page_reads(tmp_path, private):
    st = tmp_path / "state"
    books = _pair_books(tmp_path)
    import datetime as dt
    page = scoreboard.render(list(books.values()), st, late={}, today=dt.date(2026, 1, 12), private=private)
    head = next(ln for ln in page.splitlines() if ln.startswith("| book"))
    cols = [c.strip() for c in head.strip("|").split("|")]
    assert {"book", "started", "scored", "flat", "unmeasured", "late decisions", "P&L total return"} <= set(cols)
    assert ("stale decisions" in cols) == private
