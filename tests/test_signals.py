import csv, os, time
from conftest import make_chain
from gap_scanner import scanner as g

def test_clean_chain_no_alert(h):
    h.scan(make_chain()); h.scan(make_chain())
    assert h.msgs == []

def test_mispriced_strike_alerts_with_format(h):
    h.scan(make_chain())
    h.scan(make_chain(perturb=(24050, "CE"), mult=0.85))
    assert h.last.startswith("BUY NIFTY 24050 CE at ")
    assert "Target " in h.last and ", SL " in h.last
    assert "SMILE" in h.last

def test_gap_below_threshold_is_ignored(h):
    h.scan(make_chain())
    h.scan(make_chain(perturb=(24050, "CE"), mult=0.95))
    assert h.msgs == []

def test_stale_quotes_after_spot_move(h):
    h.scan(make_chain())
    h.scan(make_chain(S=24060, frozen_spot=24000))
    assert h.last.startswith("BUY NIFTY") and "STALE" in h.last

def test_extreme_iv_rv_suppresses_smile(h):
    h.rv = 0.05
    h.scan(make_chain())
    h.scan(make_chain(perturb=(24050, "CE"), mult=0.85))
    assert h.msgs == []

def test_buy_and_exit_are_recorded(h, tmp_path):
    h.scan(make_chain())
    h.scan(make_chain(perturb=(24050, "CE"), mult=0.85))
    for s in g.open_signals.values():
        s["t0"] -= 20                     # past GAP_CLOSED_MIN_SEC
    h.scan(make_chain())                  # market catches up
    assert h.last.startswith("EXIT GAP CLOSED")
    rows = list(csv.DictReader(open(os.path.join(str(tmp_path), f"signals_{g.now_ist().date().isoformat()}.csv"))))
    assert [r["event"] for r in rows] == ["BUY", "EXIT"]
    assert float(rows[1]["pnl_pct"]) > 0

def test_stop_loss_exit(h):
    h.scan(make_chain())
    h.scan(make_chain(perturb=(24050, "CE"), mult=0.85))
    h.scan(make_chain(perturb=(24050, "CE"), mult=0.65))
    assert h.last.startswith("EXIT SL HIT")

def test_time_stop(h):
    h.scan(make_chain())
    h.scan(make_chain(perturb=(24050, "CE"), mult=0.85))
    for s in g.open_signals.values():
        s["t0"] -= g.TIME_STOP_SEC + 1
    h.scan(make_chain(perturb=(24050, "CE"), mult=0.85))
    assert "EXIT" in h.last
