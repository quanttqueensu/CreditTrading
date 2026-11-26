"""The one public read of the IBKR twin's ledger: `ledger_view(state_dir)`. OWNED BY THE TWIN BUILD.

    from quantt.twin import ledger_view
    ledger_view(state_dir) -> {slug: {"shares": {symbol: int}, "cash": float}}

WHY THIS FILE IS HERE, AND WHOSE IT IS. The per-book switch to IBKR (contract B9,
results/ops/IBKR_PAPER_MOVE_2026-11-25.md §5 and §7 step 11, on branch ibkr-paper-plan-20261125)
reads a switched book's holdings and cash from the twin's ledger through this function and
nothing else (quantt/session/switch.py). The twin itself (`quantt/twin/`, contract B2, built on
branch `ibkr-twin-build`) owns the ledger, its file and this function. Until that build lands,
this is a MINIMAL stand-in with exactly the agreed signature and contract, so the switch can be
built and tested against it; when the twin build merges, its own `view.py` replaces this file
and nothing that calls `ledger_view` changes.

THE CONTRACT
  * `state_dir` is the twin's state directory (QUANTT_TWIN_STATE_DIR; no default anywhere).
  * The file is `<state_dir>/ledger.json` in `quantt/sleeves/ledger.py`'s format:
        {"version": 1, "session": ..., "sleeves": {slug: {"shares": {...}, "cash": ..., ...}}}
  * The slugs are spelled exactly: "cef", "c4", and "events/<sleeve-slug>" for each events
    sleeve (the twin build also keeps "legacy", the account's positions at its epoch).
  * `cash` starts at zero for every slug and moves by -(shares booked x price), so a slug's P&L
    at any marks is cash + sum(shares x marks) (`ledger.pnl`).
  * Zero-share rows are left out of `shares`; every other count is a whole number.
  * It RAISES, naming what is missing or wrong, when the file is absent, unreadable, not a
    version-1 ledger, or a slug has no shares table, a non-whole share count or no finite cash.
    A book switched to IBKR must never size from an empty answer to an unreadable file
    (CLAUDE.md: no silent fallbacks).
It reads; it never writes.
"""
from __future__ import annotations

import json
import math
from pathlib import Path


def ledger_view(state_dir) -> dict:
    """{slug: {"shares": {symbol: int}, "cash": float}} from `<state_dir>/ledger.json` (module
    docstring). Raises FileNotFoundError for a missing file, `ledger.LedgerError` for a bad one."""
    from quantt.sleeves import ledger as led
    p = Path(state_dir) / "ledger.json"
    if not p.is_file():
        raise FileNotFoundError(f"{p} is missing: the twin has no ledger to read")
    try:
        d = json.loads(p.read_text())
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as e:
        raise led.LedgerError(f"{p} could not be read: {type(e).__name__}: {e}") from None
    if not isinstance(d, dict) or d.get("version") != 1 or not isinstance(d.get("sleeves"), dict):
        raise led.LedgerError(f"{p} is not a version-1 ledger (no version 1 or no sleeves table)")
    out = {}
    for slug, r in sorted(d["sleeves"].items()):
        sh = r.get("shares") if isinstance(r, dict) else None
        if not isinstance(sh, dict):
            raise led.LedgerError(f"{p}: slug {slug!r} has no shares table")
        bad = sorted(s for s, q in sh.items() if type(q) is not int)
        if bad:
            raise led.LedgerError(f"{p}: slug {slug!r} holds non-whole shares in {bad}")
        cash = r.get("cash")
        if isinstance(cash, bool) or not isinstance(cash, (int, float)) or not math.isfinite(cash):
            raise led.LedgerError(f"{p}: slug {slug!r} has no finite cash figure ({cash!r})")
        out[slug] = {"shares": {s: q for s, q in sorted(sh.items()) if q}, "cash": float(cash)}
    return out
