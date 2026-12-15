import math, time, datetime as dt
import pytest, requests
from conftest import make_chain, T, R
from gap_scanner import scanner as g

# ---------------- rate limiter / 429 ----------------
class Clock:
    def __init__(self, mp):
        self.t = 1000.0
        mp.setattr(g.time, "time", lambda: self.t)
        mp.setattr(g.time, "sleep", lambda s: setattr(self, "t", self.t + s))

def test_limiter_spaces_calls_per_second(monkeypatch):
    c = Clock(monkeypatch)
    lim = g.RateLimiter(2, 1000, 1000)
    start = c.t
    for _ in range(5):
        lim.acquire()
    assert c.t - start >= 2.0          # 2 per second -> 5 calls need >= 2 s

def test_limiter_respects_30_minute_budget(monkeypatch):
    c = Clock(monkeypatch)
    lim = g.RateLimiter(1000, 1000, 10)
    start = c.t
    for _ in range(11):
        lim.acquire()
    assert c.t - start >= 1800 - 1     # the 11th call has to wait for the window to slide

def test_429_raises_and_blocks_further_calls(monkeypatch):
    class R429:
        status_code = 429; headers = {"Retry-After": "7"}
    monkeypatch.setattr(g.requests, "get", lambda *a, **k: R429())
    monkeypatch.setattr(g, "limiter", g.RateLimiter(100, 1000, 1000))
    with pytest.raises(g.RateLimited):
        g.api_get("/option/chain", {})
    assert g.limiter.blocked_until - time.time() >= 19      # min 20 s back-off

def test_401_is_token_error(monkeypatch):
    class R401:
        status_code = 401; headers = {}
    monkeypatch.setattr(g.requests, "get", lambda *a, **k: R401())
    monkeypatch.setattr(g, "limiter", g.RateLimiter(100, 1000, 1000))
    with pytest.raises(g.TokenError):
        g.api_get("/x", {})

# ---------------- batched quotes ----------------
def fake_api(calls):
    def api(path, params):
        keys = params["instrument_key"].split(",")
        calls.append(keys)
        return {f"SEG:{k}": {"instrument_token": k, "last_price": 1.0,
                             "depth": {"buy": [{"price": 1.0}], "sell": [{"price": 1.1}]}} for k in keys}
    return api

def test_fetch_quotes_chunks_and_maps_by_instrument_token(monkeypatch):
    calls = []
    monkeypatch.setattr(g, "api_get", fake_api(calls))
    monkeypatch.setattr(g, "_chunk", [100])
    out = g.fetch_quotes([f"NSE_FO|{i}" for i in range(250)])
    assert [len(c) for c in calls] == [100, 100, 50] and len(out) == 250 and "NSE_FO|7" in out

def test_fetch_quotes_halves_chunk_when_url_too_long(monkeypatch):
    seen = []
    def api(path, params):
        keys = params["instrument_key"].split(",")
        seen.append(len(keys))
        if len(keys) > 60:
            resp = requests.Response(); resp.status_code = 414
            raise requests.HTTPError(response=resp)
        return {f"SEG:{k}": {"instrument_token": k} for k in keys}
    monkeypatch.setattr(g, "api_get", api)
    monkeypatch.setattr(g, "_chunk", [200])
    out = g.fetch_quotes([f"K|{i}" for i in range(200)])
    assert len(out) == 200 and g._chunk[0] <= 50 and seen[0] == 200

def test_window_plan_inner_both_legs_outer_otm_only():
    strikes = [(float(k), f"C{k}", f"P{k}") for k in range(23000, 25001, 50)]
    plan = g.window_plan({"strikes": strikes}, 24010)
    mid = [p for p in plan if abs(p[0] - 24000) <= 150]
    assert all(c and pe for _, c, pe in mid)                               # inner: both legs
    low = [p for p in plan if p[0] < 23800]; high = [p for p in plan if p[0] > 24200]
    assert low and all(c is None and pe for _, c, pe in low)               # below spot: puts only
    assert high and all(pe is None and c for _, c, pe in high)             # above spot: calls only
    assert sum((1 if c else 0) + (1 if pe else 0) for _, c, pe in plan) <= 22

def test_rows_from_quotes_reads_depth_top_of_book():
    q = {"C1": {"last_price": 5, "oi": 9, "volume": 3, "timestamp": "2026-12-14T10:00:00+05:30",
                "depth": {"buy": [{"price": 4.9}], "sell": [{"price": 5.1}]}}}
    rows = g.rows_from_quotes([(100.0, "C1", "P1")], q, 100.0)
    c = g.quote(rows[0]["call_options"])
    assert c["bid"] == 4.9 and c["ask"] == 5.1 and c["oi"] == 9 and rows[0]["put_options"] is None

# ---------------- end-to-end cycle on a fake exchange ----------------
class FakeExchange:
    """Serves documented-format full quotes built from the synthetic chain."""
    def __init__(self):
        self.S, self.perturbs, self.frozen = 24000, None, None
        self.now_ts = lambda: g.now_ist().isoformat()
        self.calls = 0
    def set(self, **kw):
        self.__dict__.update(kw)
    def quotes(self, keys):
        self.calls += 1
        rows = make_chain(S=self.S, perturbs=self.perturbs, frozen_spot=self.frozen)
        by_key = {}
        for rw in rows:
            for side in (rw["call_options"], rw["put_options"]):
                md = side["market_data"]
                by_key[side["instrument_key"]] = {
                    "instrument_token": side["instrument_key"], "last_price": md["ltp"], "oi": md["oi"],
                    "volume": md["volume"], "timestamp": self.now_ts(),
                    "depth": {"buy": [{"price": md["bid_price"]}], "sell": [{"price": md["ask_price"]}]}}
        by_key["IDX"] = {"instrument_token": "IDX", "last_price": self.S, "timestamp": self.now_ts()}
        return {k: by_key[k] for k in keys if k in by_key}

@pytest.fixture
def ex(h, monkeypatch):
    e = FakeExchange()
    g.CONTRACTS["NIFTY"] = {"expiry": "2026-12-19",
                            "strikes": [(float(k), f"X|{k}CE", f"X|{k}PE") for k in range(23500, 24501, 50)]}
    monkeypatch.setattr(g, "fetch_quotes", e.quotes)
    e.h = h
    return e

U = {"NIFTY": "IDX"}

def test_cycle_clean_market_no_alert(ex):
    ex.h.rows = None
    g.run_cycle(U, 0); g.run_cycle(U, 1)
    assert ex.h.msgs == []

def test_cycle_mispricing_gives_exact_alert(ex):
    g.run_cycle(U, 0)
    ex.set(perturbs={(24050, "CE"): 0.85, (24050, "PE"): 1.15})
    g.run_cycle(U, 1)
    assert ex.h.last.startswith("BUY NIFTY 24050 CE at ") and ex.h.last.endswith("SL next alert")
    assert len(ex.h.msgs) == 1

def test_cycle_uses_one_batch_not_one_call_per_name(ex):
    for k in ("RELIANCE", "TCS", "INFY"):
        g.CONTRACTS[k] = g.CONTRACTS["NIFTY"]
    u = {"NIFTY": "IDX", "RELIANCE": "IDX", "TCS": "IDX", "INFY": "IDX"}
    g.last_S.update({n: 24000 for n in u})
    g.run_cycle(u, 0)
    assert ex.calls == 1                       # 4 underlyings, ~21 keys each, a single request

def test_cycle_stale_spot_move(ex):
    g.run_cycle(U, 0)
    ex.set(S=24060, frozen=24000)              # spot moves, option quotes do not
    g.run_cycle(U, 1)
    assert ex.h.last.startswith("BUY NIFTY")

# ---------------- live confirmation ----------------
def test_confirmation_blocks_alert_when_live_ask_has_moved(ex, monkeypatch):
    monkeypatch.setattr(g, "CONFIRM", True)
    g.run_cycle(U, 0)
    ex.set(perturbs={(24050, "CE"): 0.85})
    real = ex.quotes
    def moving(keys):                          # the confirm call (2 keys) sees the ask already repaired
        if len(keys) == 2:
            out = real(keys)
            out[keys[0]]["depth"]["sell"][0]["price"] *= 1.20
            return out
        return real(keys)
    monkeypatch.setattr(g, "fetch_quotes", moving)
    g.run_cycle(U, 1)
    assert ex.h.msgs == []

def test_confirmation_passes_and_uses_live_ask(ex, monkeypatch):
    monkeypatch.setattr(g, "CONFIRM", True)
    g.run_cycle(U, 0)
    ex.set(perturbs={(24050, "CE"): 0.85})
    g.run_cycle(U, 1)
    assert ex.h.last.startswith("BUY NIFTY 24050 CE")

def test_confirmation_failure_means_no_alert(ex, monkeypatch):
    monkeypatch.setattr(g, "CONFIRM", True)
    g.run_cycle(U, 0)
    ex.set(perturbs={(24050, "CE"): 0.85})
    real = ex.quotes
    def flaky(keys):
        if len(keys) == 2:
            raise g.RateLimited(30)
        return real(keys)
    monkeypatch.setattr(g, "fetch_quotes", flaky)
    g.run_cycle(U, 1)
    assert ex.h.msgs == []

# ---------------- "few but best" ----------------
def test_daily_cap(ex, monkeypatch):
    monkeypatch.setattr(g, "MAX_ALERTS_PER_DAY", 1)
    g.run_cycle(U, 0)
    ex.set(perturbs={(24050, "CE"): 0.85}); g.run_cycle(U, 1)
    assert len(ex.h.msgs) == 1
    g.open_signals.clear(); g.cooldown_until.clear()
    ex.set(perturbs={(24100, "CE"): 0.85}); g.run_cycle(U, 2)
    assert len(ex.h.msgs) == 1                 # cap reached, no second alert

def test_spacing_between_alerts(ex, monkeypatch):
    monkeypatch.setattr(g, "MIN_ALERT_GAP_SEC", 60)
    g.run_cycle(U, 0)
    ex.set(perturbs={(24050, "CE"): 0.85}); g.run_cycle(U, 1)
    g.open_signals.clear(); g.cooldown_until.clear()
    ex.set(perturbs={(24100, "CE"): 0.85}); g.run_cycle(U, 2)
    assert len(ex.h.msgs) == 1

def test_single_weak_type_is_filtered_but_agreeing_types_pass(ex, monkeypatch):
    monkeypatch.setattr(g, "STRONG_GAP", 0.50)             # nothing single-type is "strong" any more
    g.run_cycle(U, 0)
    ex.set(S=24060, frozen=24000)                          # STALE only
    g.run_cycle(U, 1)
    assert ex.h.msgs == []
    g.snaps.clear(); g.run_cycle(U, 2)
    ex.set(S=24000, frozen=None, perturbs={(24050, "CE"): 0.85})   # SMILE + PARITY agree
    g.run_cycle(U, 3)
    assert ex.h.last.startswith("BUY NIFTY 24050 CE")

def test_wide_spread_option_is_skipped(h):
    rows = make_chain(perturbs={(24050, "CE"): 0.85})
    c = rows[11]["call_options"]["market_data"]
    c["bid_price"], c["ask_price"] = c["ask_price"] * 0.90, c["ask_price"]     # ~10% wide
    h.scan(make_chain()); h.scan(rows)
    assert h.msgs == []

def test_alert_cap_survives_shift_handover(h):
    g.alert_state.update({"date": g.now_ist().date().isoformat(), "n": 5, "last": 1.0})
    g.save_state(); g.alert_state.update({"n": 0}); assert g.load_state()
    assert g.alert_state["n"] == 5
