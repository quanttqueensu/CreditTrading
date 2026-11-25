"""Export C4's decided plans, read-only, as the small feed the C4 shadow books read: no network, no key, no order."""
from __future__ import annotations

import argparse
import datetime as dt
import glob
import hashlib
import json
import math
import os
import re
import socket
import stat
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

BOOK = "c4"
FILE_MODE = 0o640                 # owner quantt, group the shadow user's (the feed directory is setgid to it)
KEY_GLOB = "/run/quantt*"         # every book's tmpfs key directory; the unit makes each inaccessible, the check proves it
NY = ZoneInfo("America/New_York")
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
_SYMBOL = re.compile(r"[A-Z]{1,5}(?:[./][A-Z])?")   # the reader's (shadow/fetch/c4_plans.py); each side's test pins it


class FeedError(RuntimeError):
    """A plan, a path or a sandbox the export refuses, naming it."""


def _num(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def feed_record(plan: dict, day: str, raw: bytes) -> dict:
    """The feed's fields from one decided plan: session, as-of, plan_sha, equity, and per symbol shares and close."""
    where = f"{day}/plan.json"
    if plan.get("book") != BOOK:
        raise FeedError(f"{where}: book {plan.get('book')!r} is not {BOOK}")
    if plan.get("session_date") != day:
        raise FeedError(f"{where}: session_date {plan.get('session_date')!r} is not its directory's")
    try:
        asof = dt.date.fromisoformat(plan["asof"])
    except (KeyError, TypeError, ValueError):
        raise FeedError(f"{where}: asof {plan.get('asof')!r} is not a date") from None
    if not asof < dt.date.fromisoformat(day):
        raise FeedError(f"{where}: asof {asof} is not before the session")
    equity, sha = plan.get("equity"), plan.get("plan_sha")
    if not (_num(equity) and equity > 0):
        raise FeedError(f"{where}: equity {equity!r} is not a positive number")
    if not (isinstance(sha, str) and sha):
        raise FeedError(f"{where}: plan_sha {sha!r} is not a non-empty string")
    targets, closes = plan.get("targets"), plan.get("closes")
    if not (isinstance(targets, dict) and targets and isinstance(closes, dict)):
        raise FeedError(f"{where}: targets or closes is not an object")
    out = {}
    for sym, t in sorted(targets.items()):
        if not (isinstance(sym, str) and _SYMBOL.fullmatch(sym)):
            raise FeedError(f"{where}: {sym!r} is not a ticker the shadow reader accepts")
        q = t.get("target") if isinstance(t, dict) else None
        if not (isinstance(q, int) and not isinstance(q, bool)):
            raise FeedError(f"{where}: {sym}: target {q!r} is not whole shares")
        c = closes.get(sym)
        if c is not None and not (_num(c) and c > 0):
            raise FeedError(f"{where}: {sym}: close {c!r} is not a positive number")
        out[sym] = {"shares": q, "close": None if c is None else float(c)}   # None: the plan had no close
    return {"book": BOOK, "session_date": day, "asof": asof.isoformat(), "plan_sha": sha,
            "equity": float(equity), "targets": out, "plan_json_sha256": hashlib.sha256(raw).hexdigest()}


def _write(path: Path, text: str, *, gid: int) -> None:
    """Temp file at FILE_MODE beside `path`, fsync, rename; then refuse unless it carries group `gid`."""
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, FILE_MODE)
    try:
        os.fchmod(fd, FILE_MODE)                  # the umask cannot narrow it
        os.write(fd, text.encode())
        os.fsync(fd)
    finally:
        os.close(fd)
    os.replace(tmp, path)
    st = os.stat(path)
    if st.st_gid != gid or stat.S_IMODE(st.st_mode) != FILE_MODE:
        raise FeedError(f"{path}: group {st.st_gid} mode {oct(stat.S_IMODE(st.st_mode))}, not {gid} and "
                        f"{oct(FILE_MODE)}: the feed directory must be setgid to the reader's group (re-run the installer)")


def export(state: Path, out: Path, *, since: dt.date) -> tuple[list, int]:
    """Write <out>/<session>.json for every decided plan in a session directory dated `since` or later."""
    state, out = Path(state).resolve(), Path(out).resolve()
    if state.name != BOOK:
        raise FeedError(f"{state} is not C4's state directory (its name must be {BOOK!r})")
    if out == state or state in out.parents or out in state.parents:
        raise FeedError(f"refusing {out}: the feed must be outside C4's state directory {state}")
    if not out.is_dir():
        raise FeedError(f"{out} is not a directory: run the installer")
    gid = os.stat(out).st_gid
    lines, rc = [], 0
    for d in sorted(p for p in state.iterdir() if p.is_dir() and _DAY.fullmatch(p.name)):
        if dt.date.fromisoformat(d.name) < since:
            continue
        target, plan_path = out / f"{d.name}.json", d / "plan.json"
        raw = plan_path.read_bytes() if plan_path.is_file() else None
        try:
            plan = json.loads(raw) if raw is not None else None
        except ValueError:
            raise FeedError(f"{plan_path} is not JSON") from None
        if plan is not None and "status" not in plan:
            raise FeedError(f"{plan_path} has no status: not a late-market plan, so 'decided' cannot be read")
        if plan is None or plan["status"] != "decided":
            if target.exists():       # a decided plan C4 no longer shows: deleted by hand to re-decide
                lines.append(f"WARNING {d.name}: the feed holds a decided plan that C4's plan.json no longer shows; kept")
                rc = 3
            elif plan is not None:
                lines.append(f"{d.name}: {plan['status']}, not exported")
            continue
        rec = feed_record(plan, d.name, raw)
        text = json.dumps(rec, indent=1, sort_keys=True) + "\n"
        old = target.read_text() if target.exists() else None
        if old == text:
            lines.append(f"{d.name}: unchanged, plan_sha {rec['plan_sha'][:12]}")
            continue
        _write(target, text, gid=gid)
        was = "" if old is None else f" (replaced plan_sha {json.loads(old).get('plan_sha', '?')[:12]})"
        lines.append(f"{d.name}: wrote plan_sha {rec['plan_sha'][:12]}, as-of {rec['asof']}{was}")
    return lines, rc


def _inet_socket_opens() -> bool:
    """True if this process can open an internet socket."""
    try:
        socket.socket(socket.AF_INET, socket.SOCK_STREAM).close()
    except OSError:
        return False
    return True


def sandbox_problems(state: Path) -> list:
    """What the unit's sandbox must guarantee and here does not: C4's state writable, a key visible, a network."""
    bad = []
    if os.access(state, os.W_OK):
        bad.append(f"{state} is writable")
    keys = sorted(p for p in glob.glob(KEY_GLOB) if os.access(p, os.R_OK) or os.access(p, os.X_OK))
    if keys:
        bad.append(f"runtime directories that hold keys are reachable: {keys}")
    if _inet_socket_opens():
        bad.append("an internet socket can be opened")
    return bad


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--state", type=Path, required=True, help="C4's state directory (read only)")
    ap.add_argument("--out", type=Path, required=True, help="the feed directory")
    ap.add_argument("--days", type=int, required=True, help="export the sessions of the last N calendar days")
    ap.add_argument("--require-sandbox", action="store_true", help="refuse unless run inside its systemd sandbox")
    a = ap.parse_args(argv)
    if a.days < 1:
        ap.error("--days must be at least 1")
    try:
        if a.require_sandbox:
            bad = sandbox_problems(a.state)
            if bad:
                raise FeedError("not inside the sandbox its unit sets: " + "; ".join(bad))
        lines, rc = export(a.state, a.out, since=dt.datetime.now(NY).date() - dt.timedelta(days=a.days))
    except FeedError as e:
        print(f"REFUSED: {e}", file=sys.stderr)
        return 2
    for line in lines:
        print(line)
    return rc


if __name__ == "__main__":
    sys.exit(main())
