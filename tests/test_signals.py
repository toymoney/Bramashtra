import csv, glob, os, re, time
from conftest import make_chain
from gap_scanner import scanner as g

CHEAP_CE = {(24050, "CE"): 0.85}
CHEAP_CE_RICH_PE = {(24050, "CE"): 0.85, (24050, "PE"): 1.15}

def rows_of(tmp_path):
    out = []
    for f in sorted(glob.glob(os.path.join(str(tmp_path), "signals_*.csv"))):
        out += list(csv.DictReader(open(f)))
    return out

def age(secs):
    for s in g.open_signals.values():
        s["t0"] -= secs

def test_clean_chain_no_alert(h):
    h.scan(make_chain()); h.scan(make_chain())
    assert h.msgs == []

def test_buy_alert_is_exactly_the_requested_format(h):
    h.scan(make_chain())
    h.scan(make_chain(perturbs=CHEAP_CE))
    assert len(h.msgs) == 1
    assert re.fullmatch(r"BUY NIFTY 24050 CE at \d+\.\d\d\nTarget \d+\.\d\d , SL next alert", h.last), h.last

def test_gap_below_threshold_is_ignored(h):
    h.scan(make_chain())
    h.scan(make_chain(perturbs={(24050, "CE"): 0.95}))
    assert h.msgs == []

def test_stale_quotes_after_spot_move(h, tmp_path):
    h.scan(make_chain())
    h.scan(make_chain(S=24060, frozen_spot=24000))
    assert h.last.startswith("BUY NIFTY") and "SL next alert" in h.last
    assert "STALE" in [r for r in rows_of(tmp_path) if r["event"] == "BUY"][0]["types"]

def test_extreme_iv_rv_suppresses_smile(h, monkeypatch):
    monkeypatch.setattr(g, "RV_FILTER", True)                 # optional, off by default
    h.rv = 0.05
    h.scan(make_chain())
    h.scan(make_chain(perturbs=CHEAP_CE))
    assert h.msgs == []

def test_no_periodic_update_messages(h):
    h.scan(make_chain()); h.scan(make_chain(perturbs=CHEAP_CE))
    age(40)
    h.scan(make_chain(perturbs=CHEAP_CE))
    assert len(h.msgs) == 1                      # only the BUY

def test_target_or_gap_closed_exit_is_recorded(h, tmp_path):
    h.scan(make_chain()); h.scan(make_chain(perturbs=CHEAP_CE))
    age(20)
    h.scan(make_chain())                         # market catches up
    assert h.last.startswith("GAP CLOSED: EXIT NIFTY 24050 CE at ")
    ev = [r["event"] for r in rows_of(tmp_path)]
    assert ev[0] == "BUY" and "EXIT" in ev
    ex = [r for r in rows_of(tmp_path) if r["event"] == "EXIT"][0]
    assert float(ex["pnl_pct"]) > 0

def test_price_stop_loss_alert(h):
    h.scan(make_chain()); h.scan(make_chain(perturbs=CHEAP_CE))
    h.scan(make_chain(perturbs={(24050, "CE"): 0.65}))
    assert h.last.startswith("SL ALERT: EXIT NIFTY 24050 CE") and "price/time" in h.last

def test_time_stop_alert(h):
    h.scan(make_chain()); h.scan(make_chain(perturbs=CHEAP_CE))
    age(g.TIME_STOP_SEC + 1)
    h.scan(make_chain(perturbs=CHEAP_CE))
    assert h.last.startswith("SL ALERT") 

# ---------- opposite leg ----------
def test_opposite_leg_is_recorded_not_alerted(h, tmp_path):
    h.scan(make_chain()); h.scan(make_chain(perturbs=CHEAP_CE_RICH_PE))
    assert len(h.msgs) == 1 and h.last.startswith("BUY NIFTY 24050 CE")      # no PE alert
    sh = [r for r in rows_of(tmp_path) if r["event"] == "SHADOW_OPEN"]
    assert len(sh) == 1 and sh[0]["label"] == "NIFTY 24050 PE" and sh[0]["pair"] == "NIFTY 24050 CE"
    assert float(sh[0]["entry"]) > float(sh[0]["fair"]) and sh[0]["sl"] != ""   # rich -> armed, has SL
    opp = list(g.open_signals.values())[0]["opp"]
    assert opp["armed"] is True

def test_exit_when_opposite_leg_reaches_its_fair(h, tmp_path):
    h.scan(make_chain()); h.scan(make_chain(perturbs=CHEAP_CE_RICH_PE))
    age(20)
    h.scan(make_chain(perturbs=CHEAP_CE))        # PE falls back to fair, CE still cheap
    assert h.last.startswith("SL ALERT: EXIT NIFTY 24050 CE")
    assert "opposite NIFTY 24050 PE reached its fair" in h.last
    rows = rows_of(tmp_path)
    assert [r["event"] for r in rows] == ["BUY", "SHADOW_OPEN", "EXIT", "SHADOW_EXIT"]
    se = [r for r in rows if r["event"] == "SHADOW_EXIT"][0]
    assert se["label"] == "NIFTY 24050 PE" and float(se["pnl_pct"]) > 0     # the short would have made money

def test_exit_when_opposite_leg_hits_its_sl(h):
    h.scan(make_chain()); h.scan(make_chain(perturbs=CHEAP_CE_RICH_PE))
    age(20)
    h.scan(make_chain(perturbs={(24050, "CE"): 0.85, (24050, "PE"): 1.60}))   # PE gets even richer
    assert h.last.startswith("SL ALERT") and "opposite NIFTY 24050 PE hit its SL" in h.last

def test_unarmed_opposite_does_not_trigger(h):
    h.scan(make_chain()); h.scan(make_chain(perturbs=CHEAP_CE))      # PE is at fair -> not armed
    assert list(g.open_signals.values())[0]["opp"]["armed"] is False
    age(20)
    h.scan(make_chain(perturbs=CHEAP_CE))
    assert len(h.msgs) == 1

# ---------- formula / IV stops (unit level) ----------
def _sig(**kw):
    d = {"entry": 150.0, "fair0": 175.0, "target": 175.0, "entry_iv": 0.12, "opp": None}
    d.update(kw); return d
Q = {"bid": 151.0, "ask": 152.0, "mid": 151.5}

def test_formula_stop_when_live_fair_below_entry():
    q = {"bid": 143.0, "ask": 144.0, "mid": 143.5}          # above the time-decayed price stop (~140.6)
    res = g.evaluate_exit(_sig(), q, None, live_iv=0.12, live_fair=148.0, held=30)
    assert res[0] == "SL" and res[1] == "SL formula"

def test_iv_stop_when_iv_drops():
    res = g.evaluate_exit(_sig(), Q, None, live_iv=0.12 * 0.85, live_fair=170.0, held=30)
    assert res[0] == "SL" and res[1] == "SL IV"

def test_no_formula_or_iv_stop_in_first_seconds():
    assert g.evaluate_exit(_sig(), Q, None, live_iv=0.05, live_fair=100.0, held=5) is None

def test_nothing_fires_when_all_fine():
    assert g.evaluate_exit(_sig(), Q, None, live_iv=0.125, live_fair=172.0, held=30) is None
