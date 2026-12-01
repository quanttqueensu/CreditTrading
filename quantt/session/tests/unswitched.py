"""The released settings files with ONLY the `broker` key removed (quantt/session/switch.py).

WHY. The no-op proofs and fixtures written while the switch was dormant read the RELEASED settings
files as their "key absent" case. The team lead switched every book on 2026-11-30 ("Tue 1 Dec";
RUNBOOK 8.16), so the released files now carry the key. Those tests still prove the same thing,
that a file WITHOUT the key runs exactly as before, on exactly the released content less that one
key: this gives them that content, and points every reader at it (the core runner's
`BOOKS[name].book_path`, the switch module's `BOOK_FILES`, which verify and the collector read).
"""
from __future__ import annotations

import dataclasses
import json
from pathlib import Path

from quantt.session import run as rn
from quantt.session import switch as sw


def released_without_key(book: str) -> dict:
    doc = json.loads(Path(sw.BOOK_FILES[book]).read_text())
    doc.pop(sw.KEY, None)
    return doc


def unswitched(monkeypatch, tmp: Path) -> dict:
    """{book: path of its released settings less `broker`}, every reader pointed there for this test."""
    d = Path(tmp) / "unswitched_settings"
    d.mkdir(parents=True, exist_ok=True)
    out = {}
    for book in sw.BOOKS:
        doc = released_without_key(book)
        p = d / Path(sw.BOOK_FILES[book]).name
        p.write_text(json.dumps(doc, indent=1))
        out[book] = p
    for book, p in out.items():
        monkeypatch.setitem(sw.BOOK_FILES, book, p)
        if book in rn.BOOKS:
            monkeypatch.setitem(rn.BOOKS, book, dataclasses.replace(rn.BOOKS[book], book_path=p))
    from quantt.sleeves import run as sr
    monkeypatch.setattr(sr, "BOOK_PATH", out["events"])
    return out
