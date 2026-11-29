"""The release check's three follow-ups (2026-11-26), for Sunday's release: every managed account is
redacted; the probe prints only the rate buying power would use; a send that raises before STARTED
leaves a record that verify reads as REFUSED."""
from __future__ import annotations

import datetime as dt
import io
import json
import logging

import pytest

from quantt.broker import ibkr as I
from quantt.twin import books, run, verify
from quantt.twin.tests import fakes as F
from quantt.twin.tests.test_fx import BARS, BP, LEDGER, NLV, cad_send
from quantt.twin.tests.test_send import A, S, armed, world_and_books

OTHER = "DU7654321"          # a second account the same login manages (synthetic)
OTHER2 = "DU1357913"


def client(w, cid=31):
    return I.IBKRClient(I.IBKRConfig("127.0.0.1", 4002, cid, F.ACCOUNT), mode="read", ib_module=F.stub_module(w),
                        sleep=lambda s: None)


# -- 1. every managed account, in every log and every error --------------------------------------

def test_a_failed_sync_names_no_managed_account_in_the_error_or_the_logs(capfd, caplog):
    w = F.World()
    w.accounts = [F.ACCOUNT, OTHER]
    w.sync_error = f"account updates for {OTHER} request timed out"
    with caplog.at_level(logging.INFO):
        with pytest.raises(I.NotConnected) as ei:
            client(w).connect()
    got = capfd.readouterr()
    for acct in (F.ACCOUNT, OTHER):
        assert acct not in str(ei.value) and acct not in caplog.text and acct not in got.err + got.out
    assert "account updates for <account> request timed out" in caplog.text


def test_every_account_the_login_manages_is_redacted_after_connect(capfd, caplog):
    assert OTHER2 not in I._REDACTED
    w = F.World()
    w.accounts = [F.ACCOUNT, OTHER2]
    client(w, cid=32).connect()
    assert OTHER2 in I._REDACTED
    with caplog.at_level(logging.INFO):
        logging.getLogger("ib_async.wrapper").warning(f"Canceled order: Trade(order=Order(account='{OTHER2}'))")
    err = I.UnexpectedReply(f"a row for {OTHER2}")
    got = capfd.readouterr()
    assert OTHER2 not in caplog.text and OTHER2 not in got.err and OTHER2 not in str(err)
    assert "<account>" in caplog.text and "<account>" in str(err)


# -- 2. the probe prints only the rate bp_check would use ------------------------------------------

def test_the_probe_says_none_when_no_rate_is_used_and_never_a_rejected_number(tmp_path):
    inverted = {**LEDGER, "USD": (1 / 1.40, 500_000.0)}                     # the row is CONTRADICTED
    st, w, mk, d, out = cad_send(tmp_path, ledger=inverted, fx_bars=[(dt.date(2026, 11, 20), 1.40)])   # stale
    d.out = io.StringIO()
    run.probe(d)
    line = next(x for x in d.out.getvalue().splitlines() if x.startswith("PROBE ExchangeRate rows"))
    used = line[line.index("USD rate used:"):]
    assert used.startswith("USD rate used: none (") and "stale" in used
    assert "0.714" not in used and "1.4 " not in used                       # neither rejected number
    s = {"base_currency": "CAD", "usd_per_base": 1 / 1.42465,
         "fx": {"source": "ibkr_fx_bar:USDCAD:MIDPOINT", "bar_date": "2026-11-26"}}
    assert run.rate_used_text(s).startswith("USD rate used: 1.42465 CAD per USD (ibkr_fx_bar:USDCAD:MIDPOINT")


# -- 3. a send that raises before STARTED leaves a record verify reads as REFUSED -----------------

def test_a_refusal_raised_before_started_is_recorded_and_read_as_refused(tmp_path, monkeypatch):
    st, w, mk, d, out = world_and_books(tmp_path)
    armed(st)

    def unreadable(clone):
        raise books.TwinRefused("the events minimum cannot be read from the books' clone (stub)")
    monkeypatch.setattr(run, "events_min_usd", unreadable)
    assert run.send(d) == run.EXIT_REFUSED and w.placed == []
    day = st["twin"] / "2026-11-27"
    assert not (day / "STARTED").exists()
    rec_ = run.latest_send_record(day)
    assert rec_ and rec_["exit"]["name"] == "REFUSED", out.getvalue()
    assert any(r["gate"] == "refused" and "events minimum" in r["detail"] for r in rec_["refusals"])
    monkeypatch.undo()
    mk.now = F.et(2026, 11, 27, 17, 45, 5)
    assert verify.verify(d) == 1
    v = json.loads((day / "verify.json").read_text())
    assert v["reason"].startswith("REFUSED: [refused] TwinRefused: the events minimum") and "MISSED" not in v["reason"]
    # the next session is not blocked: Monday's plans send
    mon, fri = dt.date(2026, 11, 30), S
    F.write_core_plan(st["cef"], "cef", mon, fri, {"PDI": 100, "NAD": -50}, {"PDI": 80}, {"PDI": 19.9, "NAD": 12.1})
    F.write_core_plan(st["c4"], "c4", mon, fri, {"MHD": 30, "NAD": 20}, {}, {"MHD": 11.0, "NAD": 12.1})
    F.write_events_plan(st["events"], mon, fri, {"specdiv_wait": {"IWM": -10, "PDI": 5},
                                                 "pead_small_long": {"IWM": -5}}, {}, {"IWM": 229.0, "PDI": 19.9})
    mk.now = F.et(2026, 11, 30, 15, 30, 5)
    d.out = io.StringIO()
    assert run.send(d) == run.EXIT_SENT, d.out.getvalue()


def test_a_dry_run_that_raises_writes_no_send_record(tmp_path, monkeypatch):
    st, w, mk, d, out = world_and_books(tmp_path)
    monkeypatch.setattr(run, "events_min_usd", lambda clone: (_ for _ in ()).throw(books.TwinRefused("stub")))
    assert run.send(d, dry=True, session=S) == run.EXIT_REFUSED
    day = st["twin"] / "2026-11-27"
    assert run.latest_send_record(day) is None if day.exists() else True


# -- the label REFUSED keeps the day a FAIL against the twin; the human's choice stays a PASS -----------

def refused_day(tmp_path, cause, monkeypatch):
    """Friday's send refused by `cause`; the Alpaca core book traded; verify at 17:45. Returns (rc, state)."""
    from quantt.twin.tests.test_verify import alpaca_record
    st, w, mk, d, out = world_and_books(tmp_path, dry_run="1" if cause == "dry_run" else "0")
    if cause != "unarmed":
        armed(st)
    if cause == "gateway":
        w.reachable = False
    elif cause == "raise":
        monkeypatch.setattr(run, "events_min_usd", lambda clone: (_ for _ in ()).throw(books.TwinRefused("stub")))
    elif cause == "halt":
        (st["twin"] / "HALT").write_text("the team lead's halt\n")
    run.send(d)
    monkeypatch.undo()
    w.reachable = True
    if cause == "halt":
        (st["twin"] / "HALT").unlink()
    alpaca_record(st, "cef", [("PDI", "buy", 20, 20.05)], [{"qty": 20, "filled_qty": "20"}])
    mk.now = F.et(2026, 11, 27, 17, 45, 5)
    d.out = io.StringIO()
    rc = verify.verify(d)
    return rc, st, d.out.getvalue()


@pytest.mark.parametrize("cause", ["gateway", "raise"])
def test_a_refused_day_is_a_fail_and_counts_against_the_twin(tmp_path, monkeypatch, cause):
    from quantt.twin import compare
    rc, st, text = refused_day(tmp_path, cause, monkeypatch)
    assert rc == 1 and "FAIL twin REFUSED:" in text                                # (a) the verdict line
    s = json.loads((st["twin"] / "status.json").read_text())
    assert s["last_verify"]["ok"] is False and s["last_verify"]["reason"].startswith("REFUSED:")   # (a) status
    t = compare.tally(compare.read_rows(st["twin"]))["cef"]
    assert t["only_alpaca"] == 1 and t["only_alpaca_against"] == 1 and t["only_alpaca_by_choice"] == 0   # (b)
    assert "1 against the twin" in compare.render(st["twin"], aggregates=True)


@pytest.mark.parametrize("cause", ["dry_run", "halt", "unarmed"])
def test_the_humans_choice_is_not_sent_by_choice_and_not_against_the_twin(tmp_path, monkeypatch, cause):
    from quantt.twin import compare
    rc, st, text = refused_day(tmp_path, cause, monkeypatch)
    assert rc == 0 and "PASS twin not sent by choice" in text
    t = compare.tally(compare.read_rows(st["twin"]))["cef"]
    assert t["only_alpaca_against"] == 0 and t["only_alpaca_by_choice"] == 1
