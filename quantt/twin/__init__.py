"""The IBKR twin (contract B2, branch `ibkr-twin-build`). OWNED BY THE TWIN BUILD.

Only its public read is here, `ledger_view` (`view.py`), as a stand-in so the per-book switch
(quantt/session/switch.py, contract B9) can be built and tested before the twin lands. The twin
build's own package replaces this file and `view.py`; nothing else of the twin is in this tree,
and nothing here can reach a broker.
"""
from __future__ import annotations

from quantt.twin.view import ledger_view

__all__ = ["ledger_view"]
