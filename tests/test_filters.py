import json, time
import pytest
from conftest import make_chain, QTY
from gap_scanner import scanner as g
from test_feed import FakeExchange, U   # noqa: F401  (fixtures below reuse the fake exchange)

CHEAP = {(24050, "CE"): 0.85, (24050, "PE"): 1.15}

@pytest.fixture(autouse=True)
def strict_switches(monkeypatch):
    """These tests cover the OPTIONAL filters, so switch them on (they are all off by default)."""
    for k, v in (("MIN_LOTS", 3), ("LTP_BAND", 0.04), ("MAX_QUOTE_AGE_SEC", 20), ("EXIT_MIN_LOTS", 1)):
        monkeypatch.setattr(g, k, v)

def buy_with(h, **qty):
    QTY.update(qty)
    h.scan(make_chain()); h.scan(make_chain(perturbs=CHEAP))
    return h.msgs

# ---------- size filter: best bid AND best ask >= 3 lots (lot = 75 -> 225 units) ----------
def test_enough_size_on_both_sides_passes(h):
    assert len(buy_with(h, bid=225, ask=225)) == 1          # exactly 3 lots

def test_thin_ask_blocks_alert(h):
    assert buy_with(h, bid=5000, ask=150) == []             # 2 lots on the ask

def test_thin_bid_blocks_alert(h):
    assert buy_with(h, bid=150, ask=5000) == []             # 2 lots on the bid

def test_unknown_lot_size_blocks_alert_fail_closed(h):
    g.LOT_SIZE.clear()
    assert buy_with(h) == []

def test_min_lots_is_configurable(h, monkeypatch):
    monkeypatch.setattr(g, "MIN_LOTS", 1)
    assert len(buy_with(h, bid=75, ask=75)) == 1

def test_size_also_decides_which_names_are_hot(h):
    QTY.update(bid=100, ask=100)
    h.scan(make_chain())
    assert g.liq_hot["NIFTY"] is False
    QTY.update(bid=5000, ask=5000)
    h.scan(make_chain())
    assert g.liq_hot["NIFTY"] is True and g.liq_score["NIFTY"] > 3

# ---------- no price filter ----------
def test_there_is_no_minimum_premium_filter():
    assert not hasattr(g, "MIN_PREMIUM")

def test_cheap_option_can_alert(h):
    """A Rs 4-5 option is not excluded by any price rule (spread, size and gap rules still apply)."""
    ks = list(range(440, 561, 5))
    h.scan(make_chain(S=500, strikes=ks))
    h.scan(make_chain(S=500, strikes=ks, perturbs={(505, "CE"): 0.85, (505, "PE"): 1.15}))
    assert h.last.startswith("BUY NIFTY 505 CE at ")
    assert float(h.last.split(" at ")[1].split("\n")[0]) < 6          # below the old Rs 6 floor

# ---------- last-trade sanity (the "alert at target price" problem) ----------
def test_ask_far_below_last_trade_is_rejected_as_stale(h):
    h.scan(make_chain())
    rows = make_chain(perturbs=CHEAP)
    rows[11]["call_options"]["market_data"]["ltp"] *= 1.25      # trades already happened 25% above the ask
    h.scan(rows)
    assert h.msgs == []

def test_no_last_trade_means_no_alert(h):
    h.scan(make_chain())
    rows = make_chain(perturbs=CHEAP)
    rows[11]["call_options"]["market_data"]["ltp"] = 0
    h.scan(rows)
    assert h.msgs == []

def test_old_quote_timestamp_is_rejected(ex):
    g.run_cycle(U, 0)
    ex.set(perturbs=CHEAP, now_ts=lambda: "2020-01-01T10:00:00+05:30")
    g.run_cycle(U, 1)
    assert ex.h.msgs == []

# ---------- honest exit labels ----------
SIG = {"entry": 31.75, "fair0": 36.0, "target": 34.55, "entry_iv": 0.3, "opp": None}

def test_gap_closed_with_profit_is_not_called_target_hit():
    q = {"bid": 28.65, "ask": 28.8, "mid": 28.7}
    res = g.evaluate_exit({**SIG, "entry": 27.55, "target": 29.20}, q, None, 0.3, 28.9, held=40)
    assert res[0] == "GAP CLOSED"

def test_gap_closed_below_entry_is_an_sl_not_a_target():
    q = {"bid": 31.55, "ask": 31.7, "mid": 31.6}               # the TIINDIA case in the screenshot
    res = g.evaluate_exit(SIG, q, None, 0.3, 31.8, held=40)
    assert res[0] == "SL" and res[1] == "SL gap closed"

def test_target_hit_only_when_bid_reaches_target():
    q = {"bid": 34.6, "ask": 34.8, "mid": 34.7}
    assert g.evaluate_exit(SIG, q, None, 0.3, 40, held=40)[0] == "TARGET HIT"

def test_thin_bid_is_not_used_as_exit_price(h):
    h.scan(make_chain()); h.scan(make_chain(perturbs=CHEAP))
    for s in g.open_signals.values():
        s["t0"] -= 20
    QTY.update(bid=20)                                          # bid shows < 1 lot
    h.scan(make_chain())                                        # market caught up, but bid is an orphan
    assert len(h.msgs) == 1                                     # no exit alert yet
    QTY.update(bid=5000)
    h.scan(make_chain())
    assert h.last.startswith("GAP CLOSED")

# ---------- API budget ----------
def test_defaults_stay_below_the_reported_quote_limit():
    assert g.LIMIT_PER_30MIN <= 800 and g.LIMIT_PER_MIN <= 150 and g.LIMIT_PER_SEC <= 5

def test_limiter_window_survives_a_shift_change(h):
    now = time.time()
    g.limiter.calls.clear(); g.limiter.calls.extend([now - 100, now - 50, now - 5000])
    g.save_state()
    g.limiter.calls.clear()
    assert g.load_state()
    assert len(g.limiter.calls) == 2                            # the 5000-s-old call is dropped

def test_hot_names_are_capped_and_ranked_by_depth(monkeypatch):
    for n in "ABCD":
        g.CONTRACTS[n] = {"expiry": "2026-12-19", "strikes": []}
    g.CONTRACTS["NIFTY"] = g.CONTRACTS["A"]
    u = {n: n for n in ("NIFTY", "A", "B", "C", "D")}
    g.liq_hot.update({"A": True, "B": True, "C": True, "D": False})
    g.liq_score.update({"A": 5.0, "B": 40.0, "C": 12.0, "D": 90.0})
    monkeypatch.setattr(g, "MAX_HOT", 2)
    assert g.select_due(u, 1) == ["NIFTY", "B", "C"]            # D illiquid, A below the cap
    assert set(g.select_due(u, g.COLD_EVERY)) == {"NIFTY", "B", "C", "A", "D"}   # cold names get their turn


# ---------- defaults: ONLY the 7% gap filters entries ----------
def test_all_optional_filters_are_off_by_default(monkeypatch):
    for k, v in (("MIN_LOTS", 0), ("LTP_BAND", 0), ("MAX_QUOTE_AGE_SEC", 0), ("EXIT_MIN_LOTS", 0)):
        monkeypatch.setattr(g, k, v)
    assert g.MAX_SPREAD_PCT == 0 and g.MIN_OI == 0 and g.RV_FILTER is False and g.MAX_OPEN == 0
    assert g.STRONG_GAP == 0 and g.MIN_GAP_SPREAD_MULT == 0 and g.CONFIRM is False and g.THRESHOLD == 0.07

def test_thin_illiquid_option_still_alerts_when_filters_are_off(h, monkeypatch):
    for k, v in (("MIN_LOTS", 0), ("LTP_BAND", 0), ("MAX_QUOTE_AGE_SEC", 0), ("EXIT_MIN_LOTS", 0)):
        monkeypatch.setattr(g, k, v)
    g.LOT_SIZE.clear()                                  # lot size unknown: irrelevant now
    QTY.update(bid=1, ask=1)                            # one-unit depth
    h.scan(make_chain()); h.scan(make_chain(perturbs=CHEAP))
    assert len(h.msgs) == 1

def test_below_seven_percent_is_still_filtered(h, monkeypatch):
    for k, v in (("MIN_LOTS", 0), ("LTP_BAND", 0), ("MAX_QUOTE_AGE_SEC", 0)):
        monkeypatch.setattr(g, k, v)
    h.scan(make_chain()); h.scan(make_chain(perturbs={(24050, "CE"): 0.95}))
    assert h.msgs == []
