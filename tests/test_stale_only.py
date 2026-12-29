"""ALERT_TYPES=STALE: only STALE signals are sent, and nothing else can hold one back."""
import csv, datetime as dt, glob, os
import pytest
from conftest import make_chain
from gap_scanner import scanner as g, seal

SMILE = {(23900, "PE"): 0.80}

@pytest.fixture(autouse=True)
def mode(monkeypatch, tmp_path):
    g.risk.update({"date": "", "targets": 0, "sls": 0, "pause_until": ""})
    g.alert_state.update({"names": [], "wanted_names": []})
    monkeypatch.setattr(g, "CHART", None)
    monkeypatch.setattr(g, "SEALER", seal.Sealer(str(tmp_path)))
    monkeypatch.setattr(g, "ALERT_TYPES", {"STALE"})
    monkeypatch.setattr(g, "ONE_PER_STOCK_DAY", True)

def buys(tmp_path):
    out = []
    for f in glob.glob(os.path.join(str(tmp_path), "signals_*.csv")):
        out += [r for r in csv.DictReader(open(f)) if r["event"] == "BUY"]
    return out

def test_smile_is_recorded_but_not_sent(h, tmp_path):
    h.scan(make_chain()); h.scan(make_chain(perturbs=SMILE))
    assert h.msgs == []
    assert [(b["types"], b["astro_state"]) for b in buys(tmp_path)] == [("PARITY+SMILE", "other-type")]

def test_stale_is_sent(h, tmp_path):
    h.scan(make_chain()); h.scan(make_chain(S=24060, frozen_spot=24000))
    assert len(h.msgs) == 1 and h.last.startswith("STALE SIGNAL (paper trade test)\nBUY NIFTY")
    assert "SL next alert" in h.last and "Number:" in h.last
    assert "STALE" in buys(tmp_path)[0]["types"]

def test_open_smile_trade_does_not_hold_back_stale(h, tmp_path):
    h.scan(make_chain()); h.scan(make_chain(perturbs=SMILE))       # silent SMILE trade, uses the stock's slot
    assert len(g.open_signals) == 1 and h.msgs == []
    h.scan(make_chain()); h.scan(make_chain(S=24060, frozen_spot=24000))
    assert len(h.msgs) == 1 and h.last.startswith("STALE SIGNAL")

def test_only_one_stale_per_stock_per_day(h):
    h.scan(make_chain()); h.scan(make_chain(S=24060, frozen_spot=24000))
    g.open_signals.clear(); g.cooldown_until.clear(); h.msgs.clear()
    h.scan(make_chain()); h.scan(make_chain(S=24060, frozen_spot=24000))
    assert h.msgs == []

def test_stale_under_ten_percent_passes_strong_gap(h, monkeypatch, tmp_path):
    monkeypatch.setattr(g, "STRONG_GAP", 0.10)
    h.scan(make_chain()); h.scan(make_chain(S=24030, frozen_spot=24000))    # STALE only, ~8% gap
    b = buys(tmp_path)
    assert len(h.msgs) == 1 and b[0]["types"] == "STALE" and float(b[0]["gap_pct"]) < 10

def test_spread_filter_still_applies(h, monkeypatch):
    monkeypatch.setattr(g, "MIN_GAP_SPREAD_MULT", 1000)
    h.scan(make_chain()); h.scan(make_chain(S=24060, frozen_spot=24000))
    assert h.msgs == []

def test_chart_is_only_a_label(h, monkeypatch):
    class Bad:
        def balas(self, w): return {"tara_name": "Naidhana", "house": 8, "picked": False}
        def tag(self, w): return "skip"
    monkeypatch.setattr(g, "CHART", Bad()); monkeypatch.setattr(g, "ASTRO_PERSONAL", "tag")
    h.scan(make_chain()); h.scan(make_chain(S=24060, frozen_spot=24000))
    assert len(h.msgs) == 1 and "not favourable" in h.last

def test_number():
    d = dt.datetime(2026, 12, 15)
    assert g.name_date_number("BAJAJFINSV", 1860.0, "PE", d) == 4
