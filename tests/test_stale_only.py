import time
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
    assert "SL next alert" in h.last and "Bid " in h.last and "spread" in h.last and "Volume today" in h.last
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

def _live(monkeypatch, bid, ask, qty=5000, spot=24060):
    monkeypatch.setattr(g, "CONFIRM", True)
    monkeypatch.setattr(g, "MAX_SPREAD_PCT", 0.03); monkeypatch.setattr(g, "MIN_LOTS", 3)
    def fq(keys):
        return {keys[0]: {"depth": {"buy": [{"price": bid(), "quantity": qty}], "sell": [{"price": ask(), "quantity": qty}]}},
                keys[1]: {"last_price": spot}}
    monkeypatch.setattr(g, "fetch_quotes", fq)

def _entry(h, tmp_path):
    h.scan(make_chain()); h.scan(make_chain(S=24060, frozen_spot=24000))
    return h.msgs

def test_live_recheck_uses_live_ask(h, monkeypatch, tmp_path):
    seen = {}
    real = g.find_signal
    def spy(*a):
        b = real(*a)
        if b: seen["q"] = b["q"]
        return b
    monkeypatch.setattr(g, "find_signal", spy)
    _live(monkeypatch, lambda: seen["q"]["ask"] * 0.985, lambda: seen["q"]["ask"] * 0.995)
    assert len(_entry(h, tmp_path)) == 1
    assert abs(float(buys(tmp_path)[0]["entry"]) - seen["q"]["ask"] * 0.995) < 0.01

@pytest.mark.parametrize("bid,ask,qty", [(0.90, 1.0, 5000), (0.99, 1.0, 75), (1.19, 1.20, 5000)])
def test_live_recheck_drops_wide_thin_or_gone(h, monkeypatch, tmp_path, bid, ask, qty):
    seen = {}
    real = g.find_signal
    def spy(*a):
        b = real(*a)
        if b: seen["q"] = b["q"]
        return b
    monkeypatch.setattr(g, "find_signal", spy)
    _live(monkeypatch, lambda: seen["q"]["ask"] * bid, lambda: seen["q"]["ask"] * ask, qty)
    assert _entry(h, tmp_path) == [] and seen
    assert sum(g.alert_state["drops"].values()) >= 1 and "Dropped by the last-second price check" in g.drops_line()

def test_stale_survives_the_entry_hold(h, monkeypatch, tmp_path):
    """One stock move, quote stays behind: later scans at the new price must still count as STALE."""
    monkeypatch.setattr(g, "ENTRY_HOLD_SEC", 0.2); monkeypatch.setattr(g, "ENTRY_MIN_OBS", 2)
    g.stale_ref.clear(); g.pending.clear()
    h.scan(make_chain())
    h.scan(make_chain(S=24060, frozen_spot=24000)); assert h.msgs == []
    time.sleep(0.25)
    h.scan(make_chain(S=24060, frozen_spot=24000))
    assert len(h.msgs) == 1 and "STALE" in h.last

def test_stale_dropped_when_quote_catches_up(h, monkeypatch, tmp_path):
    monkeypatch.setattr(g, "ENTRY_HOLD_SEC", 0.2); monkeypatch.setattr(g, "ENTRY_MIN_OBS", 2)
    g.stale_ref.clear(); g.pending.clear()
    h.scan(make_chain())
    h.scan(make_chain(S=24060, frozen_spot=24000)); time.sleep(0.25)
    h.scan(make_chain(S=24060))
    assert h.msgs == [] and not g.stale_ref

def test_day_totals_say_why_gaps_were_stopped(h, monkeypatch):
    monkeypatch.setattr(g, "MAX_SPREAD_PCT", 0.0001)
    g._tallied.clear(); g.alert_state.pop("funnel", None); g.alert_state.pop("fdate", None)
    h.scan(make_chain()); h.scan(make_chain())
    f = g.alert_state["funnel"]
    assert f["options checked"] >= 10 and h.msgs == []
    assert "Options checked: %d" % f["options checked"] in g.funnel_line()
    assert g.blocked_by("NIFTY", {"oi": 1e9, "ask": 10, "bid": 8, "mid": 9}) == "wide spread"

def test_small_gap_study(h, monkeypatch, tmp_path):
    monkeypatch.setattr(g, "STUDY_FILE", str(tmp_path / "study.json"))
    for x in (g.study, g._watch, g._watched): x.clear()
    q = {"key": "K1", "ask": 100.0, "bid": 99.0}
    g.study_add("AAA", q, "STALE", 0.02); assert not g._watch                    # too small
    g.study_add("AAA", q, "STALE", 0.045); g.study_add("AAA", q, "STALE", 0.06)  # once per option
    w = g._watch[("STALE", "K1")]; assert w["row"] == "STALE 4-5%"
    w["t"] -= 70; g.study_check("AAA", {"K1": {"bid": 102.0}})
    w["t"] -= 240; g.study_check("BBB", {"K1": {"bid": 1.0}}); g.study_check("AAA", {"K1": {"bid": 97.0}})
    assert g.study["STALE 4-5%"] == [1, 2.0, 1, 1, -3.0, 0] and not g._watch
    assert "STALE 4-5%: 1 cases, 1 min +2.0%, 5 min -3.0%, 0% up" in g.study_line()
    g.study_save(); g.study.clear(); g.study_load(); assert g.study["STALE 4-5%"][3] == 1

def test_study_never_sends(h, monkeypatch):
    for x in (g.study, g._watch, g._watched, g._tallied): x.clear()
    for k in ("top", "topdate", "funnel", "fdate"): g.alert_state.pop(k, None)
    monkeypatch.setattr(g, "THRESHOLD", 0.9)
    h.scan(make_chain()); h.scan(make_chain(S=24060, frozen_spot=24000))
    assert g._watch and h.msgs == []
    line = g.funnel_line()
    assert g.alert_state["top"]["STALE"] > 0.07 and "STALE" in line and "good enough to trade: 0" not in line
    assert g.alert_state["funnel"]["stock jumps"] == 1
