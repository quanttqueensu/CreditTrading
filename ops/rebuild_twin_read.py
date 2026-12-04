"""One-off: rebuild the IBKR twin's read for a session whose read was never saved, so the twin's own verify books it.

Runs ON THE VM as `quantt`, with the twin's code at its release tag and the twin verify unit's
environment (plus its own client id), over stdin, so nothing is installed:

    ssh quantt-vm 'sudo -n -u quantt sh -c "set -a; . /run/quantt-twin/ibkr.env; set +a; \\
        cd /home/quantt/prod/quantt-twin && env HOME=/home/quantt PYTHONPATH=/home/quantt/prod/quantt-twin \\
        DRY_RUN=1 QUANTT_STATE_DIR=/home/quantt/quantt_state/twin ... QUANTT_IBKR_CLIENT_ID=36 \\
        /home/quantt/venv-twin/bin/python -B -P - --date 2026-12-02 --void PBT [--apply --plan <digest>]"' \\
        < ops/rebuild_twin_read.py
    (then the verify: sudo systemctl start quantt-twin-verify.service; then --annotate)

WHY (team lead 2026-12-02, "Fix tonight, trade if ready"). The verify reads IBKR only on the session
day (`quantt.twin.verify._read_ibkr`), because IBKR returns only the current day's executions. On
2026-12-02 no read was saved: from about 17:00 the Gateway answered nothing ("positions request
timed out"), and after its 18:00 restart IBKR listed two rows for PBT (Permian Basin Royalty Trust's
reorganization into PBT Land and Minerals, Alpaca corporate action e08d3698). On 2026-12-03 IBKR
returned no execution and no completed order for 2026-12-02. So the verify alone can never book that
session, and every book refuses to decide on a ledger that lacks it (quantt/session/switch.py).

WHAT IT BUILDS: the read the verify would have saved, from what is known for certain.
  * positions, open orders and the account: IBKR now, read once. It refuses if IBKR shows any
    execution today (the positions would then hold today's trades) or any open order.
  * executions: one per order the twin placed (its `submitted` line in orders.jsonl gives the client
    and order ids the verify matches on), for the order's full quantity, at the symbol's official
    close of the session (the primary exchange's condition-M print, through the twin's own reader,
    `quantt.twin.market.MarketData.official_closes`). THE BROKER'S FILL PRICES ARE NOT KNOWN: the
    read says so, and that session's fill-vs-close is zero by construction. A symbol with no close
    refuses: nothing is priced on a guess.
  * except the symbols named by --void: an order IBKR's positions show had no effect. PBT: its
    3-share buy filled on the old contract, which IBKR removed overnight; the new PBT is still -119.
  * and it refuses unless, for EVERY symbol, IBKR's positions now (less the corporate-action
    residues, quantt/twin/residues.py) equal the ledger plus these executions: the verify's own
    reconcile, run here first, so a symbol that does not tie out stops it.
--apply writes it as <day>/ibkr_read.json through `verify._save_read` (exclusive: a read already
saved stands), with a `rebuilt` block saying all of the above, and only when the digest is the one
the dry run printed. --annotate, after the verify has booked the day, appends a `repairs` entry to
its verify.json (the original kept as a hard link): the verify's own note calls any saved read
"the read taken on the session day", which this one was not.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import math
import os
import sys
from pathlib import Path

RULING = "team lead 2026-12-02, 'Fix tonight, trade if ready' (PBT's reorganization)"


class RebuildRefused(RuntimeError):
    """The read cannot be rebuilt as asked; the message names why. Nothing was written."""


def rebuild(st: dict, log_rows: list, send_rec: dict, before_tot: dict, pos_rest: dict, closes: dict,
            void: set, day: str) -> dict:
    """The executions and the reconcile, from the day's records, IBKR's positions now (residues out),
    and the official closes. Pure: no read, no write."""
    if st.get("session_date") != day:
        raise RebuildRefused(f"STARTED's session_date is {st.get('session_date')!r}, not {day}")
    if send_rec is None or (send_rec.get("exit") or {}).get("name") != "SENT" or send_rec.get("stopped"):
        raise RebuildRefused(f"the send record is not a finished SENT: {(send_rec or {}).get('exit')}")
    if send_rec.get("rejected"):
        raise RebuildRefused(f"the send rejected {send_rec['rejected']}: not handled here")
    orders = st["orders"]
    sub = {r["order_ref"]: r for r in log_rows if r.get("event") == "submitted"}
    missing = sorted(o["order_ref"] for o in orders if o["order_ref"] not in sub)
    if missing:
        raise RebuildRefused(f"no submitted line for {missing}: their ids are unknown")
    syms = {o["symbol"] for o in orders}
    if not void <= syms:
        raise RebuildRefused(f"--void {sorted(void - syms)} names no order of the session")
    execs, fills, gaps = [], {}, []
    for o in orders:
        if o["symbol"] in void:
            continue
        px = closes.get(o["symbol"])
        if isinstance(px, bool) or not isinstance(px, (int, float)) or not math.isfinite(px) or px <= 0:
            gaps.append(o["symbol"])
            continue
        s = sub[o["order_ref"]]
        if s["symbol"] != o["symbol"] or s["side"] != o["side"] or s["qty"] != o["qty"]:
            raise RebuildRefused(f"{o['order_ref']}: the submitted line {s} is not the order {o}")
        execs.append({"exec_id": f"rebuilt-{o['order_ref']}", "symbol": o["symbol"], "side": o["side"],
                      "qty": o["qty"], "price": px, "time": None, "perm_id": s.get("perm_id") or 0,
                      "order_id": s["order_id"], "client_id": s["client_id"], "order_ref": o["order_ref"],
                      "commission": None, "commission_currency": None})
        fills[o["symbol"]] = fills.get(o["symbol"], 0) + (o["qty"] if o["side"] == "buy" else -o["qty"])
    if gaps:
        raise RebuildRefused(f"no official close for {sorted(gaps)}: nothing is priced on a guess")
    bad = {s: {"ibkr": pos_rest.get(s, 0), "ledger": before_tot.get(s, 0), "executions": fills.get(s, 0)}
           for s in sorted(set(before_tot) | set(pos_rest) | set(fills))
           if pos_rest.get(s, 0) != before_tot.get(s, 0) + fills.get(s, 0)}
    if bad:
        raise RebuildRefused(f"IBKR's positions do not equal the ledger plus the executions for {bad}")
    return {"executions": execs, "fills": {s: q for s, q in sorted(fills.items()) if q},
            "voided": {o["order_ref"]: {"symbol": o["symbol"], "side": o["side"], "qty": o["qty"]}
                       for o in orders if o["symbol"] in void}}


def digest(plan: dict, positions: dict) -> str:
    body = json.dumps({"executions": plan["executions"], "voided": plan["voided"], "positions": positions},
                      sort_keys=True, default=str)
    return hashlib.sha256(body.encode()).hexdigest()[:16]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--date", required=True, type=dt.date.fromisoformat)
    ap.add_argument("--void", action="append", default=[], help="a symbol whose order IBKR shows had no effect")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--plan", help="the digest the dry run printed (required with --apply)")
    ap.add_argument("--annotate", action="store_true", help="after the verify booked the day: record the rebuild")
    a = ap.parse_args(argv)
    from quantt.session import records as rec
    from quantt.sleeves import ledger
    from quantt.twin import residues, run, verify
    from quantt.twin.__main__ import _deps
    from quantt.twin.market import MarketData

    env = dict(os.environ)
    state = Path(env["QUANTT_STATE_DIR"])
    F, day = a.date, a.date.isoformat()
    ddir = state / day
    if a.annotate:
        vpath = ddir / "verify.json"
        v = json.loads(vpath.read_text())
        read = json.loads((ddir / verify.READ_FILE).read_text())
        if not v.get("ledger_applied") or "rebuilt" not in read:
            print(f"REFUSED: verify.json ledger_applied={v.get('ledger_applied')}, rebuilt read={'rebuilt' in read}")
            return 3
        stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        orig = vpath.with_name(f"verify.json.orig-{stamp}")
        os.link(vpath, orig)
        v["repairs"] = list(v.get("repairs") or []) + [{
            "at_utc": stamp, "ruling": RULING, "tool": "ops/rebuild_twin_read.py", "original": orig.name,
            "what": "the IBKR read was REBUILT on " + read["rebuilt"]["built_utc"] + ", not taken on the session "
                    "day (ibkr_read says 'saved (the read taken on the session day)', which is the verify's "
                    "wording for any saved read): positions, open orders and the account read then; one "
                    "execution per placed order at its full quantity, priced at the official close; the "
                    "broker's fill prices are NOT known, so fill vs close is zero by construction; "
                    f"voided: {read['rebuilt']['voided']}"}]
        rec.write_json_atomic(vpath, v)
        print(f"ANNOTATED {vpath}; the original kept as {orig.name}")
        return 0

    if (ddir / verify.READ_FILE).exists():
        print(f"REFUSED: {ddir / verify.READ_FILE} exists: the verify uses the read already saved")
        return 3
    st = json.loads((ddir / "STARTED").read_text())
    log_rows = rec.read_jsonl(ddir / "orders.jsonl")
    # The verify's own rule (verify.py, release check 2): with STARTED, the record of the run that wrote it,
    # never a later backup run's (release check of 4894a5a: a later IDLE backup would refuse a good send).
    send_rec = run.started_send_record(ddir)
    before = json.loads((state / "ledger.json").read_text())
    if st.get("ledger_sha") != run_ledger_sha(before):
        print("REFUSED: ledger.json is not the ledger this session's STARTED was built on")
        return 3
    deps = _deps(env)
    client = deps.ibkr("read")
    client.connect()
    try:
        today = deps.utcnow().astimezone(run.gt.ET).date()
        ex_today = client.executions_today(since=run.midnight_et(today))
        pos = client.positions()
        oo = client.open_orders()
        summ = client.account_summary()
    finally:
        client.disconnect()
    if ex_today:
        print(f"REFUSED: IBKR shows {len(ex_today)} execution(s) today: the positions are not the session's")
        return 3
    if oo:
        print(f"REFUSED: {len(oo)} open order(s) at IBKR")
        return 3
    pos_rest, resid = residues.split(pos, residues.load())
    syms = sorted({o["symbol"] for o in st["orders"]} - set(a.void))
    got = MarketData.from_environment(env).official_closes(syms, F)
    try:
        plan = rebuild(st, log_rows, send_rec, ledger.totals(before), pos_rest, dict(got.prices), set(a.void), day)
    except RebuildRefused as e:
        print(f"REFUSED: {e}" + (f" (the close fetch's gaps: {dict(got.gaps)})" if got.gaps else ""))
        return 3
    d = digest(plan, pos)
    print(f"rebuild {ddir / verify.READ_FILE}")
    print(f"  executions {len(plan['executions'])} (of {len(st['orders'])} orders), symbols filled {len(plan['fills'])}")
    print(f"  voided {plan['voided']}")
    print(f"  residues held apart {resid}; IBKR positions {len(pos)}, reconciled on every other symbol")
    print(f"  plan digest {d}")
    if not a.apply:
        print("DRY RUN: nothing written. Apply with --apply --plan " + d)
        return 0
    if a.plan != d:
        print(f"REFUSED: --plan {a.plan!r} is not this run's digest {d}")
        return 3
    built = dt.datetime.now(dt.timezone.utc).isoformat()
    read = {"read_at": built, "executions": plan["executions"], "positions": pos, "open_orders": oo,
            "account": summ, "rebuilt": {
                "built_utc": built, "ruling": RULING, "tool": "ops/rebuild_twin_read.py", "plan": d,
                "voided": plan["voided"], "prices": "the official close of the session (condition-M print); "
                "the broker's fill prices are NOT known", "why": "no read was saved on the session day"}}
    if not verify._save_read(ddir, read):
        print("REFUSED: another run saved a read meanwhile; that one stands")
        return 3
    print(f"APPLIED: {ddir / verify.READ_FILE} written. Next: run the verify, then --annotate")
    return 0


def run_ledger_sha(led: dict) -> str:
    from quantt.sleeves.run import ledger_sha
    return ledger_sha(led)


if __name__ == "__main__":
    sys.exit(main())
