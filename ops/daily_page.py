"""One page a morning for every paper account: official P&L, drawdown, exposure, and what could not be measured.

    python3 -m ops.daily_page            # reads the VM over one ssh call, prints the page
    python3 -m ops.daily_page --json     # the same readings as JSON

WHY (team lead, 2026-11-18: "Runner PR, then report"; 2026-11-19: "P&L and risk by book, one
page"). The desk runs two armed paper accounts (core `cef`, `c4`) and a set of simulated shadow
books, and nothing reads them together. Each book has its own nightly risk report on the VM
(scripts/ops/risk_daily.py), but the question "what did the desk make, how far is each book
from its own stop, and is anything unmeasured" took four files and two logins. This page is
those files side by side, plus the one figure no single report has: the accounts summed.

READ ONLY, AND IT MEASURES NOTHING NEW. It reads, over ONE ssh call to the alias `quantt-vm`
(ops/prod_state.py's rule: the address lives in ~/.ssh/config and nowhere in this
repository), files the VM already writes:
  * `<state>/<book>/eod_equity.csv`: Alpaca's end-of-day equity history, the P&L of record
    (team lead, 2026-10-19), written by the collector;
  * `<state>/<book>/reports/risk/<newest>.json`: that book's risk report, block by block;
  * the shadow runner's `SCOREBOARD_ALL.md` when it exists, else `SCOREBOARD.md` (simulated books;
    every figure there is SIMULATED). The first carries every book; the second, which the public
    site copies, leaves out the books kept off the site (team lead, 2026-11-25).
It makes no broker call, holds no key, and no code path from here sends, changes or cancels
an order (CLAUDE.md: any monitor is read-only). It prints no position list: only equity,
counts, and the risk report's own summary lines, which may name a book's largest holding.

A BOOK THAT TRADES AT IBKR (contract B9; quantt/session/switch.py). From its switch, a book's
`eod_equity.csv` holds the book's capital plus its IBKR twin ledger P&L at the official close, and
the date its source changed is recorded beside it in `eod_equity_sources.json` (the collector,
quantt/collect/collect.py). The equity LEVEL changes on that date, so a to-date figure or a
high-water mark taken across it would mix two bases. When that file exists, the book's section
and its rows in the combined line run over its NEWEST source only, and the page says which
source and from which date; the rows before it are another source's and are not joined. The file
is read like the others, and only when it is there (no MISSING line for a book that never
switched). This module still imports no `quantt` code (its read-only test), so the file's few
fields are checked here.

NO FALLBACKS. A file that cannot be read is UNMEASURED and named, for that book only. The
combined line is printed only over the sessions EVERY account it sums has an official row for,
and says how many; a book whose newest official row is older than another's is named, never
padded with its last value, and an account with no readable history is named as left out of
it. Nothing is carried forward or filled.

THE EVENTS ACCOUNT (2026-11-25, docs/ROADMAP.md 7.2; team lead, "Build now, ship Saturday").
The event sleeves' paper account is a third account (`EOD_ONLY_BOOKS`). Its official history is
the same file, `<state>/events/eod_equity.csv`, written by the same collector step, read here by
the same `eod_rows`. It has no nightly risk report (scripts/ops/risk_daily.py is the core's and
C4's), so its section says so as an UNMEASURED line rather than printing a drawdown judged
against lines nobody has set: its HALVE and KILL levels are the team lead's (ROADMAP 7.4). Until
its collector has written the file, its section reads UNMEASURED and the combined line sums the
other two, naming it as left out. Once it has, the combined line sums all three over the sessions
all of them share, so it restarts on the events account's first official session, and says so
(team lead, 2026-11-25, "All three only"); the core and C4 record before that date is in each
book's own section. Its section also carries the newest verdict its VERIFY printed: the last line
of `/var/log/quantt/events/verify.out.log` shaped `<date> <WORD> events <reason>`, the word as
written. PASS or FAIL today; WATCH once the runner reads a day whose buying-power fit sent under
half its opening notional as WATCH (team lead, 2026-11-25: "so it shows on the morning page").
WATCH is never shown as PASS. Only that one line leaves the VM (`grep | tail` there).

THE LOG MOVED (the release of 2026-11-29; team lead 2026-11-26, "Yes, in Sunday's release").
systemd opens a unit's log as root, so the units' logs left `<state>/<book>/logs`, a directory
the trading user owns, for root's `/var/log/quantt/<book>`, root:quantt 0750
(quantt/sleeves/deploy/install_events_vm.sh, THE LOGS ARE ROOT'S). This page reads the new file only. Until the events VERIFY has run once after the
release that moved it, the file is absent and the verdict is UNMEASURED, naming the path: the old
file is history and is never read in its place (CLAUDE.md, no silent fallbacks). `sudo test` and
`sudo cat` read a 0750 directory as they read the 0700 state directories.

WHAT "COMBINED" MEANS. The sum of the accounts' official equity on each common session, and
its change. The accounts are separate paper accounts with separate limits; there is no
combined risk budget (team lead, 2026-11-18: "No combined budget yet"), so the combined
drawdown is shown for information and judged against nothing.

Each book's HALVE and KILL lines, its gross cap and its severity are read from its own risk
report (which reads them from the book's own files): this module holds no limit of its own
and never writes a literal for one (CLAUDE.md, the frozen spec is the only authority).
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import re
import subprocess
import sys
from pathlib import Path

from ops import prod_state as ps

BOOKS = ("cef", "c4")
EOD_ONLY_BOOKS = ("events",)        # official history only; no risk report (docstring, THE EVENTS ACCOUNT)
# The units' logs, root's since the release of 2026-11-29 (= quantt/deploy/install_vm.py LOG_ROOT; a test pins it).
LOG_ROOT = "/var/log/quantt"
VERIFY_LOG = "verify.out.log"       # the events VERIFY unit's stdout, in LOG_ROOT/<book> (install_events_vm.sh)
# A verdict line as the events VERIFY prints it: `<date> <WORD> <book> <reason>` (quantt/sleeves/run.py).
VERDICT_LINE = re.compile(r"(\d{4}-\d{2}-\d{2}) (PASS|WATCH|FAIL) (\S+) (.*)")
STATE_ROOT = "/home/quantt/quantt_state"
SHADOW_SCOREBOARD = "/home/quantt-shadow/shadow_state/SCOREBOARD.md"
SHADOW_SCOREBOARD_ALL = "/home/quantt-shadow/shadow_state/SCOREBOARD_ALL.md"   # every book; never copied to the site
# The IBKR twin's own aggregate summary (quantt/twin/status.py; team lead 2026-11-25, "No phone"):
# whether its Gateway is logged in, the last send and verify, and the side-by-side tally.
TWIN_STATUS = "/home/quantt/quantt_state/twin/status.json"
EOD_COLUMNS = ("date", "equity", "change_usd", "read_at_utc")
TIMEOUT_S = 20
SOURCES_FILE = "eod_equity_sources.json"    # quantt/session/switch.py SOURCES_FILE (pinned by a test)
SOURCE_TWIN = "ibkr_twin_ledger"            # quantt/session/switch.py SOURCE_TWIN (pinned by a test)
BEGIN, END, MISSING, DONE = "@@BEGIN ", "@@END ", "@@MISSING ", "@@DONE"

# One fixed, read-only script. `sudo cat` only: the state directories are another user's
# (mode 700). A file that is not there prints a MISSING line, never an empty section.
REMOTE_SCRIPT = "\n".join(
    [f"""emit() {{ if sudo test -r "$2"; then echo "{BEGIN}$1"; sudo cat "$2"; echo; echo "{END}$1"; else echo "{MISSING}$1 $2"; fi; }}"""]
    + [f"emit eod_{b} {STATE_ROOT}/{b}/eod_equity.csv" for b in EOD_ONLY_BOOKS]
    # A BOOK THAT TRADES AT IBKR (module docstring): the sources file, only when it is there.
    + [f"if sudo test -r {STATE_ROOT}/{b}/{SOURCES_FILE}; then emit src_{b} {STATE_ROOT}/{b}/{SOURCES_FILE}; fi"
       for b in (*BOOKS, *EOD_ONLY_BOOKS)]
    + [f"""if sudo test -r {LOG_ROOT}/{b}/{VERIFY_LOG}; then echo "{BEGIN}verify_{b}"; sudo cat {LOG_ROOT}/{b}/{VERIFY_LOG} | grep -E '^[0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}} (PASS|WATCH|FAIL) {b} ' | tail -n 1; echo; echo "{END}verify_{b}"; else echo "{MISSING}verify_{b} {LOG_ROOT}/{b}/{VERIFY_LOG}"; fi""" for b in EOD_ONLY_BOOKS]
    + [f"""emit eod_{b} {STATE_ROOT}/{b}/eod_equity.csv
r=$(sudo ls -1 {STATE_ROOT}/{b}/reports/risk 2>/dev/null | grep '\\.json$' | sort | tail -1)
if [ -n "$r" ]; then emit risk_{b} {STATE_ROOT}/{b}/reports/risk/$r; else echo "{MISSING}risk_{b} {STATE_ROOT}/{b}/reports/risk/*.json"; fi"""
       for b in BOOKS]
    + [f"if sudo test -r {SHADOW_SCOREBOARD_ALL}; then emit shadow {SHADOW_SCOREBOARD_ALL}; "
       f"else emit shadow {SHADOW_SCOREBOARD}; fi", f"emit twin {TWIN_STATUS}", f"echo {DONE}", ""])


class PageError(RuntimeError):
    """The VM could not be read at all. Per-file gaps are not errors: they are UNMEASURED."""


def fetch(run=None, alias: str = ps.VM_ALIAS, timeout: float = TIMEOUT_S) -> str:
    """The remote script's raw reply. Refuses under the test network guard unless a fake
    `run` is passed (ssh is a child process, so the guard cannot see it; prod_state.vm)."""
    if run is None:
        from ops import netguard
        if netguard.is_active():
            raise PageError("netguard is active in this process (a test run): no ssh to the VM; pass a fake `run`")
    run = run or subprocess.run
    cmd = ["ssh", "-o", "BatchMode=yes", "-o", f"ConnectTimeout={ps.SSH_CONNECT_TIMEOUT_S}", alias, "sh -s"]
    try:
        r = run(cmd, capture_output=True, text=True, timeout=timeout, input=REMOTE_SCRIPT)
    except subprocess.TimeoutExpired:
        raise PageError(f"ssh {alias} did not finish within {timeout}s") from None
    except OSError as e:
        raise PageError(f"ssh {alias}: {type(e).__name__}: {e}") from None
    if r.returncode == 255:
        raise PageError(f"ssh {alias} failed (exit 255): {ps.scrub(r.stderr)}")
    if DONE not in r.stdout.splitlines():
        raise PageError(f"ssh {alias} exited {r.returncode} and its reply was cut short (no {DONE} line): {ps.scrub(r.stderr)}")
    return r.stdout


def sections(raw: str) -> tuple:
    """({name: text}, {name: path that was missing}) from the remote reply."""
    got, missing, name, buf = {}, {}, None, []
    for line in raw.splitlines():
        if name is None:
            if line.startswith(BEGIN):
                name, buf = line[len(BEGIN):].strip(), []
            elif line.startswith(MISSING):
                n, _, path = line[len(MISSING):].partition(" ")
                missing[n] = path
        elif line == END + name:
            got[name] = "\n".join(buf).strip("\n")
            name = None
        else:
            buf.append(line)
    if name is not None:
        raise PageError(f"the reply's section {name!r} has no end line")
    return got, missing


def eod_rows(text: str, where: str) -> list:
    """[(date, equity, change or None)] in file order, or raise ValueError naming the line.
    The header must be the collector's, and no cell is defaulted: an empty change (the
    first funded row) stays None."""
    rd = csv.DictReader(io.StringIO(text))
    if tuple(rd.fieldnames or ()) != EOD_COLUMNS:
        raise ValueError(f"{where}: header {rd.fieldnames} is not {list(EOD_COLUMNS)}")
    out = []
    for n, r in enumerate(rd, start=2):
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", r["date"] or ""):
            raise ValueError(f"{where} line {n}: date {r['date']!r}")
        try:
            out.append((r["date"], float(r["equity"]), float(r["change_usd"]) if r["change_usd"] not in ("", None) else None))
        except (TypeError, ValueError):
            raise ValueError(f"{where} line {n}: equity {r['equity']!r} or change {r['change_usd']!r} is not a number") from None
    if not out:
        raise ValueError(f"{where}: no rows")
    if [d for d, _, _ in out] != sorted({d for d, _, _ in out}):
        raise ValueError(f"{where}: dates are not strictly increasing")
    return out


def newest_source(text: str, rows: list, where: str) -> tuple:
    """(the rows of the newest source segment, its record) from eod_equity_sources.json's text
    (module docstring, A BOOK THAT TRADES AT IBKR). Raises ValueError naming what is wrong: a
    file that cannot be read is never read as "one source"."""
    try:
        segs = json.loads(text)["segments"]
        seg = segs[-1]
        first, last, label = seg["first"], seg["last"], seg["label"]
    except (ValueError, KeyError, TypeError, IndexError) as e:
        raise ValueError(f"{where}: not a sources record ({type(e).__name__}: {e})") from None
    if not (isinstance(first, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", first)) or not isinstance(label, str) \
            or not (last is None or (isinstance(last, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", last))):
        raise ValueError(f"{where}: the newest segment's first {first!r}, last {last!r} or label is not readable")
    kept = [r for r in rows if r[0] >= first and (last is None or r[0] <= last)]
    if not kept:
        raise ValueError(f"{where}: no official row in the newest source's segment (from {first})")
    rec = {"source": seg.get("source"), "label": label, "first": first, "rows_before_it": len(rows) - len(kept)}
    if seg.get("source") != SOURCE_TWIN:
        return kept, rec
    # THE RECORD AT IBKR STARTS FROM ITS BASE (team lead, 2026-12-02: "restart pnl from ibkr
    # perspective alone", "2 Dec, from zero"). Kept as it was, the segment's first row was the start,
    # so the first IBKR session's own P&L fell out of every to-date figure, and the combined line
    # needed a second IBKR session before it printed anything. Its base is the ledger's value at the
    # close before: the first row's equity less its change (the collector's `_twin_change`), dated on
    # the closed segment's `last` (previous_trading_day(from)). The public site has used the same
    # base since 2026-11-30 (dashboard/export.py `newest_source`). Without the first session's row,
    # its change, or a closed segment before it, the base is not known: raised, never started from a
    # nearer row.
    d0, eq0, ch0 = kept[0]
    if d0 != first:
        raise ValueError(f"{where}: the record at IBKR began {first} and eod_equity.csv has no row for that "
                         f"session, so the record's base is not known")
    if ch0 is None:
        raise ValueError(f"{where}: the first IBKR row ({first}) has no change_usd, so the record's base is "
                         f"not known")
    prev = segs[-2].get("last") if len(segs) >= 2 and isinstance(segs[-2], dict) else None
    if not (isinstance(prev, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", prev) and prev < first):
        raise ValueError(f"{where}: no closed segment ends before {first}, so the session the record's base "
                         f"is dated on is not known")
    rec["base"] = prev
    return [(prev, eq0 - ch0, None)] + kept, rec


def drawdown(equity: list) -> tuple:
    """(high-water mark, its index, drawdown fraction of the last value from it)."""
    hwm = max(equity)
    return hwm, equity.index(hwm), (equity[-1] / hwm - 1.0)


def book_reading(book: str, got: dict, missing: dict, risk_report: bool = True) -> dict:
    """One account's block. Each of its two inputs is read or named as UNMEASURED; an account
    with no risk report built (`risk_report` False: EOD_ONLY_BOOKS) says so in the same list."""
    out = {"book": book, "unmeasured": []}
    key = f"eod_{book}"
    if key in got:
        try:
            rows = eod_rows(got[key], f"{STATE_ROOT}/{book}/eod_equity.csv")
            src = None
            if f"src_{book}" in got:           # A BOOK THAT TRADES AT IBKR: its newest source only
                rows, src = newest_source(got[f"src_{book}"], rows, f"{STATE_ROOT}/{book}/{SOURCES_FILE}")
            eq = [e for _, e, _ in rows]
            hwm, i, dd = drawdown(eq)
            out["official"] = {"first": rows[0][0], "start_equity": eq[0], "last": rows[-1][0], "equity": eq[-1],
                               "day_change": rows[-1][2], "to_date": eq[-1] - eq[0], "sessions": len(rows) - 1,
                               "hwm": hwm, "hwm_date": rows[i][0], "drawdown": dd}
            if src is not None:
                out["official"]["source"] = src
            out["_rows"] = rows
        except ValueError as e:
            out["unmeasured"].append(f"official P&L: {e}")
    else:
        out["unmeasured"].append(f"official P&L: {missing.get(key, key)} could not be read")
    if not risk_report:
        out["unmeasured"].append("risk report: none is built for this account; its drawdown is judged "
                                 "against no HALVE or KILL line until the team lead sets them "
                                 "(docs/ROADMAP.md 7.4)")
        return out
    key = f"risk_{book}"
    if key in got:
        try:
            rep = json.loads(got[key])
            blocks = rep["blocks"]
            out["risk"] = {"asof": rep["asof"], "generated_at": rep["generated_at"], "severity": rep["severity"],
                           "spec_id": rep.get("spec_id"), "act_lines": list(rep.get("act_lines") or []),
                           "status": {k: b["status"] for k, b in blocks.items()},
                           "lines": {k: [str(x).strip() for x in (blocks[k].get("lines") or [])]
                                     for k in ("drawdown", "exposure", "execution") if k in blocks}}
        except (ValueError, KeyError, TypeError, AttributeError) as e:
            out["unmeasured"].append(f"risk report: {STATE_ROOT}/{book}/reports/risk/<newest>.json is not in the "
                                     f"expected form ({type(e).__name__}: {e})")
    else:
        out["unmeasured"].append(f"risk report: {missing.get(key, key)} could not be read")
    return out


def verdict_reading(out: dict, got: dict, missing: dict) -> dict:
    """The newest verdict line of an EOD_ONLY account's VERIFY into `out["verify"]` (date, word,
    reason), or an UNMEASURED line naming why. The word is kept as written: PASS, WATCH or FAIL."""
    book, key = out["book"], f"verify_{out['book']}"
    if key not in got:
        out["unmeasured"].append(f"verify: {missing.get(key, key)} could not be read")
        return out
    line = got[key].strip()
    m = VERDICT_LINE.fullmatch(line)
    if not line:
        out["unmeasured"].append(f"verify: no verdict line in {LOG_ROOT}/{book}/{VERIFY_LOG} yet")
    elif not m or m.group(3) != book:
        out["unmeasured"].append(f"verify: the newest verdict line is not `<date> <WORD> {book} ...`: {line[:120]!r}")
    else:
        out["verify"] = {"date": m.group(1), "word": m.group(2), "reason": m.group(4)}
    return out


def combined(books: list) -> dict:
    """The accounts summed over the sessions every measured account has an official row for."""
    have = [b for b in books if "_rows" in b]
    if len(have) < 2:
        return {"unmeasured": "fewer than two accounts have a readable official history"}
    common = sorted(set.intersection(*[{d for d, _, _ in b["_rows"]} for b in have]))
    if len(common) < 2:
        return {"unmeasured": "the accounts share fewer than two official sessions"}
    by = [{d: e for d, e, _ in b["_rows"]} for b in have]
    eq = [sum(m[d] for m in by) for d in common]
    hwm, i, dd = drawdown(eq)
    behind = [f"{b['book']} (newest official row {b['official']['last']})" for b in have if b["official"]["last"] != max(x["official"]["last"] for x in have)]
    # The account(s) a book that is behind is behind: named, never "the other accounts" (release
    # check of 573a1a4: with cef and c4 both a session behind events, each read as behind the other).
    ahead = [b["book"] for b in have if b["official"]["last"] == max(x["official"]["last"] for x in have)]
    # THE RESTART (team lead, 2026-11-25, "All three only"): the line sums every account over the
    # sessions all of them share, so an EOD_ONLY account whose history begins later moves its start
    # to that account's first session. It is said, with where the earlier record is; never hidden.
    core = [b for b in have if b["book"] in BOOKS]
    late = [b["book"] for b in have if b["book"] not in BOOKS]
    restart = None
    if core and late:
        core_first = min(set.intersection(*[{d for d, _, _ in b["_rows"]} for b in core]))
        if core_first < common[0]:
            restart = {"on": common[0], "by": late, "before": [b["book"] for b in core], "core_first": core_first}
    return {"books": [b["book"] for b in have], "first": common[0], "last": common[-1], "sessions": len(common) - 1,
            "equity": eq[-1], "day_change": eq[-1] - eq[-2], "to_date": eq[-1] - eq[0], "start_equity": eq[0],
            "hwm": hwm, "hwm_date": common[i], "drawdown": dd, "behind": behind,
            "left_out": [b["book"] for b in books if "_rows" not in b], "ahead": ahead, "restart": restart}


def shadow_table(text: str) -> dict:
    """The scoreboard's own date line and its first table, verbatim rows; nothing recomputed."""
    lines = text.splitlines()
    title = next((ln.strip("# ").strip() for ln in lines if ln.startswith("# ")), None)
    table = []
    for ln in lines:
        if ln.startswith("|"):
            table.append(ln)
        elif table:
            break
    if title is None or len(table) < 3:
        raise ValueError("SCOREBOARD.md has no title line or no table")
    head = [c.strip() for c in table[0].strip("|").split("|")]
    rows = [dict(zip(head, [c.strip() for c in r.strip("|").split("|")])) for r in table[2:]]
    need = {"book", "started", "scored", "flat", "unmeasured", "late decisions", "P&L total return"}
    if not need <= set(head):
        raise ValueError(f"SCOREBOARD.md's table lacks column(s) {sorted(need - set(head))}")
    return {"title": title, "rows": rows}


def build(raw: str) -> dict:
    got, missing = sections(raw)
    books = ([book_reading(b, got, missing) for b in BOOKS]
             + [verdict_reading(book_reading(b, got, missing, risk_report=False), got, missing)
                for b in EOD_ONLY_BOOKS])
    page = {"books": books, "combined": combined(books)}
    if "shadow" in got:
        try:
            page["shadow"] = shadow_table(got["shadow"])
        except ValueError as e:
            page["shadow"] = {"unmeasured": str(e)}
    else:
        page["shadow"] = {"unmeasured": f"{missing.get('shadow', SHADOW_SCOREBOARD)} could not be read"}
    if "twin" in got:
        try:
            page["twin"] = twin_block(json.loads(got["twin"]))
        except (ValueError, KeyError, TypeError, AttributeError) as e:
            page["twin"] = {"unmeasured": f"{TWIN_STATUS} is not in the expected form ({type(e).__name__}: {e})"}
    else:
        page["twin"] = {"unmeasured": f"{missing.get('twin', TWIN_STATUS)} could not be read (the twin has not run here)"}
    for b in books:
        b.pop("_rows", None)
    return page


def twin_block(s: dict) -> dict:
    """The twin's status.json as the page shows it: the Gateway first, because a logged-out Gateway
    misses the next session and nothing else says so (no alert leaves the VM)."""
    g = s.get("gateway") or {}
    fw = s.get("firewall") or {}
    return {"logged_in": g.get("logged_in"), "gateway_at": g.get("at"), "gateway_why": g.get("why"),
            "firewall": fw.get("in_force"), "firewall_detail": fw.get("detail", "no record"),
            "last_send": s.get("last_session_send"), "last_verify": s.get("last_verify"), "tally": s.get("tally") or {}}


def _usd(x) -> str:
    return "UNMEASURED" if x is None else f"{x:+,.2f}"


def render(page: dict) -> str:
    out = ["# Desk page: every paper account", "",
           "Official figures are each account's P&L of record, gross: Alpaca's end-of-day history, or, for a book "
           "that trades at IBKR, the twin ledger's value at the official close, counted from zero at its switch "
           "(each book's section says which). Read only; nothing here touches an order. Shadow books are SIMULATED.", ""]
    c = page["combined"]
    out.append("## Combined")
    if "unmeasured" in c:
        out.append(f"- UNMEASURED: {c['unmeasured']}")
    else:
        every = "both" if len(c["books"]) == 2 else f"all {len(c['books'])}"
        out.append(f"- Accounts {' + '.join(c['books'])}, over the {c['sessions']} session(s) {every} have an official row for "
                   f"({c['first']} to {c['last']}): equity ${c['equity']:,.2f}, last session {_usd(c['day_change'])}, "
                   f"to date {_usd(c['to_date'])} on ${c['start_equity']:,.2f}")
        out.append(f"- Drawdown {c['drawdown']:.2%} from the high-water mark ${c['hwm']:,.2f} ({c['hwm_date']}); for information: "
                   "there is no combined risk budget (team lead, 2026-11-18)")
        r = c["restart"]
        if r:
            whose = (f"the {r['by'][0]} account's official history begins" if len(r["by"]) == 1 else
                     f"the {' and '.join(r['by'])} accounts' official histories begin")
            out.append(f"- The combined line restarts on {r['on']}, when {whose}: "
                       f"it sums every account over the sessions all of them share (team lead, 2026-11-25). The "
                       f"{' + '.join(r['before'])} record before that date is in each book's own section.")
        for b in c["behind"]:
            out.append(f"- NOTE: {b} is behind the other account; the combined line stops at the last session both have"
                       if len(c["books"]) == 2 else
                       f"- NOTE: {b} is behind {' and '.join(c['ahead'])}; the combined line stops at the last session all have")
        for b in c["left_out"]:
            out.append(f"- NOTE: {b} has no readable official history (its section says why); the combined line leaves it out")
    for b in page["books"]:
        out += ["", f"## {b['book']}"]
        o = b.get("official")
        if o:
            out.append(f"- Official: equity ${o['equity']:,.2f} at the {o['last']} close, that session {_usd(o['day_change'])}, "
                       f"to date {_usd(o['to_date'])} over {o['sessions']} session(s) since {o['first']}")
            out.append(f"- Drawdown {o['drawdown']:.2%} from the high-water mark ${o['hwm']:,.2f} ({o['hwm_date']})")
            if o.get("source"):
                src = o["source"]
                base = (f", counted from zero on a base of the ledger's value at the {src['base']} close "
                        f"(team lead, 2026-12-02)" if src.get("base") else "")
                out.append(f"- Source since {src['first']}: {src['label']}{base}; the {src['rows_before_it']} earlier "
                           f"row(s) are another source's and are not joined (eod_equity_sources.json)")
        v = b.get("verify")
        if v:
            out.append(f"- Last VERIFY {v['date']}: **{v['word']}** ({v['reason'][:160]})")
        r = b.get("risk")
        if r:
            out.append(f"- Risk report as-of {r['asof']} (written {r['generated_at']}, spec {r['spec_id']}): severity **{r['severity']}**")
            for ln in r["act_lines"]:
                out.append(f"- **ACT**: {ln}")
            for k in ("drawdown", "exposure", "execution"):
                for ln in r["lines"].get(k, [])[:2]:
                    out.append(f"  - {k}: {ln}")
            unm = sorted(k for k, s in r["status"].items() if s == "UNMEASURED")
            if unm:
                out.append(f"- Blocks the risk report could not measure: {', '.join(unm)} (its own file says why)")
            if o and r["asof"] != o["last"]:
                out.append(f"- NOTE: the risk report is as-of {r['asof']} and the newest official row is {o['last']}")
        for u in b["unmeasured"]:
            out.append(f"- UNMEASURED: {u}")
    s = page["shadow"]
    out += ["", "## Shadow books (simulated)"]
    if "unmeasured" in s:
        out.append(f"- UNMEASURED: {s['unmeasured']}")
    else:
        out.append(f"- {s['title']}: {len(s['rows'])} book(s)")
        out += ["", "| book | started | scored | flat | unmeasured | late | simulated P&L (total return) |", "|---|---|---:|---:|---:|---:|---:|"]
        for r in s["rows"]:
            out.append(f"| {r['book']} | {r['started']} | {r['scored']} | {r['flat']} | {r['unmeasured']} | "
                       f"{r['late decisions']} | {r['P&L total return']} |")
    t = page.get("twin") or {"unmeasured": "not read"}
    out += ["", "## IBKR twin (paper; MOC; side by side with the Alpaca books)"]
    if "unmeasured" in t:
        out.append(f"- UNMEASURED: {t['unmeasured']}")
    else:
        out.append(f"- Gateway: **{'LOGGED IN' if t['logged_in'] else 'LOGGED OUT'}** at {t['gateway_at']}"
                   + ("" if t["logged_in"] else f" ({t['gateway_why']}): the next twin send is missed until someone "
                      "logs in (docs/RUNBOOK.md section 9)"))
        out.append(f"- Port filter: **{ {True: 'IN FORCE', False: 'NOT IN FORCE'}.get(t.get('firewall'), 'UNMEASURED') }** "
                   f"({t.get('firewall_detail')})")
        ls, lv = t.get("last_send") or {}, t.get("last_verify") or {}
        if ls:
            out.append(f"- Last session send: {ls.get('session_date')} {ls.get('exit')}, {ls.get('orders')} order(s)"
                       + (f", refused by {', '.join(ls['refusals'])}" if ls.get("refusals") else ""))
        else:
            out.append("- Last session send: none recorded")
        if lv:
            out.append(f"- Last verify: {lv.get('session_date')} {'PASS' if lv.get('ok') else 'FAIL'}: {lv.get('reason')}")
        # `quantt.twin.status.update` stamps every section with "at", the tally included; it is not a book
        # (release check of 2ad5fa9: the VM's first tally, 2026-11-27).
        for b, x in t["tally"].items():
            if b == "at":
                continue
            if not isinstance(x, dict):
                out.append(f"- {b}: UNMEASURED (the tally entry is {type(x).__name__}, not a record)")
                continue
            out.append(f"- {b}: {x.get('sessions')} session(s), both traded {x.get('both_traded')}; filled in full twin "
                       f"{x.get('twin_full')}/{x.get('twin_orders')}, Alpaca {x.get('alpaca_full')}/{x.get('alpaca_orders')}; "
                       f"fill vs close twin {x.get('twin_bp')}bp, Alpaca {x.get('alpaca_bp')}bp; reconciled "
                       f"{x.get('reconciled')}; double sends {x.get('double_sends')}; refused shorts {x.get('refused_shorts')}")
    return "\n".join(out) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    try:
        page = build(fetch())
    except PageError as e:
        print(f"UNMEASURED: the VM could not be read: {e}", file=sys.stderr)
        return 3
    print(json.dumps(page, indent=1) if a.json else render(page), end="" if not a.json else "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
