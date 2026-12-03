"""Corporate-action residues (quantt/twin/residues.py), on fakes: a position IBKR holds that no plan may
trade (2026-12-02: PBT.ESC, the escrow unit of Permian Basin Royalty Trust's reorganization). The send
must neither order it nor refuse on it; the verify must book around it; any other quantity refuses."""
from __future__ import annotations

import json

import pytest

from quantt.twin import config, residues, run, verify
from quantt.twin.tests import fakes as F
from quantt.twin.tests.test_send import armed, world_and_books
from quantt.twin.tests.test_verify import FILLS


def write(p, res):
    p.write_text(json.dumps({"residues": res}))
    return p


def entry(q):
    return {"shares": q, "since": "2026-12-02", "slug": "events/x", "corporate_action": "test CA", "ruling": "test"}


def test_the_shipped_file_records_pbt_esc_at_minus_119():
    res = residues.load(config.REPO / "ops" / "twin" / "residues.json")
    assert res["PBT.ESC"]["shares"] == -119 and res["PBT.ESC"]["slug"] == "events/units_exdate_after"


def test_split_takes_out_a_residue_at_its_exact_quantity_and_refuses_any_other():
    res = {"ESCX": entry(-7)}
    assert residues.split({"AAA": 5, "ESCX": -7}, res) == ({"AAA": 5}, {"ESCX": -7})
    for pos in ({"AAA": 5, "ESCX": -5}, {"AAA": 5}, {"ESCX": 7}):
        with pytest.raises(residues.ResidueError, match="ESCX: IBKR holds"):
            residues.split(pos, res)
    assert residues.split({"AAA": 5}, {}) == ({"AAA": 5}, {})


def test_a_malformed_or_missing_file_raises(tmp_path):
    with pytest.raises(residues.ResidueError):
        residues.load(tmp_path / "absent.json")
    for bad in ({"ESCX": {"shares": 0}}, {"ESCX": dict(entry(-7), shares=True)},
                {"ESCX": dict(entry(-7), shares=-7.0)}, {"ESCX": {k: v for k, v in entry(-7).items() if k != "ruling"}}):
        with pytest.raises(residues.ResidueError):
            residues.load(write(tmp_path / "r.json", bad))


def test_the_send_orders_nothing_for_a_residue_and_does_not_refuse_on_it(tmp_path, _no_residues):
    st, w, mk, d, out = world_and_books(tmp_path, legacy={"OLD": 10})
    w.positions["ESCX"] = -7                      # the corporate action lands after the epoch
    w.unknown_symbols.add("ESCX")                 # and IBKR has no contract a client can resolve
    write(_no_residues, {"ESCX": entry(-7)})
    armed(st)
    assert run.send(d) == 0, out.getvalue()
    assert "ESCX" not in {s for _, s, _ in w.placed}
    rec = run.latest_send_record(st["twin"] / "2026-11-27")
    assert rec["residues"] == {"ESCX": -7} and not rec["refusals"]


def test_the_send_refuses_when_a_residue_is_not_at_its_recorded_quantity(tmp_path, _no_residues):
    st, w, mk, d, out = world_and_books(tmp_path, legacy={"OLD": 10})
    w.positions["ESCX"] = -5
    write(_no_residues, {"ESCX": entry(-7)})
    armed(st)
    assert run.send(d) == run.EXIT_REFUSED
    assert not w.placed
    rec = run.latest_send_record(st["twin"] / "2026-11-27")
    assert [r["gate"] for r in rec["refusals"]] == ["residues"]


def test_the_verify_books_around_a_residue_and_records_it_apart(tmp_path, _no_residues):
    st, w, mk, d, out = world_and_books(tmp_path, legacy={"OLD": 10})
    w.positions["ESCX"] = -7
    w.unknown_symbols.add("ESCX")
    write(_no_residues, {"ESCX": entry(-7)})
    armed(st)
    assert run.send(d) == 0, out.getvalue()
    w.fill_all_at(FILLS, F.et(2026, 11, 27, 12, 59, 50))
    mk.now = F.et(2026, 11, 27, 17, 45, 5)
    assert verify.verify(d) == 0, out.getvalue()
    v = json.loads((st["twin"] / "2026-11-27" / "verify.json").read_text())
    assert v["ledger_applied"] and v["ok"]
    assert v["residues"]["held"] == {"ESCX": -7} and v["residues"]["marked"] is False
    assert "ESCX" not in v["positions_after"]
    assert all("ESCX" not in r["shares"] for r in json.loads((st["twin"] / "ledger.json").read_text())["sleeves"].values())


def test_the_verify_does_not_book_when_a_residue_changed(tmp_path, _no_residues):
    st, w, mk, d, out = world_and_books(tmp_path, legacy={"OLD": 10})
    write(_no_residues, {"ESCX": entry(-7)})
    w.positions["ESCX"] = -7
    armed(st)
    assert run.send(d) == 0, out.getvalue()
    w.fill_all_at(FILLS, F.et(2026, 11, 27, 12, 59, 50))
    w.positions["ESCX"] = -3                      # changed after the send, before the verify
    mk.now = F.et(2026, 11, 27, 17, 45, 5)
    assert verify.verify(d) != 0
    v = json.loads((st["twin"] / "2026-11-27" / "verify.json").read_text())
    assert not v["ledger_applied"] and any("ESCX: IBKR holds" in p for p in v["problems"])
