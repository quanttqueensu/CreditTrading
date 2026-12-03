"""Corporate-action residues: positions IBKR holds that no plan may trade and the ledger does not hold.

WHY (team lead 2026-12-02, "Fix tonight, trade if ready"). On 2026-12-02 IBKR paper processed the
reorganization of Permian Basin Royalty Trust (Alpaca corporate action e08d3698, effective
2026-12-01): each unit became one share of PBT Land and Minerals (same ticker, PBT) and one escrow
unit, PBT.ESC (IBKR conId 951657469). The events sleeve units_exdate_after was short 119 units, so
the account holds PBT.ESC -119. IBKR has no contract a client can resolve for it
(`reqContractDetails` finds none), so:
  * the ledger cannot hold it: the send trades every slug's holding toward its plan's target, and
    would order 119 PBT.ESC that it cannot resolve;
  * the send's ledger check (`check_against_broker`) and the verify's reconcile compare IBKR's
    positions with the ledger symbol by symbol, and would refuse every session on it.

A residue is recorded in ops/twin/residues.json by a person, from the corporate action's own record,
at the exact quantity IBKR shows. `split` takes it out of IBKR's positions BEFORE anything compares
them with the ledger or orders from them, and refuses unless IBKR holds exactly that quantity: a
residue that changes or vanishes is a new corporate-action event that a person must look at, never
something absorbed. Its value is not marked (an escrow unit has no print): the verify records the
residues beside the P&L, apart from it, and the record says so.

What this does NOT handle (stated, not hidden): two IBKR rows under one ticker (the old and the new
contract, as on the evening of 2026-12-02) still refuse in `quantt.broker.ibkr.IBKRClient.positions`;
IBKR had resolved that by the next morning.
"""
from __future__ import annotations

import json
from pathlib import Path

from quantt.twin import config

RESIDUES_FILE = config.REPO / "ops" / "twin" / "residues.json"
REQUIRED = ("shares", "since", "slug", "corporate_action", "ruling")


class ResidueError(RuntimeError):
    """The residue file is malformed, or IBKR does not hold a residue at its recorded quantity."""


def load(path: Path | None = None) -> dict:
    """{symbol: entry} from the residue file. The file is part of the release: a missing or
    malformed one raises, naming what is wrong (no default: an empty dict would hide a residue)."""
    p = Path(path or RESIDUES_FILE)
    try:
        doc = json.loads(p.read_text())
    except (OSError, json.JSONDecodeError) as e:
        raise ResidueError(f"{p}: {type(e).__name__}: {e}") from None
    res = doc.get("residues") if isinstance(doc, dict) else None
    if not isinstance(res, dict):
        raise ResidueError(f"{p}: 'residues' is {res!r}, not an object")
    for s, r in res.items():
        if not isinstance(s, str) or not s or not isinstance(r, dict):
            raise ResidueError(f"{p}: residue {s!r} is {r!r}")
        missing = [k for k in REQUIRED if k not in r]
        if missing:
            raise ResidueError(f"{p}: residue {s} lacks {missing}")
        q = r["shares"]
        if type(q) is not int or q == 0:
            raise ResidueError(f"{p}: residue {s}: shares is {q!r}, not a non-zero whole number")
    return res


def split(pos: dict, res: dict) -> tuple:
    """(IBKR's positions without the residues, {symbol: shares} of the residues as IBKR holds them).

    Every residue must be held at exactly its recorded quantity. Any other quantity, zero among
    them, raises naming both: the twin neither trades nor books until a person has looked."""
    rest = dict(pos)
    held = {}
    for s, r in sorted(res.items()):
        got = rest.pop(s, 0)
        if got != r["shares"]:
            raise ResidueError(f"corporate-action residue {s}: IBKR holds {got:+d}, {RESIDUES_FILE.name} records "
                               f"{r['shares']:+d} (since {r['since']}; {r['corporate_action'][:120]}): a person "
                               "must look at it before the twin trades or books")
        held[s] = got
    return rest, held
