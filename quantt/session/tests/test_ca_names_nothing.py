"""A corporate-action row with neither a symbol nor a CUSIP is recorded and blocks nothing.

THE RULING (team lead, 2026-11-24, by question prompt): "Record, don't block". Both books'
corporate-action gate (report mode) read BLOCKING on every session only because Alpaca
publishes rows that name nothing. The core's read for the 2026-11-24 session held one,
3d567376, a worthless removal processed 2026-11-23 with its subject symbol missing, no
parties and no CUSIPs; judged as each of the gate's names it was applied to all 13 held funds
(results/ops/HEALTH_CHECK_2026-11-24.md §2). Now such a row is RECORDED, labelled, in the
gate's record (`unresolved`, `names_nothing`) and in data QA (Q7, at level INFO: "Show them
as INFO", it never makes the day a FLAG), and blocks nothing. A row with a CUSIP keeps
today's logic, the CUSIP table included, and a row naming a symbol is unchanged; a row whose
dates cannot be read stays fail-closed. Both books stay in `report`. The reviewer of dcb447f
(2026-11-25) found four more rows labelled and CLEAR under `halt` (a party field absent, a
ticker under an unparsed key, an `isin`, a malformed id): each must block, and is a case below.

The replica's id, type, date and missing field are the health check's; the rest is synthetic
and passes the parser's validators. The rows go through the REAL `AlpacaClient`
corporate-action parser over a fake HTTP session, then `corp_actions.check`. Every test here
that expects "recorded, not blocking" fails on b912a56, which blocked the row for every held
name; the ones that expect a block pin that the rule is narrow. Rows that name a symbol or
carry a CUSIP read exactly as on b912a56: test_rulings_20261124_noop.py.

Hermetic: netguard refuses any socket; the key file holds test constants.
"""
import dataclasses
import datetime as dt
import json

import pytest

from quantt.broker import alpaca as al
from quantt.session import corp_actions as cam
from quantt.tests.test_alpaca_client import KEY_ID, SECRET, FakeResp, FakeSession, route

ASOF, SESSION = dt.date(2026, 11, 23), dt.date(2026, 11, 24)
REPLICA_ID = "3d567376-0000-4000-8000-000000000000"       # the health check's 3d567376, padded
REMOVE = object()                                         # a key left out of the row altogether
HELD = {"AAA": 100, "BBB": -50, "CCC": 70}
UNI = ["AAA", "BBB", "CCC", "DDD"]
CLOSED = [{"id": f"o-{s}", "client_order_id": f"cef-20261110-{s}-1", "symbol": s,
           "side": "buy" if q > 0 else "sell", "status": "filled", "filled_qty": str(abs(q)),
           "submitted_at": "2026-11-10T20:52:00Z"} for s, q in HELD.items()]


def replica(**over):
    """The 2026-11-24 row: a worthless removal, subject symbol missing, no CUSIP."""
    return {"id": REPLICA_ID, "symbol": None, "process_date": "2026-11-23", **over}


def read(tmp_path, feed, mode=cam.REPORT):
    kf = tmp_path / "k.env"                                    # test constants, never config/.env
    kf.write_text(f"ALPACA_CEF_KEY_ID={KEY_ID}\nALPACA_CEF_SECRET_KEY={SECRET}\n")
    client = al.AlpacaClient("cef", kf, sleep=lambda s: None, session=FakeSession(route({
        "/v1/corporate-actions": lambda p: FakeResp(200, {"corporate_actions": feed,
                                                          "next_page_token": None})})))
    return cam.check(client.corporate_actions, CLOSED, HELD, ["AAA", "DDD"], ASOF, SESSION, mode,
                     universe=UNI)


def test_the_2026_11_24_row_is_recorded_labelled_and_blocks_no_held_name(tmp_path):
    rec = read(tmp_path, {"worthless_removals": [replica()]})
    assert rec["status"] == cam.CLEAR and rec["blocking"] == []
    (u,) = rec["unresolved"]
    assert u["id"] == REPLICA_ID and u["blocks"] is False and u["acknowledged"] is False
    assert u["names_nothing"] == al.NAMES_NOTHING and u["missing"] == [{"field": "symbol",
                                                                          "role": "subject"}]
    assert any(line.startswith("  CORPORATE ACTIONS (report): NAMES NOTHING, recorded only: "
                               f"worthless_removal {REPLICA_ID}") for line in cam.lines(rec))
    assert cam.refusal_text(read(tmp_path, {"worthless_removals": [replica()]}, cam.HALT)) is None


@pytest.mark.parametrize("over, why", [
    ({"cusip": "SYNTH0001"}, "a CUSIP on the row: today's logic"),
    ({"symbol": "AAA"}, "a held fund named: unchanged"),
    ({"symbol": " "}, "a value in the party field, not a ticker: something was sent"),
    ({"process_date": "2026-11-31"}, "its date cannot be read: fail-closed, as before"),
    # The reviewer of dcb447f (2026-11-25, item 1; probe ca_edges.py): each of these read
    # names_nothing and CLEAR under halt.
    ({"symbol": REMOVE}, "1a: the party field ABSENT is a row that does not say, not 'nothing'"),
    ({"underlying_symbol": "AAA"}, "1b: a ticker under a key the reader does not parse"),
    ({"isin": "US0000000000"}, "1c: an ISIN names a security"),
    ({"name": "AAA Fund"}, "an issuer or security name names one too"),
    ({"id": ""}, "1d: an unusable id stays as before, keyed by its content"),
])
def test_the_rule_is_narrow_anything_with_an_identifier_or_an_unreadable_date_blocks(
        tmp_path, over, why):
    row = {k: v for k, v in replica(**over).items() if v is not REMOVE}
    rec = read(tmp_path, {"worthless_removals": [row]})
    assert rec["status"] == cam.BLOCKING, why
    assert not any(u.get("names_nothing") for u in rec.get("unresolved", [])), why
    halted = read(tmp_path, {"worthless_removals": [row]}, cam.HALT)
    assert cam.refusal_text(halted) is not None, why                    # halt refuses it


def test_a_merger_with_both_parties_null_and_no_cusip_names_nothing(tmp_path):
    """Both party fields present and null, no CUSIP, no other identifier: nothing on it,
    so recorded and not blocking (the reviewer's probe read it so too, as ruled)."""
    row = {"id": "m-1", "acquiree_symbol": None, "acquirer_symbol": None, "acquiree_rate": 1,
           "acquirer_rate": 1, "effective_date": "2026-11-24", "process_date": "2026-11-24"}
    rec = read(tmp_path, {"stock_mergers": [row]}, cam.HALT)
    assert rec["status"] == cam.CLEAR and rec["unresolved"][0]["names_nothing"]
    assert cam.refusal_text(rec) is None


def test_a_merger_naming_its_acquirer_is_judged_as_before(tmp_path):
    row = {"id": "sm-1", "acquiree_symbol": None, "acquirer_symbol": "ZZZZ", "acquiree_rate": 1,
           "acquirer_rate": 1, "effective_date": "2026-11-24", "process_date": "2026-11-24"}
    rec = read(tmp_path, {"stock_mergers": [row]})
    assert rec["status"] == cam.BLOCKING and {b["symbol"] for b in rec["blocking"]} == {
        "AAA", "BBB", "CCC", "DDD"}
    assert "names_nothing" not in rec["unresolved"][0]


def test_a_reorganization_with_no_identifier_anywhere_names_nothing_but_a_leg_cusip_keeps_it(
        tmp_path):
    bare = {"id": "ro-1", "symbol": None, "effective_date": "2026-11-23",
            "process_date": "2026-11-23", "stock_movements": [{"symbol": None, "cusip": None}]}
    rec = read(tmp_path, {"reorganizations": [bare]})
    assert rec["status"] == cam.CLEAR and rec["unresolved"][0]["names_nothing"]
    leg = {**bare, "id": "ro-2", "stock_movements": [{"symbol": None, "cusip": "SYNTH0009"}]}
    assert read(tmp_path, {"reorganizations": [leg]})["status"] == cam.BLOCKING


def test_report_mode_still_records_the_row_and_the_record_says_why(tmp_path):
    """Recorded, not dropped: the row keeps its id, dates and missing field in the record
    (and in plan.json, which data QA reads), so a person can still find it."""
    rec = read(tmp_path, {"worthless_removals": [replica(), replica(id="second-nameless")]})
    assert {u["id"] for u in rec["unresolved"]} == {REPLICA_ID, "second-nameless"}
    assert all(u["process_date"] == dt.date(2026, 11, 23) and not u["blocks"]
               for u in rec["unresolved"])
    assert {e["id"] for e in rec["events"]} == {REPLICA_ID, "second-nameless"}


def _q7(tmp_path, feed):
    from scripts.ops import data_qa as q
    rec = read(tmp_path, feed)
    plan = {"asof": ASOF.isoformat(), "targets": {"AAA": {}}, "orders": [],
            "corporate_actions": json.loads(json.dumps(rec, default=str))}   # as plan.json holds it
    return q, q.q7_corporate_actions(plan, "plan.json")


def test_data_qa_lists_the_row_labelled_as_info_and_the_day_is_not_a_flag(tmp_path):
    """Team lead 2026-11-24, "Show them as INFO": the row is listed and labelled, and the
    check and the day's status do not read FLAG for it."""
    q, (status, flags, why) = _q7(tmp_path, {"worthless_removals": [replica()]})
    assert status == q.INFO and len(flags) == 1 and flags[0].level == q.INFO
    assert "it names no security (no symbol, no CUSIP): recorded, it blocks nothing" in flags[0].rule
    assert flags[0].evidence["names_nothing"] == al.NAMES_NOTHING
    assert flags[0].evidence["blocks"] is False
    assert q.overall({"Q1": {"status": q.OK}, "Q7": {"status": status}}) == q.OK
    md = q.render_md({"book": "cef", "asof": ASOF.isoformat(), "generated_at": "x",
                      "expected_day": ASOF.isoformat(), "status": q.OK,
                      "checks": {"Q7": {"status": status, "why": None, "n_flags": 1, "n_held": 0,
                                        "flags": [dataclasses.asdict(flags[0])]}}})
    assert "INFO (listed only; not a FLAG)" in md


def test_a_names_nothing_row_beside_a_blocking_one_leaves_q7_a_flag(tmp_path):
    q, (status, flags, why) = _q7(tmp_path, {"worthless_removals": [
        replica(), replica(id="held-one", symbol="AAA")]})
    assert status == q.FLAG
    assert sorted(f.level for f in flags) == [q.FLAG, q.INFO]          # the block, then the row
