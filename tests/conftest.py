import math, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import pytest
from gap_scanner import scanner as g

T = 7 / 365
R = g.RISK_FREE
QTY = {}          # tests can change the displayed top-of-book size

def make_chain(S=24000, perturb=None, mult=1.0, frozen_spot=None, perturbs=None, strikes=None):
    """Synthetic Nifty chain with a skewed smile. frozen_spot = quotes still priced at an old spot."""
    def fwd(x): return x * math.exp(R * T)
    def iv_at(K, F): k = math.log(K / F); return 0.14 - 0.25 * k + 1.5 * k * k
    F = fwd(frozen_spot or S)
    rows = []
    for K in (strikes or range(23500, 24501, 50)):
        def side(cp):
            p = g.black76(F, K, T, R, iv_at(K, F), cp)
            if perturb == (K, cp):
                p *= mult
            if perturbs and (K, cp) in perturbs:
                p *= perturbs[(K, cp)]
            return {"instrument_key": f"X|{K}{cp}",
                    "market_data": {"ltp": p, "oi": 50000, "volume": 100, "bid_qty": QTY.get("bid", 5000),
                                    "ask_qty": QTY.get("ask", 5000),
                                    "bid_price": round(p * 0.998 / 0.05) * 0.05,
                                    "ask_price": round(p * 1.002 / 0.05 + 0.5) * 0.05}}
        rows.append({"strike_price": K, "underlying_spot_price": S,
                     "call_options": side("CE"), "put_options": side("PE")})
    return rows

class Harness:
    def __init__(self, mp, tmp):
        self.msgs, self.rows, self.rv = [], None, 0.14
        mp.setattr(g, "telegram", lambda t: self.msgs.append(t))
        mp.setattr(g, "nearest_expiry", lambda k: "2026-12-19")
        mp.setattr(g, "years_to_expiry", lambda e: T)
        mp.setattr(g, "realised_vol", lambda k: self.rv)
        mp.setattr(g, "api_get", lambda p, q: self.rows)
        mp.setattr(g, "DATA_DIR", str(tmp))
        for d in (g.open_signals, g.snaps, g.cooldown_until, g.stats, g.last_S, g.CONTRACTS, g.liq_hot):
            d.clear()
        QTY.clear()
        g.LOT_SIZE.clear(); g.LOT_SIZE["NIFTY"] = 75          # 5,000 units = 66 lots
        g.liq_score.clear()
        mp.setattr(g, "CONFIRM", False)               # confirmation has its own tests
        mp.setattr(g, "ENTRY_HOLD_SEC", 0); mp.setattr(g, "ENTRY_MIN_OBS", 1)   # holds have their own tests
        mp.setattr(g, "MIN_HOLD_SEC", 0); g.pending.clear(); g.stale_ref.clear()
        mp.setattr(g, "ASTRO_MODE", "off")            # astro has its own tests (real clock would make others flaky)
        g.alert_state.update({"date": "", "n": 0, "last": 0.0})
        mp.setattr(g, "MIN_ALERT_GAP_SEC", 0)
        g.stats.update({"BUY": 0, "EXIT": 0})
        mp.setattr(g, "STATE_FILE", str(tmp / "state" / "state.json"))
        mp.setattr(g, "RISK_FILE", str(tmp / "state" / "risk.json"))
        g.live_state.update({"seen": True, "last_change": __import__("time").time()})  # pretend market is live
    def scan(self, rows):
        self.rows = rows
        g.scan("NIFTY", "NSE_INDEX|Nifty 50")
    @property
    def last(self): return self.msgs[-1] if self.msgs else ""

@pytest.fixture
def h(monkeypatch, tmp_path):
    return Harness(monkeypatch, tmp_path)


@pytest.fixture
def ex(h, monkeypatch):
    from test_feed import FakeExchange
    e = FakeExchange()
    g.CONTRACTS["NIFTY"] = {"expiry": "2026-12-19",
                            "strikes": [(float(k), f"X|{k}CE", f"X|{k}PE") for k in range(23500, 24501, 50)]}
    monkeypatch.setattr(g, "fetch_quotes", e.quotes)
    e.h = h
    return e


@pytest.fixture(autouse=True)
def no_holds(monkeypatch):
    """Most tests want instant alerts / instant exits; the hold tests switch the holds back on themselves."""
    monkeypatch.setattr(g, "ENTRY_HOLD_SEC", 0); monkeypatch.setattr(g, "ENTRY_MIN_OBS", 1)
    monkeypatch.setattr(g, "MIN_HOLD_SEC", 0)
