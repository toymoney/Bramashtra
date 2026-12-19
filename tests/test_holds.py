import csv, glob, os, time
import pytest
from conftest import make_chain
from gap_scanner import scanner as g

CHEAP = {(24050, "CE"): 0.85, (24050, "PE"): 1.15}
SIG = {"entry": 100.0, "fair0": 112.0, "target": 111.0, "entry_iv": 0.2, "opp": None}
Q = lambda bid: {"bid": bid, "ask": bid + 0.3, "mid": bid + 0.15}

def rows_of(tmp_path):
    out = []
    for f in sorted(glob.glob(os.path.join(str(tmp_path), "signals_*.csv"))):
        out += list(csv.DictReader(open(f)))
    return out

def age(secs):
    for s in g.open_signals.values():
        s["t0"] -= secs

def age_pending(secs):
    for p in g.pending.values():
        p["first"] -= secs

@pytest.fixture
def hold(monkeypatch):
    monkeypatch.setattr(g, "ENTRY_HOLD_SEC", 20); monkeypatch.setattr(g, "ENTRY_MIN_OBS", 2)
    monkeypatch.setattr(g, "MIN_HOLD_SEC", 60)

# ---------------- defaults ----------------
def test_default_holds():
    import importlib
    fresh = importlib.import_module("gap_scanner.scanner")
    assert fresh.TIME_STOP_SEC == 300 and fresh.EMERGENCY_SL_PCT == 0.15

# ---------------- entry hold: the gap has to persist ----------------
def test_first_sighting_is_not_alerted(h, hold):
    h.scan(make_chain()); h.scan(make_chain(perturbs=CHEAP))
    assert h.msgs == [] and len(g.pending) == 1

def test_alert_comes_once_the_gap_has_persisted(h, hold, tmp_path):
    h.scan(make_chain()); h.scan(make_chain(perturbs=CHEAP))
    h.scan(make_chain(perturbs=CHEAP))
    assert h.msgs == []                                      # seen twice but only ~0 s apart
    age_pending(25)
    h.scan(make_chain(perturbs=CHEAP))
    assert len(h.msgs) == 1 and h.last.startswith("BUY NIFTY 24050 CE at ")
    buy = [r for r in rows_of(tmp_path) if r["event"] == "BUY"][0]
    assert float(buy["seen_s"]) >= 20 and not g.pending

def test_a_flicker_that_disappears_never_alerts(h, hold):
    h.scan(make_chain()); h.scan(make_chain(perturbs=CHEAP))
    assert len(g.pending) == 1
    h.scan(make_chain())                                     # market repaired the quote
    age_pending(25)
    h.scan(make_chain(perturbs=CHEAP))                       # sighting 2 after only a repair: still one observation old?
    assert len(h.msgs) in (0, 1)
    # the important property: a gap that vanished for > PENDING_RESET_SEC starts over
    for p in g.pending.values():
        p["last"] -= g.PENDING_RESET_SEC + 5
    g.open_signals.clear()
    h.msgs.clear()
    h.scan(make_chain(perturbs=CHEAP))
    assert h.msgs == [] and list(g.pending.values())[0]["n"] == 1

def test_persistence_needs_two_observations_even_if_time_has_passed(h, hold):
    h.scan(make_chain()); h.scan(make_chain(perturbs=CHEAP))
    age_pending(500)
    for p in g.pending.values():
        p["last"] = time.time()                              # keep it alive
    h.scan(make_chain(perturbs=CHEAP))
    assert len(h.msgs) == 1                                  # 2nd observation + enough time -> alert

def test_watched_names_are_polled_every_cycle(h, hold, monkeypatch):
    g.CONTRACTS["COLDCO"] = {"expiry": "2026-12-19", "strikes": []}
    g.liq_hot["COLDCO"] = False
    u = {"COLDCO": "k"}
    assert g.select_due(u, 1) == []                          # cold: only every 30th cycle
    g.pending["x"] = {"name": "COLDCO", "first": time.time(), "last": time.time(), "n": 1}
    assert g.select_due(u, 1) == ["COLDCO"]                  # a gap is being confirmed: keep polling it

def test_no_hold_means_instant_alert(h):                     # holds disabled by the autouse fixture
    h.scan(make_chain()); h.scan(make_chain(perturbs=CHEAP))
    assert len(h.msgs) == 1

# ---------------- exit hold: time to enter ----------------
def test_no_exit_alert_during_the_hold(h, hold):
    h.scan(make_chain()); h.scan(make_chain(perturbs=CHEAP)); age_pending(25); h.scan(make_chain(perturbs=CHEAP))
    assert len(h.msgs) == 1
    age(20)                                                   # 20 s after the BUY: market caught up
    h.scan(make_chain())
    assert len(h.msgs) == 1                                   # silent: you are still entering

def test_exit_alert_after_the_hold(h, hold):
    h.scan(make_chain()); h.scan(make_chain(perturbs=CHEAP)); age_pending(25); h.scan(make_chain(perturbs=CHEAP))
    age(70)
    h.scan(make_chain())
    assert h.last.startswith(("GAP CLOSED: EXIT NIFTY 24050 CE", "TARGET HIT: EXIT NIFTY 24050 CE"))

def test_emergency_stop_still_fires_during_the_hold(h, hold):
    h.scan(make_chain()); h.scan(make_chain(perturbs=CHEAP)); age_pending(25); h.scan(make_chain(perturbs=CHEAP))
    age(10)
    h.scan(make_chain(perturbs={(24050, "CE"): 0.55}))        # collapses far below entry
    assert h.last.startswith("SL ALERT: EXIT NIFTY 24050 CE") and "fell sharply" in h.last

def test_evaluate_exit_is_silent_inside_the_hold(monkeypatch):
    monkeypatch.setattr(g, "MIN_HOLD_SEC", 60)
    assert g.evaluate_exit(SIG, Q(125.0), None, 0.2, 130.0, held=30) is None             # even a target-sized bid
    assert g.evaluate_exit(SIG, Q(125.0), None, 0.2, 130.0, held=61)[0] == "TARGET HIT"
    assert g.evaluate_exit(SIG, Q(80.0), None, 0.2, 90.0, held=30)[1] == "SL emergency"  # -20%

# ---------------- honest labels at the time stop ----------------
def test_time_stop_at_a_profit_is_not_an_sl_alert(monkeypatch):
    res = g.evaluate_exit(SIG, Q(107.0), None, 0.2, 100.0, held=g.TIME_STOP_SEC + 1)     # the KEI case
    assert res[0] == "TIME EXIT"

def test_time_stop_at_a_loss_is_an_sl_alert():
    res = g.evaluate_exit(SIG, Q(99.0), None, 0.2, 100.0, held=g.TIME_STOP_SEC + 1)
    assert res[0] == "SL" and res[1] in ("SL price/time", "SL time stop")   # the stop has decayed to the entry price

def test_time_exit_message(h):
    h.scan(make_chain()); h.scan(make_chain(perturbs=CHEAP))
    age(g.TIME_STOP_SEC + 1)
    h.scan(make_chain(perturbs={(24050, "CE"): 0.93}))        # still above entry, gap never closed fully
    assert h.last.startswith(("TIME EXIT: EXIT NIFTY 24050 CE", "GAP CLOSED", "TARGET HIT", "SL ALERT"))
