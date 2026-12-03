"""ops/rebuild_twin_read.py: the pure rebuild of a session's IBKR read. Synthetic records only: these
test the code, never a claim about the account."""
import pytest

from ops import rebuild_twin_read as rb

DAY = "2026-12-02"
ORDERS = [{"order_ref": "twin-20261202-AAA-1", "symbol": "AAA", "side": "buy", "qty": 10},
          {"order_ref": "twin-20261202-BBB-1", "symbol": "BBB", "side": "sell", "qty": 4},
          {"order_ref": "twin-20261202-PBT-1", "symbol": "PBT", "side": "buy", "qty": 3}]


def rows(orders=ORDERS):
    return [{"event": "submitted", "client_id": 31, "order_id": 500 + i, "perm_id": 0, **o} for i, o in enumerate(orders)]


def go(pos=None, closes=None, void=frozenset({"PBT"}), log=None, send=None, st=None):
    return rb.rebuild(st or {"session_date": DAY, "orders": ORDERS}, rows() if log is None else log,
                      send or {"exit": {"name": "SENT"}, "rejected": [], "stopped": None},
                      {"AAA": 5, "BBB": 4, "PBT": -119},
                      {"AAA": 15, "PBT": -119} if pos is None else pos,
                      {"AAA": 20.0, "BBB": 7.5} if closes is None else closes, set(void), DAY)


def test_one_execution_per_order_at_the_close_and_the_voided_order_has_none():
    p = go()
    assert [(e["symbol"], e["qty"], e["price"], e["order_id"]) for e in p["executions"]] == [("AAA", 10, 20.0, 500),
                                                                                            ("BBB", 4, 7.5, 501)]
    assert all(e["commission"] is None for e in p["executions"])
    assert p["fills"] == {"AAA": 10, "BBB": -4} and list(p["voided"]) == ["twin-20261202-PBT-1"]


def test_a_symbol_that_does_not_tie_out_refuses():
    with pytest.raises(rb.RebuildRefused, match="do not equal"):
        go(pos={"AAA": 15, "PBT": -116})          # PBT not voided at IBKR, or the void is wrong
    with pytest.raises(rb.RebuildRefused, match="do not equal"):
        go(void=frozenset(), closes={"AAA": 20.0, "BBB": 7.5, "PBT": 27.0})   # booked while IBKR shows -119


def test_a_missing_close_a_missing_id_or_an_unfinished_send_refuses():
    with pytest.raises(rb.RebuildRefused, match="no official close for \\['BBB'\\]"):
        go(closes={"AAA": 20.0})
    with pytest.raises(rb.RebuildRefused, match="no submitted line"):
        go(log=rows()[:2])
    with pytest.raises(rb.RebuildRefused, match="finished SENT"):
        go(send={"exit": {"name": "SENT"}, "rejected": [], "stopped": "the deadline"})
    with pytest.raises(rb.RebuildRefused, match="names no order"):
        go(void=frozenset({"ZZZ"}))


def test_the_digest_follows_the_executions_and_the_positions():
    assert rb.digest(go(), {"AAA": 15}) == rb.digest(go(), {"AAA": 15})
    assert rb.digest(go(), {"AAA": 15}) != rb.digest(go(), {"AAA": 16})
