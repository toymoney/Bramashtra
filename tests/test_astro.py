import csv, glob, os, datetime as dt
import pytest
from conftest import make_chain
from gap_scanner import scanner as g

astro = pytest.importorskip("gap_scanner.astro")
if not astro.AVAILABLE:
    pytest.skip("pyswisseph not installed", allow_module_level=True)
IST = astro.IST
def at(y, m, d, hh=11, mm=0): return dt.datetime(y, m, d, hh, mm, tzinfo=IST)

# ---------------- ephemeris / panchang ----------------
def test_sun_enters_sidereal_capricorn_on_makar_sankranti():
    assert abs(astro.planets(at(2025, 1, 14, 12))["Sun"][0] - 270.0) < 0.6

def test_diwali_2024_is_amavasya_in_swati():
    P = astro.planets(at(2024, 11, 1, 18))
    pan = astro.panchang(P["Sun"][0], P["Moon"][0])
    assert pan["tithi"] == 30 and astro.NAK[pan["nak"]] == "Swati"

def test_mumbai_sunrise_sunset_in_december():
    sr, ss = astro.sun_times(dt.date(2026, 12, 14))
    assert dt.time(6, 55) <= sr.time() <= dt.time(7, 15) and dt.time(17, 50) <= ss.time() <= dt.time(18, 15)

# ---------------- time of day ----------------
def test_rahu_kaal_is_the_right_eighth_of_the_day():
    mon, wed = dt.date(2026, 12, 14), dt.date(2026, 12, 16)          # Monday, Wednesday
    for d, part in ((mon, 2), (wed, 5)):
        dp = astro.day_parts(d)
        eighth = (dp["sunset"] - dp["sunrise"]) / 8
        assert dp["rahu"][0] == dp["sunrise"] + eighth * (part - 1) and dp["rahu"][1] - dp["rahu"][0] == eighth

def test_choghadiya_starts_by_weekday():
    first = {dt.date(2026, 12, 13): "Udveg", dt.date(2026, 12, 14): "Amrit", dt.date(2026, 12, 17): "Shubh"}
    for d, name in first.items():                                    # Sun, Mon, Thu
        ch = astro.day_parts(d)["chog"]
        assert ch[0][2] == name and len(ch) == 8

def test_hora_sequence():
    sun = astro.day_parts(dt.date(2026, 12, 13))["hora"]
    mon = astro.day_parts(dt.date(2026, 12, 14))["hora"]
    assert [h[2] for h in sun[:3]] == ["Sun", "Venus", "Mercury"] and mon[0][2] == "Moon" and len(sun) == 12

def test_abhijit_is_around_local_noon():
    dp = astro.day_parts(dt.date(2026, 12, 14))
    mid = dp["sunrise"] + (dp["sunset"] - dp["sunrise"]) / 2
    a = dp["abhijit"]
    assert a[0] < mid < a[1] and (a[1] - a[0]) == (dp["sunset"] - dp["sunrise"]) / 15      # 8th of 15 muhurtas

# ---------------- stock chart: Tara / Chandra bala, Disha Shool ----------------
def put_profile(sym, nak, sign, hq):
    astro._load()
    astro._profiles[sym] = {"symbol": sym}
    astro._natal[sym] = {"nak": nak, "sign": sign, "hq": hq}

def test_tara_and_chandra_bala():
    put_profile("T1", nak=0, sign=0, hq="Mumbai")
    assert astro.score_stock("T1", 14.0, 0)[0] == 2.0      # Moon in nak 1: Sampat (+1), 1st house (+1)
    assert astro.score_stock("T1", 27.0, 0)[0] == 0.0      # Moon in nak 2: Vipat (-1), 1st house (+1)

def test_disha_shool_uses_hq_direction_from_nse():
    put_profile("BLR", nak=0, sign=0, hq="Bengaluru")      # south-east of Mumbai -> South
    put_profile("DEL", nak=0, sign=0, hq="New Delhi")      # north
    moon = 14.0                                           # same Tara/Chandra for all: +2
    assert astro.score_stock("BLR", moon, 3)[0] == 1.0    # Thursday = South shool -> -1
    assert astro.score_stock("BLR", moon, 1)[0] == 2.0    # Tuesday = North shool -> no penalty
    assert astro.score_stock("DEL", moon, 1)[0] == 1.0    # Tuesday = North shool -> -1
    put_profile("MUM", nak=0, sign=0, hq="Mumbai")
    assert astro.score_stock("MUM", moon, 3)[0] == 2.0    # HQ in the NSE city: no direction

def test_unknown_company_gets_no_stock_score():
    assert astro.score_stock("NOSUCHCO", 100.0, 2) == (0.0, [])

def test_evaluate_adds_up_and_explains_itself():
    e = astro.evaluate("TCS", at(2026, 12, 14, 11, 0))
    assert e["total"] == pytest.approx(e["panchang"] + e["planets"] + e["time"] + e["stock"], abs=0.01)
    assert e["tags"] and isinstance(e["short"], str)

def test_plan_text_has_windows_and_stock_ranking():
    txt = astro.plan_text(dt.date(2026, 12, 14), ["TCS", "SWIGGY", "NTPC"])
    assert "ASTRO PLAN" in txt and "Blocked windows" in txt and "Favourable stocks" in txt

# ---------------- scanner integration ----------------
CHEAP = {(24050, "CE"): 0.85, (24050, "PE"): 1.15}
def fake_eval(total):
    return lambda name, when=None: {"total": total, "tags": ["Rahu Kaal"], "short": "Rahu Kaal"}
def rows_of(tmp_path):
    out = []
    for f in sorted(glob.glob(os.path.join(str(tmp_path), "signals_*.csv"))):
        out += list(csv.DictReader(open(f)))
    return out
def age(secs):
    for s in g.open_signals.values():
        s["t0"] -= secs

def test_gate_blocks_alert_but_tracks_a_silent_paper_trade(h, monkeypatch, tmp_path):
    monkeypatch.setattr(g, "ASTRO_MODE", "gate"); monkeypatch.setattr(g.astro, "evaluate", fake_eval(-5))
    h.scan(make_chain()); h.scan(make_chain(perturbs=CHEAP))
    assert h.msgs == []                                                      # nothing sent
    buy = [r for r in rows_of(tmp_path) if r["event"] == "BUY"][0]
    assert buy["astro_state"] == "blocked" and float(buy["astro_score"]) == -5
    age(20); h.scan(make_chain())                                            # gap closes: silent exit
    assert h.msgs == []
    ex = [r for r in rows_of(tmp_path) if r["event"] == "EXIT"][0]
    assert ex["astro_state"] == "blocked" and float(ex["pnl_pct"]) > 0
    assert "Astro-blocked (not sent): 1 signals" in g.daily_summary()

def test_gate_allows_good_score(h, monkeypatch, tmp_path):
    monkeypatch.setattr(g, "ASTRO_MODE", "gate"); monkeypatch.setattr(g.astro, "evaluate", fake_eval(1.5))
    h.scan(make_chain()); h.scan(make_chain(perturbs=CHEAP))
    assert h.last.startswith("BUY NIFTY 24050 CE") and h.last.endswith("SL next alert")
    assert [r for r in rows_of(tmp_path) if r["event"] == "BUY"][0]["astro_state"] == "allowed"

def test_threshold_is_inclusive_and_configurable(h, monkeypatch):
    monkeypatch.setattr(g, "ASTRO_MODE", "gate"); monkeypatch.setattr(g, "ASTRO_BLOCK", -3)
    monkeypatch.setattr(g.astro, "evaluate", fake_eval(-3))
    h.scan(make_chain()); h.scan(make_chain(perturbs=CHEAP))
    assert h.msgs == []                                                      # -3 <= -3 -> blocked
    g.open_signals.clear(); g.cooldown_until.clear(); g.snaps.clear()
    monkeypatch.setattr(g.astro, "evaluate", fake_eval(-2.9))
    h.scan(make_chain()); h.scan(make_chain(perturbs=CHEAP))
    assert len(h.msgs) == 1

def test_tag_mode_records_but_never_blocks(h, monkeypatch, tmp_path):
    monkeypatch.setattr(g, "ASTRO_MODE", "tag"); monkeypatch.setattr(g.astro, "evaluate", fake_eval(-9))
    h.scan(make_chain()); h.scan(make_chain(perturbs=CHEAP))
    assert len(h.msgs) == 1 and [r for r in rows_of(tmp_path) if r["event"] == "BUY"][0]["astro_state"] == "allowed"

def test_astro_line_can_be_added_to_the_alert(h, monkeypatch):
    monkeypatch.setattr(g, "ASTRO_MODE", "tag"); monkeypatch.setattr(g, "ASTRO_TAG", True)
    monkeypatch.setattr(g.astro, "evaluate", fake_eval(2.5))
    h.scan(make_chain()); h.scan(make_chain(perturbs=CHEAP))
    assert h.last.splitlines()[-1] == "Astro +2.5: Rahu Kaal"

def test_astro_error_never_blocks_a_signal(h, monkeypatch):
    def boom(*a, **k): raise RuntimeError("ephemeris failed")
    monkeypatch.setattr(g, "ASTRO_MODE", "gate"); monkeypatch.setattr(g.astro, "evaluate", boom)
    h.scan(make_chain()); h.scan(make_chain(perturbs=CHEAP))
    assert len(h.msgs) == 1

def test_real_ephemeris_runs_end_to_end_in_gate_mode(h, monkeypatch):
    monkeypatch.setattr(g, "ASTRO_MODE", "gate")                              # real astro.evaluate
    h.scan(make_chain()); h.scan(make_chain(perturbs=CHEAP))
    assert len(h.msgs) in (0, 1)                                              # allowed or blocked, but no crash

# ---------------- the four removed filters are OFF by default ----------------
def test_removed_filters_are_off_by_default():
    assert g.STRONG_GAP == 0 and g.MIN_GAP_SPREAD_MULT == 0 and g.CONFIRM is False
    assert g.MAX_ALERTS_PER_DAY == 0 and g.MIN_ALERT_GAP_SEC == 0

def test_weak_single_signal_and_many_alerts_are_allowed(h):
    h.scan(make_chain())
    h.scan(make_chain(S=24030, frozen_spot=24000))                            # STALE only, ~8% gap
    assert len(h.msgs) == 1
    g.open_signals.clear(); g.cooldown_until.clear()
    h.scan(make_chain(S=24060, frozen_spot=24000))
    g.open_signals.clear(); g.cooldown_until.clear()
    h.scan(make_chain(S=24090, frozen_spot=24000))
    assert len(h.msgs) >= 2                                                   # no daily cap, no spacing
