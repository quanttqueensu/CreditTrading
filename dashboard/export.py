"""The nightly exporter: the runners' own records in, one snapshot (dashboard/snapshot.py, 0.2) out.

    python3 -m dashboard.export --state-root /home/quantt/quantt_state \\
        --shadow-scoreboard /run/quantt-site/SCOREBOARD.md -o snapshot.json

WHY (team lead, 2026-11-23): the public site shows every active book's live record, and
the page must be built from what the runners have ALREADY recorded, never from a fresh
broker call. A page that could reach the broker could, through a bug, do more than read.

READ ONLY, NO NETWORK. It opens files under the state root and the copied shadow
scoreboard and nothing else. It imports only the standard library and
`dashboard.snapshot`. On the VM its unit runs with PrivateNetwork=yes and the state
directories mounted read-only (dashboard/deploy/install_site_vm.sh), so a bug here cannot
send an order, change a record or reach anything outside the machine.

WHAT EACH BOOK'S RECORDS ARE (read by header name, never by position):
  * core `cef` and `c4` (quantt/session): `eod_equity.csv` is Alpaca's end-of-day equity
    history, the P&L of record (team lead, 2026-10-19). The newest day directory with a
    `reconcile.json` is the last verified session: its verdict, notes, orders, positions
    after the close and the official closing prints, which are reduced to counts and dollar
    exposure here (AGGREGATES ONLY, below). `tca.csv` is fill quality.
    `reports/risk/<date>.json` is the nightly risk report (scripts/ops/risk_daily.py).
  * the event book `events` (quantt/sleeves): the newest day directory with a
    `verify.json`; its strategies at IBKR from the twin's records (`sleeves`).
    Its `eod_equity.csv` is written by the collector's eod_equity step from the release after
    2026-11-25 (quantt-events-collect, docs/ROADMAP.md 7.3) and read by `official` like every
    book's. Until that file exists its official reading is absent and its after-close equity
    readings are its daily record, labelled as such; once it exists the portfolio takes the
    official history (dashboard/tests/test_events_official.py).
  * the shadow books: the shadow runner's SCOREBOARD.md. Every figure there is SIMULATED.
  * a book that trades at IBKR (contract B9, quantt/session/switch.py; team lead 2026-11-30/12-01:
    every paper book from 2026-12-02, and "the site shows IBKR's numbers, not Alpaca's"). Its
    `eod_equity.csv` holds, from the switch, its capital plus its IBKR twin ledger P&L at the
    official close, and `eod_equity_sources.json` beside it dates the change of source. The page
    shows the newest source only, from its first session, on a base row derived from that
    session's own row (`newest_source`); the Alpaca rows before it are the earlier record and are
    never joined to it. Its session is the IBKR twin's verify of the account, `twin/<D>/`, reduced
    to the book's own ledger slugs (`twin_session`), beside the book's own verify, which stands
    down at Alpaca.

NO FALLBACKS (CLAUDE.md). A file that is missing or does not parse becomes
{"UNMEASURED": "<what was tried>"} for that section only. Nothing is carried forward,
zero-filled or taken from another file. Error text is scrubbed of paths and order ids
before it is written, because what the snapshot holds is published.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import os
import re
import sys
import tempfile
from pathlib import Path

from dashboard import metrics as M, snapshot as S

# (state directory name, title on the site, runner kind). The titles are the names the
# team lead approved for the investor deck (2026-11-22).
BOOKS = (("cef", "Fixed Income Book", "session"),
         ("c4", "Equity Cross-Asset Book", "session"),
         ("events", "Event Book", "sleeves"))
DAY_DIR = re.compile(r"^\d{4}-\d{2}-\d{2}$")
OFFICIAL_SOURCE = "Alpaca end-of-day portfolio history, {book}/eod_equity.csv (the P&L of record)"


class Unreadable(Exception):
    """A record could not be read or parsed. Its message is written as UNMEASURED."""


def utc_z(t: dt.datetime) -> str:
    return t.astimezone(dt.timezone.utc).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


def iso_to_z(s: str) -> str:
    """'2026-11-21T08:40:04+00:00' or '...-05:00' -> '2026-11-21T08:40:04Z'. Raises Unreadable."""
    try:
        t = dt.datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError as e:
        raise Unreadable(f"read time {s!r} is not ISO 8601") from e
    if t.tzinfo is None:
        raise Unreadable(f"read time {s!r} carries no time zone")
    return utc_z(t)


def mtime_z(p: Path) -> str:
    return utc_z(dt.datetime.fromtimestamp(p.stat().st_mtime, dt.timezone.utc))


_PATH = re.compile(r"/(?:home|run|srv|tmp|etc|var)/[^\s'\"),;]*")


# A client order id, `<book>-<YYYYMMDD>-<SYMBOL>-<leg>` (quantt/session/decide.py client_order_id).
# WHY (2026-11-23): the event book's first armed send failed with 173 rejections, and its verify
# note lists every rejected id; the note reached the public page through `problems`. The README
# forbids order ids on the site, so they are taken out of any text here, a quoted list of them
# collapses to one phrase, and snapshot.find_private refuses a snapshot that still carries one.
_ORDER_ID = re.compile(r"\b[a-z][a-z0-9_]*-\d{8}-[A-Z][A-Z0-9.]*-\d+\b")
_ORDER_ID_LIST = re.compile(r"\[\s*(?:'<order id>'\s*,?\s*)+\]")


def scrub(text: str) -> str:
    """Paths and order ids out of any text that came from a record or an exception (the page is public)."""
    s = _ORDER_ID.sub("<order id>", _PATH.sub("<path>", str(text)))
    return _ORDER_ID_LIST.sub("(order ids withheld)", s)


def reading(value, source: str, read_at: str, label: str) -> dict:
    return {"value": value, "source": source, "read_at": read_at, "label": label}


def unmeasured(what: str) -> dict:
    return {S.UNMEASURED: scrub(what)}


def absent(why: str) -> dict:
    return {"absent": why}


def _float(x, what: str):
    """A number, None for an empty cell, Unreadable for anything else."""
    if x is None or str(x).strip() == "":
        return None
    try:
        v = float(x)
    except (TypeError, ValueError) as e:
        raise Unreadable(f"{what}: {x!r} is not a number") from e
    if v != v or v in (float("inf"), float("-inf")):
        raise Unreadable(f"{what}: {x!r} is not finite")
    return v


def _required(x, what: str) -> float:
    v = _float(x, what)
    if v is None:
        raise Unreadable(f"{what} is empty")
    return v


def read_csv(p: Path, need: tuple) -> list:
    if not p.is_file():
        raise FileNotFoundError(p)
    with p.open(newline="") as f:
        r = csv.DictReader(f)
        missing = [c for c in need if c not in (r.fieldnames or [])]
        if missing:
            raise Unreadable(f"{p.name} has no column(s) {missing}")
        return list(r)


def read_json(p: Path):
    try:
        return json.loads(p.read_text())
    except json.JSONDecodeError as e:
        raise Unreadable(f"{p.name} is not valid JSON ({e.msg})") from e


def oldest_day_with(book_dir: Path, name: str):
    """The oldest YYYY-MM-DD directory holding `name`, or None."""
    days = sorted(d for d in book_dir.iterdir() if d.is_dir() and DAY_DIR.match(d.name))
    for d in days:
        if (d / name).is_file():
            return d
    return None


def newest_day_with(book_dir: Path, name: str):
    """The newest YYYY-MM-DD directory holding `name` (a plan directory for a session that has
    not happened yet has no reconcile/verify file, so it is skipped, not read)."""
    days = sorted((d for d in book_dir.iterdir() if d.is_dir() and DAY_DIR.match(d.name)), reverse=True)
    for d in days:
        if (d / name).is_file():
            return d
    return None


# ------------------------------------------------------------------ sections --

def official(book: str, book_dir: Path) -> dict:
    p = book_dir / "eod_equity.csv"
    if not p.is_file():
        return absent("no end-of-day equity history is recorded for this account yet")
    try:
        rows = read_csv(p, ("date", "equity", "change_usd", "read_at_utc"))
        out, newest_read = [], None
        for i, r in enumerate(rows, start=2):
            if not DAY_DIR.match(r["date"] or ""):
                raise Unreadable(f"eod_equity.csv line {i}: date {r['date']!r}")
            eq = _float(r["equity"], f"eod_equity.csv line {i} equity")
            if eq is None:
                raise Unreadable(f"eod_equity.csv line {i}: empty equity")
            out.append({"date": r["date"], "equity": eq,
                        "change_usd": _float(r["change_usd"], f"eod_equity.csv line {i} change_usd")})
            if r["read_at_utc"]:
                t = iso_to_z(r["read_at_utc"])
                newest_read = max(newest_read or t, t)
        if not out:
            return absent("eod_equity.csv has no rows yet")
        dates = [r["date"] for r in out]
        if dates != sorted(dates) or len(set(dates)) != len(dates):
            raise Unreadable("eod_equity.csv dates are not strictly increasing")
        source = OFFICIAL_SOURCE.format(book=book)
        # No sources file: the collector writes one only for a book that has switched, so every row is
        # Alpaca's (quantt/collect/collect.py, A BOOK THAT TRADES AT IBKR).
        record = {"record_source": SOURCE_ALPACA, "since": None, "earlier": []}
        if (book_dir / SOURCES_FILE).is_file():      # A BOOK THAT TRADES AT IBKR (newest_source)
            out, source, record = newest_source(book, book_dir / SOURCES_FILE, out)
        try:                        # what the page computes must be computable: a defect is this book's gap,
            M.summary(out)          # never a failed build of the whole site (release-check review, 2026-11-23)
        except ValueError as e:
            raise Unreadable(f"eod_equity.csv: {e}") from e
        return reading({"rows": out, **record}, source, newest_read or mtime_z(p), "broker-confirmed")
    except (Unreadable, OSError) as e:
        return unmeasured(f"{book}/eod_equity.csv: {e}")


# A BOOK THAT TRADES AT IBKR (contract B9; quantt/session/switch.py, which this module does not
# import: it imports only the standard library). From its switch a book's eod_equity.csv holds its
# capital plus its IBKR twin ledger P&L at the official close, and the date the source changed is
# beside it in this file, written by the collector. The equity LEVEL changes on that date, and the
# page's cumulative P&L and drawdown are taken from levels, so across it they would mix two bases.
# The names below are the runners' own, copied (not imported) and pinned against them by
# dashboard/tests/test_export_ibkr.py.
SOURCES_FILE = "eod_equity_sources.json"
SOURCE_TWIN = "ibkr_twin_ledger"          # quantt/session/switch.py SOURCE_TWIN
SOURCE_ALPACA = "alpaca_eod_history"      # quantt/session/switch.py SOURCE_ALPACA
TWIN_DIR = "twin"                         # quantt/twin/config.py STATE_DIR_NAME: <state root>/twin
EVENTS_PREFIX = "events/"                 # quantt/session/switch.py EVENTS_PREFIX


def _segments(path: Path) -> list:
    """The sources file's segments, oldest first, each {source, label, first, last}; Unreadable on
    anything the collector does not write (quantt/session/switch.py read_sources is the full check)."""
    try:
        segs = json.loads(path.read_text())["segments"]
        out = [{"source": s["source"], "label": s["label"], "first": s["first"], "last": s["last"],
                "capital_usd": s.get("capital_usd")} for s in segs]
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        raise Unreadable(f"{SOURCES_FILE}: not a sources record ({type(e).__name__})") from None
    if not out:
        raise Unreadable(f"{SOURCES_FILE}: no segment")
    for i, s in enumerate(out):
        if s["source"] not in (SOURCE_TWIN, SOURCE_ALPACA) or not isinstance(s["label"], str) \
                or not (isinstance(s["first"], str) and DAY_DIR.match(s["first"])) \
                or not (s["last"] is None or (isinstance(s["last"], str) and DAY_DIR.match(s["last"]))):
            raise Unreadable(f"{SOURCES_FILE}: segment {i}'s source, dates or label are not readable")
        if s["last"] is None and i != len(out) - 1:
            raise Unreadable(f"{SOURCES_FILE}: segment {i} is open and is not the newest")
    return out


def newest_source(book: str, path: Path, rows: list) -> tuple:
    """(rows, the source text for the page, the record's description) for a book with a sources file.

    The page shows the book's record from its newest source's first session, and says so; the
    earlier rows are another source's and are never joined to it. A file that cannot be read is
    Unreadable (the book's section is UNMEASURED), never read as one source. The description is
    {"record_source": the segment's source, "since": its first session, or None when the record is
    read from RECORD_START as before, "earlier": the older segments' sources and dates}.

    THE IBKR SEGMENT'S BASE ROW (2026-11-30: with only the segment's rows, the portfolio found no row
    before the record's start and left every switched book out, blank, and for good). A day's P&L
    needs the equity at the close before it. The segment's first row carries the collector's
    `change_usd`, the ledger's value that day less its value at the previous session's close
    (collect.py `_twin_change`), so its equity less its change IS the ledger's value at that close:
    capital plus the twin's slug_pnl there. That row is put first, dated on the session before the
    segment, which the collector wrote as the closed segment's `last` (previous_trading_day(from)),
    with no change of its own. It is a figure of the IBKR record only: the Alpaca row of the same
    date is not read. Without the first session's row, its change, or a closed segment before it,
    the base is not known and the record is Unreadable, never started from a nearer row.

    THE SEGMENT BEFORE ITS FIRST ROW. The collector opens the IBKR segment in the run that first
    tries its first session, and writes the sources file even when that session's row is still a
    gap (the twin verifies at 17:45 New York, after the collector's first slot). Until that row
    lands, the record as it stands is the closed segment's, read exactly as before the switch and
    labelled so; nothing is joined."""
    segs = _segments(path)
    seg, earlier = segs[-1], [{"record_source": s["source"], "first": s["first"], "last": s["last"]}
                              for s in segs[:-1]]

    def within(s):
        return [r for r in rows if r["date"] >= s["first"] and (s["last"] is None or r["date"] <= s["last"])]

    kept = within(seg)
    if seg["source"] == SOURCE_TWIN and not kept and len(segs) > 1 and within(segs[-2]):
        prev = segs[-2]
        return within(prev), (f"{prev['label']}, {book}/eod_equity.csv to {prev['last'] or 'its newest row'} "
                              f"(its record at IBKR begins {seg['first']} and has no row yet)"), \
            {"record_source": prev["source"], "since": None, "earlier": earlier[:-1], "next_from": seg["first"]}
    if not kept:
        raise Unreadable(f"{SOURCES_FILE}: no row in the newest source's segment (from {seg['first']})")
    if seg["source"] != SOURCE_TWIN:
        return kept, (f"{seg['label']}, {book}/eod_equity.csv from {seg['first']} (the P&L of record since "
                      f"its source changed; the {len(rows) - len(kept)} earlier row(s) are another source's "
                      f"and are not joined)"), {"record_source": seg["source"], "since": None, "earlier": earlier}
    first = kept[0]
    if first["date"] != seg["first"]:
        raise Unreadable(f"{SOURCES_FILE}: the record at IBKR began {seg['first']} and eod_equity.csv has no "
                         f"row for that session, so the record's base is not known")
    if first["change_usd"] is None:
        raise Unreadable(f"eod_equity.csv: the first IBKR row ({seg['first']}) has no change_usd, so the "
                         f"record's base is not known")
    if len(segs) < 2 or segs[-2]["last"] is None or segs[-2]["last"] >= seg["first"]:
        raise Unreadable(f"{SOURCES_FILE}: no closed segment ends before {seg['first']}, so the session the "
                         f"record's base is dated on is not known")
    base = {"date": segs[-2]["last"], "equity": first["equity"] - first["change_usd"], "change_usd": None}
    n_earlier = sum(1 for r in rows if r["date"] < seg["first"])
    return [base] + kept, (f"{seg['label']}, {book}/eod_equity.csv from {seg['first']} (the P&L of record "
                           f"since its source changed), on a base of the ledger's value at the close of "
                           f"{base['date']} (the first row's equity less its change); the {n_earlier} earlier "
                           f"row(s) are the Alpaca record and are not joined"), \
        {"record_source": SOURCE_TWIN, "since": seg["first"], "earlier": earlier}


def _verdict(text: str, date: str):
    """'2026-11-20 PASS cef traded 13 order(s), ...' -> ('PASS', 'cef traded 13 order(s), ...')."""
    m = re.match(r"^\s*(\d{4}-\d{2}-\d{2})\s+(PASS|FAIL)\s+(.*)$", str(text), re.S)
    if not m or m.group(1) != date:
        raise Unreadable(f"verdict line does not read '<{date}> PASS|FAIL ...'")
    return m.group(2), m.group(3).strip()


# AGGREGATES ONLY (team lead, 2026-11-23, after the release check found order ids on the page): the
# public site shows no symbol, share count, order line or note text from the trading system. Each
# session is reduced HERE, so the snapshot never holds a per-name figure for any later code to print:
# counts of positions and orders, dollar exposure, the verdict word and how many notes the record
# has. The per-name rows stay on the VM, in the runners' own records (the report rule: "aggregates
# in the repository, rows private"). Error texts below never name a symbol either, because an
# UNMEASURED reading's text is published.

def _positions_summary(holdings: list, equity) -> dict:
    """holdings: (qty, close or None) per name, from the record. Gross and net are measured only when
    every held name has a close: with any name unpriced they are None and n_unpriced says how many,
    because a sum over part of the book would read as the whole book (release-check review,
    2026-11-23: with every close missing, a fully invested book showed 0.00x)."""
    held = [(q, c) for q, c in holdings if q]
    unpriced = sum(1 for _, c in held if c is None)
    gross = None if unpriced else sum(abs(q * c) for q, c in held)
    net = None if unpriced else sum(q * c for q, c in held)
    eq = equity if equity else None
    return {"n": len(held), "n_long": sum(1 for q, _ in held if q > 0), "n_short": sum(1 for q, _ in held if q < 0),
            "n_unpriced": unpriced, "gross_usd": gross, "net_usd": net,
            "gross_x": None if eq is None or gross is None else gross / eq,
            "net_x": None if eq is None or net is None else net / eq}


def _orders_summary(rows: list) -> dict:
    """Counts only: filled in full, partly, or not at all; shares filled over shares ordered."""
    n_full = n_part = n_none = 0
    ordered = filled = 0.0
    for r in rows:
        q = _float(r.get("qty"), "an order's quantity")
        f = _float(r.get("filled_qty"), "an order's filled quantity") or 0.0
        if q is None:
            raise Unreadable("an order has no quantity")
        ordered += abs(q)
        filled += abs(f)
        if abs(f) >= abs(q):
            n_full += 1
        elif f:
            n_part += 1
        else:
            n_none += 1
    return {"n": len(rows), "n_filled": n_full, "n_partial": n_part, "n_unfilled": n_none,
            "fill_rate_shares": (filled / ordered) if ordered else None}


# THE SESSION OF A BOOK THAT TRADES AT IBKR (team lead 2026-12-01, "Yes, same release"). From its
# switch the book's own verify stands down at Alpaca (no holdings, no fills) and its session is the
# IBKR twin's verify of the one account, `<state root>/twin/<D>/` (quantt/twin/verify.py `_verify`),
# which books each fill to a ledger slug: "cef", "c4", "events/<sleeve>". This reader keeps the
# book's own slugs and reduces them to the same aggregates as every other session, inside this
# function: holdings (the slugs' shares before the session, `ledger_before.json`, plus that day's
# `bookings`) priced at the day's official closes; orders as the symbols the book's slugs set out
# to change (STARTED's slug targets less the shares before, as the twin's own score counts them),
# each filled in full, in part or not at all by its bookings; equity as the book's capital plus its
# slugs' `slug_pnl`. The account-wide `positions_after` and `fills_by_symbol` are NOT used: they net
# every book and the legacy holdings together. No symbol, share count or note text leaves here, and
# no error message names a symbol (the page is public). Any field that is missing or of the wrong
# type is Unreadable, and the session reads UNMEASURED naming the file; nothing is defaulted.

def _book_slug(book: str, slug) -> bool:
    """Whether ledger slug `slug` is book `book`'s (quantt/session/switch.py is_book_slug)."""
    if not isinstance(slug, str):
        raise Unreadable("a ledger slug is not text")
    if book in ("cef", "c4"):
        return slug == book
    if book == "events":
        return slug.startswith(EVENTS_PREFIX) and len(slug) > len(EVENTS_PREFIX)
    raise Unreadable(f"book {book!r} has no slug in the IBKR twin's ledger")


def _twin_file(twin_dir: Path, day: str, name: str):
    """`twin/<day>/<name>` parsed; Unreadable naming it when it is absent or not JSON."""
    p = twin_dir / day / name
    if not p.is_file():
        raise Unreadable(f"{TWIN_DIR}/{day}/{name} is not there")
    try:
        return json.loads(p.read_text())
    except json.JSONDecodeError as e:
        raise Unreadable(f"{TWIN_DIR}/{day}/{name} is not valid JSON ({e.msg})") from e


def _shares_by_slug(sleeves, book: str, where: str) -> dict:
    """{slug: {symbol: whole shares}} for the book's slugs of a ledger's `sleeves`. A row without a share
    table, or a holding that is not whole shares, is Unreadable: never read as holding nothing."""
    if not isinstance(sleeves, dict):
        raise Unreadable(f"{where}: no ledger rows")
    out: dict = {}
    for slug, r in sleeves.items():
        if not _book_slug(book, slug):
            continue
        sh = r.get("shares") if isinstance(r, dict) else None
        if not isinstance(sh, dict):
            raise Unreadable(f"{where}: a ledger row of this book has no share table")
        for s, q in sh.items():
            if not isinstance(s, str) or type(q) is not int:
                raise Unreadable(f"{where}: a holding of this book is not a whole number of shares")
        out[slug] = dict(sh)
    return out


def _slug_shares(sleeves, book: str, where: str) -> dict:
    """{symbol: whole shares} summed over the book's slugs of a ledger's `sleeves`."""
    out: dict = {}
    for sh in _shares_by_slug(sleeves, book, where).values():
        for s, q in sh.items():
            out[s] = out.get(s, 0) + q
    return out


def _booked(bookings, book: str, where: str) -> dict:
    """{symbol: shares booked to the book's slugs} from a verify record's `bookings`."""
    if not isinstance(bookings, list):
        raise Unreadable(f"{where}: bookings is not a list")
    out: dict = {}
    for b in bookings:
        if not isinstance(b, dict) or not isinstance(b.get("symbol"), str) or type(b.get("shares")) is not int:
            raise Unreadable(f"{where}: a booking is not a slug, a symbol and whole shares")
        if _book_slug(book, b.get("slug")):
            out[b["symbol"]] = out.get(b["symbol"], 0) + b["shares"]
    return out


def _held_after(twin_dir: Path, day: str, book: str) -> dict:
    """The book's holdings after the twin booked session `day`: its slugs in `ledger_before.json`
    plus that session's bookings."""
    where = f"{TWIN_DIR}/{day}/verify.json"
    v = _twin_file(twin_dir, day, "verify.json")
    before = _twin_file(twin_dir, day, "ledger_before.json")
    held = _slug_shares(before.get("sleeves") if isinstance(before, dict) else None, book,
                        f"{TWIN_DIR}/{day}/ledger_before.json")
    for s, q in _booked(v.get("bookings"), book, where).items():
        held[s] = held.get(s, 0) + q
    return held


def _twin_days(twin_dir: Path, before: str) -> list:
    """The twin's session directories dated before `before`, newest first."""
    return sorted((d.name for d in twin_dir.iterdir() if d.is_dir() and DAY_DIR.match(d.name) and d.name < before),
                  reverse=True)


def _flag(v: dict, key: str, where: str) -> bool:
    if type(v.get(key)) is not bool:
        raise Unreadable(f"{where}: {key} is not true or false")
    return v[key]


def _slug_value(v: dict, book: str, where: str) -> float | None:
    """The sum of the book's slugs in a verify record's `slug_pnl`: None when the record lists none of
    them (they held nothing then), Unreadable when one has no value (a held name had no close)."""
    sp = v.get("slug_pnl")
    if not isinstance(sp, dict):
        raise Unreadable(f"{where}: no slug_pnl")
    mine = [(s, x) for s, x in sorted(sp.items()) if _book_slug(book, s)]
    if not mine:
        return None
    for _, x in mine:
        if isinstance(x, bool) or not isinstance(x, (int, float)) or x != x or abs(x) == float("inf"):
            raise Unreadable(f"{where}: the book's ledger value is not known (a held name had no official close)")
    return sum(float(x) for _, x in mine)


def _capital(book_dir: Path, day: str, book: str) -> float:
    """The capital this session was sized on: the book's own plan.json `broker.capital_usd` (the switch's
    record: the frozen spec's capital for the core and C4, the book file's for events). When the sources
    file's open IBKR segment covers the day, the collector's capital there must be the same number."""
    p = book_dir / day / "plan.json"
    if not p.is_file():
        raise Unreadable(f"{book}/{day}/plan.json is not there, so the capital the session was sized on is "
                         f"not recorded")
    b = read_json(p).get("broker")
    cap = b.get("capital_usd") if isinstance(b, dict) else None
    if isinstance(cap, bool) or not isinstance(cap, (int, float)) or not cap > 0 or abs(cap) == float("inf"):
        raise Unreadable(f"{book}/{day}/plan.json: broker.capital_usd is not a positive number")
    if (book_dir / SOURCES_FILE).is_file():
        seg = _segments(book_dir / SOURCES_FILE)[-1]
        if seg["source"] == SOURCE_TWIN and seg["first"] <= day:
            c2 = seg["capital_usd"]
            if isinstance(c2, bool) or not isinstance(c2, (int, float)) or abs(float(c2) - float(cap)) > 0.005:
                raise Unreadable(f"the capital disagrees: {book}/{day}/plan.json {cap!r}, {SOURCES_FILE} {c2!r}")
    return float(cap)


def _own_verdict(own: dict, own_name: str, day: str) -> tuple:
    """(ok, notes) of the book's own verify, which stands down at Alpaca on a switched session: a FAIL
    there is an Alpaca record of the book (a STARTED, or an order with its prefix) beside the twin's."""
    if own_name == "reconcile.json":
        verdict, _ = _verdict(own.get("verdict", ""), day)
        return verdict == "PASS", 0 if verdict == "PASS" else 1
    ok = _flag(own, "ok", f"{own_name}")
    probs = own.get("problems")
    if not isinstance(probs, list):
        raise Unreadable(f"{own_name}: problems is not a list")
    return ok, len(probs) or (0 if ok else 1)


def twin_session(book: str, book_dir: Path, day_dir: Path, own: dict, own_name: str, twin_dir: Path) -> dict:
    """The session reading of a day the book traded at IBKR (THE SESSION OF A BOOK THAT TRADES AT IBKR).
    PASS only when the twin's verify passed and the book's own stand-down passed."""
    day = day_dir.name
    try:
        own_ok, own_notes = _own_verdict(own, own_name, day)
        where = f"{TWIN_DIR}/{day}/verify.json"
        v = _twin_file(twin_dir, day, "verify.json")
        if not isinstance(v, dict) or v.get("session_date") != day:
            raise Unreadable(f"{where}: session_date is not {day}")
        ok, applied = _flag(v, "ok", where), _flag(v, "ledger_applied", where)
        recorded = v.get("recorded") is True
        if not (applied or recorded):
            raise Unreadable(f"{where}: the twin did not book this session (ledger_applied false), so the book's "
                             f"holdings after it are not known")
        twin_notes = 0
        for k in ("fails", "problems"):
            if k in v:
                if not isinstance(v[k], list):
                    raise Unreadable(f"{where}: {k} is not a list")
                twin_notes += len(v[k])
        twin_notes = twin_notes or (0 if ok else 1)
        # Holdings after the session, and the closes they are priced at.
        if applied:
            held = _held_after(twin_dir, day, book)
            closes = v.get("official_closes")
            close_file = where
        else:                         # no set went: the holdings are those after the newest booked session
            booked = [d for d in _twin_days(twin_dir, day)
                      if (twin_dir / d / "verify.json").is_file()
                      and _twin_file(twin_dir, d, "verify.json").get("ledger_applied") is True]
            if not booked:
                raise Unreadable(f"{where}: no earlier session was booked, so the book's holdings are not known")
            held = _held_after(twin_dir, booked[0], book)
            pr = _twin_file(twin_dir, day, "prints.json")
            closes = pr.get("prices") if isinstance(pr, dict) else None
            close_file = f"{TWIN_DIR}/{day}/prints.json"
        if not isinstance(closes, dict):
            raise Unreadable(f"{close_file}: no official closes")
        # Equity: the capital plus the book's slugs' ledger value at the official close.
        pnl = _slug_value(v, book, where)
        if pnl is None:
            raise Unreadable(f"{where}: slug_pnl has no row of this book")
        equity = _capital(book_dir, day, book) + pnl
        # The change against the newest earlier twin record, as the collector's `_twin_change` takes it
        # against the previous session's: a book absent from it held nothing and had no cash then, and a
        # record that booked nothing leaves the change unknown. This module has no calendar, so a session
        # the twin never recorded at all would make this a two-session change; the page then refuses to
        # join it to the record (build.pending_reading's base check), and the record's own row stands.
        change = None
        prior = [d for d in _twin_days(twin_dir, day) if (twin_dir / d / "verify.json").is_file()]
        if prior:
            pv = _twin_file(twin_dir, prior[0], "verify.json")
            if pv.get("ledger_applied") is True or pv.get("recorded") is True:
                prev = _slug_value(pv, book, f"{TWIN_DIR}/{prior[0]}/verify.json")
                change = pnl - (prev if prev is not None else 0.0)
        # Orders: the symbols the book's slugs set out to change, and what was booked to them.
        n = full = part = none = 0
        wanted_sh = filled_sh = 0
        if _flag(v, "started", where):
            st = _twin_file(twin_dir, day, "STARTED")
            before = _twin_file(twin_dir, day, "ledger_before.json")
            rows = before.get("sleeves") if isinstance(before, dict) else None
            if not isinstance(st, dict) or not isinstance(st.get("slugs"), list) or not isinstance(rows, dict):
                raise Unreadable(f"{TWIN_DIR}/{day}/STARTED or ledger_before.json: no slug targets or ledger rows")
            wanted: dict = {}
            for sp in st["slugs"]:
                if not isinstance(sp, dict) or not _book_slug(book, sp.get("slug")):
                    continue
                tg = sp.get("targets")
                if not isinstance(tg, dict) or any(not isinstance(s, str) or type(q) is not int for s, q in tg.items()):
                    raise Unreadable(f"{TWIN_DIR}/{day}/STARTED: a slug's targets are not whole shares")
                # A slug with no ledger row before the session held nothing then (the twin's own
                # score_twin reads it the same way), so its whole target is what it set out to trade.
                row = rows.get(sp["slug"])
                was = _slug_shares({sp["slug"]: row}, book, f"{TWIN_DIR}/{day}/ledger_before.json") \
                    if row is not None else {}
                for s in set(tg) | set(was):
                    delta = tg.get(s, 0) - was.get(s, 0)
                    if delta:
                        wanted[s] = wanted.get(s, 0) + delta
            got = _booked(v.get("bookings"), book, where)
            for s, w in wanted.items():
                if not w:
                    continue
                b = got.get(s, 0)
                n += 1
                wanted_sh += abs(w)
                filled_sh += min(abs(b), abs(w)) if b * w > 0 else 0
                if b == w:
                    full += 1
                elif b * w > 0:
                    part += 1
                else:
                    none += 1
        holdings = [(float(q), _float(closes.get(s), "a position's close")) for s, q in sorted(held.items())]
        value = {"date": day, "verdict": "PASS" if ok and own_ok else "FAIL", "n_notes": twin_notes + own_notes,
                 "positions": _positions_summary(holdings, equity),
                 "close_basis": "official closing print (primary exchange)",
                 "orders": {"n": n, "n_filled": full, "n_partial": part, "n_unfilled": none,
                            "fill_rate_shares": (filled_sh / wanted_sh) if wanted_sh else None},
                 "equity_snapshot": {"equity": equity, "change_usd": change,
                                     "kind": "capital plus the IBKR twin ledger's value at the official close, "
                                             "read at the twin's verify (the P&L of record once the collector "
                                             "writes it)"},
                 "record_source": SOURCE_TWIN}
        if not isinstance(v.get("read_at"), str):
            raise Unreadable(f"{where}: no read_at")
        return reading(value, f"{TWIN_DIR}/{day}/verify.json (the IBKR twin's verify of the account, this book's "
                              f"ledger slugs only) and {book}/{day}/{own_name} (the book's own verify, which "
                              f"stands down at Alpaca)", iso_to_z(v["read_at"]), "broker-confirmed")
    except (Unreadable, OSError, AttributeError, TypeError, KeyError, ValueError) as e:
        return unmeasured(f"{book}/{day} at IBKR: {e}")


def session_core(book: str, book_dir: Path, twin_dir: Path) -> dict:
    day = newest_day_with(book_dir, "reconcile.json")
    if day is None:
        return absent("no verified session is recorded yet")
    p = day / "reconcile.json"
    try:
        r = read_json(p)
        if r.get("broker") is not None:
            return twin_session(book, book_dir, day, r, "reconcile.json", twin_dir)
        verdict, reason = _verdict(r.get("verdict", ""), day.name)
        # A core FAIL's items are `problems` plus the score's unmeasured items, which verify writes
        # only into the verdict line, as "UNMEASURED <item>" before " | " (quantt/session/verify.py,
        # `fails`). Both are counted, as the event book counts problems and fails.
        n_unmeasured = reason.rsplit(" | ", 1)[0].count("UNMEASURED ") if " | " in reason else 0
        prints = (r.get("auction_prints_d") or {}).get("prices") or {}
        snap = r.get("snapshot") or {}
        equity = _float(snap.get("equity"), "the snapshot's equity")
        holdings = [(_float(q, "a position's quantity"), _float(prints.get(s), "a position's close"))
                    for s, q in (r.get("positions_after") or {}).items()]
        value = {"date": day.name, "verdict": verdict, "n_notes": len(r.get("problems") or []) + n_unmeasured,
                 "positions": _positions_summary(holdings, equity),
                 "close_basis": "official closing print (primary exchange)",
                 "orders": _orders_summary(r.get("orders") or []),
                 "equity_snapshot": None if equity is None else {
                     "equity": equity, "change_usd": _float(snap.get("change_usd"), "the snapshot's change"),
                     "kind": "account snapshot after the close (not the P&L of record)"},
                 "record_source": SOURCE_ALPACA}
        read_at = iso_to_z(r["read_at"]) if r.get("read_at") else mtime_z(p)
        return reading(value, f"{book}/{day.name}/reconcile.json (written by the session's verify)", read_at,
                       "broker-confirmed")
    except (Unreadable, OSError, AttributeError, TypeError) as e:
        return unmeasured(f"{book}/{day.name}/reconcile.json: {e}")


def session_sleeves(book: str, book_dir: Path, twin_dir: Path) -> dict:
    day = newest_day_with(book_dir, "verify.json")
    if day is None:
        return absent("no verified session is recorded yet")
    p = day / "verify.json"
    try:
        r = read_json(p)
        if r.get("session_date") != day.name:
            raise Unreadable(f"session_date {r.get('session_date')!r} is not its directory's date")
        if r.get("broker") is not None:
            return twin_session(book, book_dir, day, r, "verify.json", twin_dir)
        marks = r.get("marks") or {}
        eq = r.get("equity") or {}
        equity = _float(eq.get("equity"), "the account's equity")
        holdings = [(_float(q, "a position's quantity"), _float(marks.get(s), "a position's close"))
                    for s, q in (r.get("positions_after") or {}).items()]
        value = {"date": day.name, "verdict": "PASS" if r.get("ok") else "FAIL",
                 "n_notes": len((r.get("problems") or []) + (r.get("fails") or [])),
                 "positions": _positions_summary(holdings, equity),
                 "close_basis": "daily bar close (consolidated feed)",
                 "orders": _orders_summary(r.get("orders") or []),
                 "equity_snapshot": None if equity is None else {
                     "equity": equity, "change_usd": _float(eq.get("change_usd"), "the account's change"),
                     "kind": "account snapshot at verify (not the P&L of record)"},
                 "record_source": SOURCE_ALPACA}
        read_at = iso_to_z(r["read_at"]) if r.get("read_at") else mtime_z(p)
        return reading(value, f"{book}/{day.name}/verify.json (written by the event book's verify)", read_at,
                       "broker-confirmed")
    except (Unreadable, OSError, AttributeError, TypeError) as e:
        return unmeasured(f"{book}/{day.name}/verify.json: {e}")


def start(book: str, book_dir: Path) -> dict:
    """The first session that sent an order: the oldest day directory holding STARTED, which every
    runner writes before its first order (CLAUDE.md order-path rule 2). WHY (release-check review,
    2026-11-24): C4's account was funded on 29 Sep 2026 and held nothing for 25 sessions, and its
    volatility, Sharpe and Sortino counted those idle sessions. A book's statistics, and its place in
    the portfolio, start here; a dry-run day writes no STARTED and so never starts a book."""
    first = oldest_day_with(book_dir, "STARTED")
    if first is None:
        return absent("no session has sent an order yet")
    return reading({"first_send": first.name}, f"{book}/{first.name}/STARTED (written before a session's first order)",
                   mtime_z(first / "STARTED"), "recorded")


def after_close(book: str, book_dir: Path, kind: str) -> dict:
    """The event book's daily account equity, read by its verify after each close. It has no
    end-of-day collector, so no official history; until it has one, these readings are its daily
    record, labelled as such on the page (team lead, 2026-11-24: the event book "should be included
    automatically" in the portfolio). The core books' daily record is their official history.

    NO SESSION IS SKIPPED (release-check review of 904bd35, 2026-11-24). Each reading's change is
    one session's P&L, so a session left out would vanish from the record and understate it. So:
    from the first send, every session directory must carry a reading, except the newest ones that
    verify has not reached yet (pending, not gaps); and each session's plan must have been decided
    on the previous reading's session (plan.json `asof`), which catches a session whose directory is
    missing altogether, whatever the account's size (release-check review of 455eff4: an equity
    tolerance of 0.1% let a $1,000 session through on a $1M account). Either gap makes the record
    UNMEASURED, never smaller.

    EACH SESSION'S P&L IS THE CHANGE BETWEEN READINGS (release-check review of 0a4852b). Alpaca's
    `change_usd` runs from its official close (`last_equity`), while the readings are taken at verify,
    after the close; summing those changes lost or doubled the drift between each reading and the next
    official close (the reviewer's probe: +$700 shown, +$200 moved). The difference between consecutive
    readings telescopes, so the record's P&L is always the reading-to-reading move of the account. The
    first session's base is Alpaca's close before it (`last_equity`). A deposit would read as P&L here;
    the official end-of-day history, when the book has one, accounts for cash flows."""
    if kind != "sleeves":
        return absent("the official end-of-day history is this book's daily record")
    first = oldest_day_with(book_dir, "STARTED")
    if first is None:
        return absent("no session has sent an order yet")
    days = sorted(d for d in book_dir.iterdir() if d.is_dir() and DAY_DIR.match(d.name))
    span = days[days.index(first):]
    verified = [d for d in span if (d / "verify.json").is_file()]
    if not verified:
        return absent("the first traded session has not been verified yet")
    last_verified = verified[-1]
    try:
        rows, newest = [], None
        for d in span:
            if d > last_verified:
                break                                  # newer sessions verify has not reached: pending
            if not (d / "verify.json").is_file():
                raise Unreadable(f"{d.name}: a traded session has no verify.json")
            r = read_json(d / "verify.json")
            if r.get("session_date") != d.name:
                raise Unreadable(f"{d.name}/verify.json: session_date {r.get('session_date')!r} is not its directory's date")
            eq = r.get("equity") or {}
            equity = _float(eq.get("equity"), f"{d.name} equity")
            last = _float(eq.get("last_equity"), f"{d.name} last equity")
            if equity is None or last is None:
                raise Unreadable(f"{d.name}/verify.json: no account equity")
            if not (d / "plan.json").is_file():
                raise Unreadable(f"{d.name}: a traded session has no plan.json to date it")
            asof = read_json(d / "plan.json").get("asof")
            if not (isinstance(asof, str) and DAY_DIR.match(asof) and asof < d.name):
                raise Unreadable(f"{d.name}/plan.json: asof {asof!r} is not an earlier session")
            if not rows:
                # The base: Alpaca's own equity at the close of the session this plan was decided on.
                rows.append({"date": asof, "equity": last, "change_usd": None})
            elif asof != rows[-1]["date"]:
                raise Unreadable(f"{d.name}: its plan was decided on {asof}, not on the last reading's session "
                                 f"{rows[-1]['date']}, so a session is missing")
            rows.append({"date": d.name, "equity": equity, "change_usd": equity - rows[-1]["equity"]})
            t = iso_to_z(r["read_at"]) if r.get("read_at") else mtime_z(d / "verify.json")
            newest = max(newest or t, t)
        return reading({"rows": rows, "kind": "account equity read by verify after each close (not the end-of-day history)"},
                       f"{book}/<day>/verify.json (account equity after each close)", newest, "broker-confirmed")
    except (Unreadable, OSError, AttributeError, TypeError) as e:
        return unmeasured(f"{book} after-close readings: {e}")


def risk(book: str, book_dir: Path) -> dict:
    d = book_dir / "reports" / "risk"
    files = sorted(d.glob("*.json")) if d.is_dir() else []
    if not files:
        return absent("no nightly risk report is scheduled for this book")
    p = files[-1]
    try:
        r = read_json(p)
        ex = ((r.get("blocks") or {}).get("exposure") or {}).get("data") or {}
        dd = ((r.get("blocks") or {}).get("drawdown") or {}).get("data") or {}
        conc = ex.get("concentration") or {}
        largest = conc.get("largest") or {}
        levels = dd.get("levels") or {}
        value = {"asof": r.get("asof"), "severity": r.get("severity"),
                 "gross": _float(ex.get("gross"), "gross"), "net": _float(ex.get("net"), "net"),
                 "cap": _float(ex.get("cap"), "gross cap"),
                 # the largest position's share of equity, never its name (aggregates only, above)
                 "largest_share": None if not largest else _float(largest.get("share"), "largest share"),
                 "top3_share": _float(conc.get("top3_share"), "top-3 share"),
                 "groups": {str(k): _float(v, f"group {k}") for k, v in (conc.get("group_share") or {}).items()},
                 "halve_drawdown": _float(levels.get("halve"), "halve level"),
                 "kill_drawdown": _float(levels.get("kill"), "kill level")}
        gen = r.get("generated_at")
        return reading(value, f"{book}/reports/risk/{p.name} (nightly risk report, report only)",
                       iso_to_z(gen) if gen else mtime_z(p), "modelled")
    except (Unreadable, OSError, AttributeError, TypeError) as e:
        return unmeasured(f"{book}/reports/risk/{p.name}: {e}")


def execution(book: str, book_dir: Path) -> dict:
    p = book_dir / "tca.csv"
    if not p.is_file():
        return absent("no fill-quality record is kept for this book yet")
    try:
        rows = read_csv(p, ("date", "n_orders", "n_full", "fill_rate_shares", "slip_bp_all"))
        out = [{"date": r["date"], "n_orders": _float(r["n_orders"], "n_orders"),
                "n_full": _float(r["n_full"], "n_full"),
                "fill_rate": _float(r["fill_rate_shares"], "fill rate"),
                "slip_bp": _float(r["slip_bp_all"], "slippage")} for r in rows]
        if any(o["n_orders"] is None or o["n_full"] is None for o in out):
            raise Unreadable("a row has an empty order count")
        return reading({"rows": out, "basis": "fills against the primary exchange's official close, "
                                              "notional-weighted; + is worse"},
                       f"{book}/tca.csv", mtime_z(p), "broker-confirmed")
    except (Unreadable, OSError) as e:
        return unmeasured(f"{book}/tca.csv: {e}")


STRATEGY_TOLERANCE_USD = 0.01     # the strategies' sum against the book's record, per session (rounding only)


def _levels(v: dict, book: str, where: str) -> dict:
    """{slug: ledger value or None} for the book's slugs in a twin verify record's `slug_pnl` (cash plus
    shares at the official close). None is a strategy the twin could not value that session (a held name
    had no official close); anything else that is not a number is Unreadable."""
    sp = v.get("slug_pnl")
    if not isinstance(sp, dict):
        raise Unreadable(f"{where}: no slug_pnl")
    out = {}
    for slug, x in sp.items():
        if not _book_slug(book, slug):
            continue
        if x is not None and (isinstance(x, bool) or not isinstance(x, (int, float)) or x != x
                              or abs(x) == float("inf")):
            raise Unreadable(f"{where}: a ledger value of this book is not a number")
        out[slug] = None if x is None else float(x)
    return out


def _held_by_slug_after(twin_dir: Path, day: str, book: str) -> dict:
    """{slug: {symbol: shares}} held after session `day`: the newest session on or before it that the twin
    BOOKED, its `ledger_before.json` plus its bookings. A session the twin only recorded (nothing sent,
    or not sent) leaves the ledger as it was and writes no ledger_before.json (quantt/twin/verify.py)."""
    for d in [day] + _twin_days(twin_dir, day):
        if not (twin_dir / d / "verify.json").is_file():
            continue
        where = f"{TWIN_DIR}/{d}/verify.json"
        v = _twin_file(twin_dir, d, "verify.json")
        if not _flag(v, "ledger_applied", where):
            continue
        before = _twin_file(twin_dir, d, "ledger_before.json")
        held = _shares_by_slug(before.get("sleeves") if isinstance(before, dict) else None, book,
                               f"{TWIN_DIR}/{d}/ledger_before.json")
        if not isinstance(v.get("bookings"), list):
            raise Unreadable(f"{where}: bookings is not a list")
        for b in v["bookings"]:
            if not isinstance(b, dict) or not isinstance(b.get("symbol"), str) or type(b.get("shares")) is not int:
                raise Unreadable(f"{where}: a booking is not a slug, a symbol and whole shares")
            if _book_slug(book, b.get("slug")):
                h = held.setdefault(b["slug"], {})
                h[b["symbol"]] = h.get(b["symbol"], 0) + b["shares"]
        return held
    raise Unreadable(f"no session the twin booked on or before {day}, so the names held are not known")


def sleeves(book: str, book_dir: Path, kind: str, twin_dir: Path) -> dict:
    """The event book's strategies at IBKR: for every session in the book's record there, each strategy's
    P&L since the record began, its P&L that session, and the names it holds after it. `capital_usd` is
    null: the twin's ledger keeps no capital per strategy.

    WHY (team lead 2026-12-03, "make our site only ibkr pnl"). This read the book's own
    `sleeve_scores.csv`, the Alpaca-era runner's scoring, which stopped on 2026-12-01 when the book moved
    to IBKR, so the page's "capital by strategy" stayed dated 1 Dec. The site shows the record at IBKR
    only; a book whose record there has not begun has no strategy figures, never Alpaca's.

    FROM THE LEDGER'S VALUES, AS THE RECORD IS. A strategy's P&L since the record began is its ledger
    value (`slug_pnl`) on the session less its value at the base session's close (the session before
    the record, the closed segment's `last`): the record's own base (`_record_rows`, collect.py
    `_twin_change`). A strategy the base does not list held nothing and had no cash then, so it starts
    at 0, as in the collector. Summing each session's `slug_day_change` instead (release check of
    3bab8b8, both findings): a session the twin recorded but did not book, or a strategy that began after
    the record, left every later reading UNMEASURED for good. A strategy the twin could not value is
    None on that session only, never 0.

    THE SESSIONS ARE THE RECORD'S, AND THE STRATEGIES ADD UP TO IT. Every row of eod_equity.csv from the
    record's first session is read, each from that session's twin verify; a twin session newer than the
    record's newest row waits for it. On each, the strategies' P&L since the base must equal the record's
    equity less its base row's (the first row's equity less its change): if they disagree the reading
    is UNMEASURED, naming both. The names held are the newest booked session's on or before it
    (`_held_by_slug_after`)."""
    if kind != "sleeves":
        return absent("strategy-level figures are kept for the event book only")
    if not (book_dir / SOURCES_FILE).is_file():
        return absent("the book's record at IBKR has not begun")
    try:
        segs = _segments(book_dir / SOURCES_FILE)
        if segs[-1]["source"] != SOURCE_TWIN:
            return absent("the book's record at IBKR has not begun")
        since = segs[-1]["first"]
        base_day = segs[-2]["last"] if len(segs) > 1 else None
        if not isinstance(base_day, str):
            raise Unreadable(f"{SOURCES_FILE}: no closed segment before the record at IBKR, so its base "
                             "session is not known")
        rec = [r for r in read_csv(book_dir / "eod_equity.csv", ("date", "equity", "change_usd"))
               if r["date"] >= since]
        if not rec:
            return absent(f"the book's record at IBKR has no session yet (from {since})")
        if rec[0]["date"] != since:
            raise Unreadable(f"the record at IBKR began {since} and eod_equity.csv has no row for it")
        def num(row, col):
            x = _float(row[col], f"eod_equity.csv {row['date']} {col}")
            if x is None:
                raise Unreadable(f"eod_equity.csv {row['date']}: {col} is empty")
            return x
        base_eq = num(rec[0], "equity") - num(rec[0], "change_usd")
        base = _levels(_twin_file(twin_dir, base_day, "verify.json"), book, f"{TWIN_DIR}/{base_day}/verify.json")
        if None in base.values():
            raise Unreadable(f"{TWIN_DIR}/{base_day}/verify.json: the base session's ledger value is not known")
        rows, prev, newest = [], base, None
        for r in rec:
            day = r["date"]
            where = f"{TWIN_DIR}/{day}/verify.json"
            v = _twin_file(twin_dir, day, "verify.json")
            lv = _levels(v, book, where)
            held = _held_by_slug_after(twin_dir, day, book)
            for slug, sh in held.items():
                if slug not in lv and any(sh.values()):
                    raise Unreadable(f"{where}: the ledger holds names in {slug} and slug_pnl has no value for it")
            total = 0.0
            for slug in sorted(set(base) | set(lv) | set(prev) | set(held)):
                now, b0, p0 = lv.get(slug, 0.0), base.get(slug, 0.0), prev.get(slug, 0.0)
                pnl = None if now is None else now - b0
                total = None if (pnl is None or total is None) else total + pnl
                rows.append({"slug": slug[len(EVENTS_PREFIX):], "date": day, "pnl": pnl,
                             "day_change": None if (now is None or p0 is None) else now - p0,
                             "n_names": sum(1 for q in held.get(slug, {}).values() if q), "capital_usd": None})
            want = num(r, "equity") - base_eq
            if total is not None and abs(total - want) > STRATEGY_TOLERANCE_USD:
                raise Unreadable(f"{day}: the strategies' P&L since {since} adds up to {total:.2f} and the "
                                 f"book's record says {want:.2f}")
            prev = lv
            t = iso_to_z(v["read_at"]) if isinstance(v.get("read_at"), str) else mtime_z(twin_dir / day / "verify.json")
            newest = max(newest or t, t)
        return reading({"rows": rows, "since": since,
                        "basis": "the IBKR twin's ledger at the primary exchange's official close"},
                       f"{TWIN_DIR}/<day>/verify.json slug_pnl, less the base session {base_day}'s, and the "
                       f"ledger's holdings, for every session of the record from {since}",
                       newest, "broker-confirmed")
    except (Unreadable, OSError, AttributeError, TypeError, ValueError) as e:
        return unmeasured(f"{book} strategies at IBKR: {e}")


def _num_cell(s: str):
    s = s.strip()
    if s in ("none", ""):
        return None
    return _float(s.replace(",", "").replace("%", "").replace("+", ""), f"scoreboard cell {s!r}")


def shadow(p: Path | None) -> dict:
    if p is None:
        return absent("no shadow scoreboard was given")
    if not p.is_file():
        return unmeasured(f"shadow scoreboard {p.name} not found")
    try:
        text = p.read_text()
        m = re.search(r"^# Shadow scoreboard\s+\S+\s+(\d{4}-\d{2}-\d{2})", text, re.M)
        if not m:
            raise Unreadable("no '# Shadow scoreboard - <date>' heading")
        lines = [ln for ln in text.splitlines() if ln.startswith("|")]
        if len(lines) < 2:
            raise Unreadable("no table")
        head = [c.strip() for c in lines[0].strip("|").split("|")]
        need = ("book", "started", "scored", "flat", "P&L total return", "max drawdown")
        if any(n not in head for n in need):
            raise Unreadable(f"table header lacks {[n for n in need if n not in head]}")
        rows = []
        for ln in lines[2:]:
            cells = [c.strip() for c in ln.strip("|").split("|")]
            if len(cells) != len(head):
                break                                   # the next table (correlations) starts
            c = dict(zip(head, cells))
            if not DAY_DIR.match(c["started"]):
                break
            dd = _num_cell(c["max drawdown"])
            rows.append({"book": c["book"], "started": c["started"], "scored": _required(c["scored"], "scored"),
                         "flat": _required(c["flat"], "flat"), "pnl_total": _num_cell(c["P&L total return"]),
                         "max_drawdown": None if dd is None else dd / 100.0})
        if not rows:
            raise Unreadable("the table has no rows")
        return reading({"asof": m.group(1), "rows": rows,
                        "basis": "decisions on live data, filled at the next official close by assumption, "
                                 "with no cost, borrow or fill risk"},
                       "shadow runner SCOREBOARD.md", mtime_z(p), "simulated")
    except (Unreadable, OSError) as e:
        return unmeasured(f"shadow scoreboard: {e}")


# ------------------------------------------------------------------- export --

def export(state_root: Path, scoreboard: Path | None, now: dt.datetime | None = None) -> dict:
    now = now or dt.datetime.now(dt.timezone.utc)
    books = []
    twin_dir = state_root / TWIN_DIR          # read only for a book whose session is at IBKR (twin_session)
    for name, title, kind in BOOKS:
        d = state_root / name
        if not d.is_dir():
            miss = unmeasured(f"state directory {name}/ not found")
            books.append({"name": name, "title": title, "official": miss, "session": miss, "risk": miss,
                          "execution": miss, "sleeves": miss, "start": miss, "after_close": miss})
            continue
        books.append({"name": name, "title": title,
                      "official": official(name, d),
                      "session": (session_core(name, d, twin_dir) if kind == "session"
                                  else session_sleeves(name, d, twin_dir)),
                      "risk": risk(name, d),
                      "execution": execution(name, d),
                      "sleeves": sleeves(name, d, kind, twin_dir),
                      "start": start(name, d),
                      "after_close": after_close(name, d, kind)})
    return {"schema_version": S.SCHEMA_VERSION, "synthetic": False, "exported_at_utc": utc_z(now),
            "books": books, "shadow": shadow(scoreboard)}


def check(snap: dict) -> list:
    return S.validate(snap) + S.find_private(snap)


def write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--state-root", type=Path, required=True)
    ap.add_argument("--shadow-scoreboard", type=Path)
    ap.add_argument("-o", "--out", type=Path, required=True)
    a = ap.parse_args(argv)
    snap = export(a.state_root, a.shadow_scoreboard)
    problems = check(snap)
    if problems:
        print("snapshot refused, nothing written:\n  " + "\n  ".join(problems), file=sys.stderr)
        return 2
    write_atomic(a.out, json.dumps(snap, indent=1, sort_keys=True))
    print(f"wrote {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
