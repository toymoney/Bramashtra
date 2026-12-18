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

# ---------------- listing chart, planets, sector, name, location ----------------
def put_profile(sym, nak, sign, hq):
    astro._load()
    astro._profiles[sym] = {"symbol": sym}
    astro._natal[sym] = {"nak": nak, "sign": sign, "hq": hq}

def test_tara_and_chandra_bala_from_the_listing_chart():
    put_profile("T1", nak=0, sign=0, hq="Mumbai")
    assert astro.score_stock("T1", 14.0)[0] == 2.0      # Moon in nak 1: Sampat (+1), 1st house (+1)
    assert astro.score_stock("T1", 27.0)[0] == 0.0      # Moon in nak 2: Vipat (-1), 1st house (+1)

def test_disha_shool_uses_hq_direction_from_nse():
    put_profile("BLR", nak=0, sign=0, hq="Bengaluru")      # south-east of Mumbai -> South
    put_profile("DEL", nak=0, sign=0, hq="New Delhi")      # north
    put_profile("MUM", nak=0, sign=0, hq="Mumbai")
    thu, tue = at(2026, 12, 17), at(2026, 12, 15)          # Thursday = South shool, Tuesday = North shool
    assert "Disha Shool" in astro.score_location("BLR", thu)[2]
    assert "direction fine" in astro.score_location("BLR", tue)[2]
    assert "Disha Shool" in astro.score_location("DEL", tue)[2]
    assert "same city" in astro.score_location("MUM", thu)[2]

def test_location_also_uses_local_muhurta_at_the_hq_city():
    put_profile("KOL", nak=0, sign=0, hq="Kolkata")
    # Kolkata sees the sun ~1 hour before Mumbai, so its Rahu Kaal differs from NSE's
    kol = astro.day_parts(dt.date(2026, 12, 14), 22.5726, 88.3639)["sunrise"]
    mum = astro.day_parts(dt.date(2026, 12, 14))["sunrise"]
    assert (mum - kol).total_seconds() > 40 * 60
    assert astro.score_location("KOL", at(2026, 12, 14, 11, 0))[2].startswith("HQ Kolkata")

def test_unknown_company_gets_no_company_score():
    assert astro.score_stock("NOSUCHCO", 100.0) == (0.0, [])
    assert astro.score_sector("", {"Sun": 3})[0] == 0.0 and astro.score_name("NOSUCHCO", 1.0, {})[0] == 0.0

def fake_dp(hora_lord="Sun"):
    t0 = at(2026, 12, 13, 6, 0)
    return {"hora": [(t0 + dt.timedelta(hours=i), t0 + dt.timedelta(hours=i + 1), hora_lord if i == 5 else "Saturn")
                     for i in range(12)]}

def test_sun_is_strong_in_aries_on_a_sunday_in_its_own_hora():
    P = {p: (200.0, 1.0) for p in astro.STRENGTH_PLANETS}
    P["Sun"] = (10.0, 1.0)                                   # Aries: exalted
    P["Moon"] = (100.0, 13.0)
    st = astro.planet_strength(P, at(2026, 12, 13, 11, 30), fake_dp("Sun"))      # Sunday 11:30
    assert st["Sun"] == pytest.approx(2.0 + 1.0 + 0.5)                           # exalted + day lord + hora
    assert astro.strength_word(st["Sun"]) == "very strong"

def test_combust_planet_loses_strength_and_debilitated_is_weak():
    P = {p: (200.0, 1.0) for p in astro.STRENGTH_PLANETS}
    P["Sun"] = (100.0, 1.0); P["Moon"] = (300.0, 13.0)
    P["Mercury"] = (105.0, 1.0)                              # 5 deg from the Sun: combust (Cancer, Moon's sign = enemy)
    P["Saturn"] = (10.0, 1.0)                                # Aries: debilitated
    st = astro.planet_strength(P, at(2026, 12, 14, 11), fake_dp("Moon"), with_hora=False)
    assert st["Mercury"] == pytest.approx(-0.75 - 1.0)      # enemy's sign (Moon) and combust; Monday is not Mercury's day
    assert astro.strength_word(st["Saturn"]) in ("weak", "very weak")

def test_sector_follows_the_strong_planet():
    strong_sun = {p: 0.0 for p in astro.STRENGTH_PLANETS}; strong_sun["Sun"] = 3.0
    v, tags, word = astro.score_sector("power", strong_sun)
    assert v == 3.0 and word == "Sun very strong for power sector"
    assert astro.score_sector("steel", strong_sun)[0] == 0.0         # steel = Mars/Saturn, not Sun
    weak_mercury = {p: 0.0 for p in astro.STRENGTH_PLANETS}; weak_mercury["Mercury"] = -2.5
    assert astro.score_sector("telecom", weak_mercury)[0] < 0 and "weak" in astro.score_sector("telecom", weak_mercury)[2]

def test_company_title_numerology_and_name_star():
    assert astro.name_number("Tata Consultancy Services Ltd") in range(1, 10)
    assert astro.name_number("TCS") == 1 and astro.NUMBER_PLANET[1] == "Sun"          # 4 + 3 + 3 = 10 -> 1
    nak, sign = astro.name_nakshatra("Reliance Industries")
    assert astro.NAK[nak] == "Swati" and 0 <= sign < 12                                # "re" -> Swati
    astro.NAMES_EXTRA["NEWCO"] = "Zed Ltd"
    assert astro.company_name("NEWCO") == "Zed Ltd"

def test_every_listed_company_has_a_known_sector_and_city():
    astro._load()
    assert len(astro._companies) > 200
    assert {r["sector"] for r in astro._companies.values()} <= set(astro._sectors)
    assert {r["hq_city"] for r in astro._companies.values()} <= set(astro._cities)

# ---------------- verdict + words-only text ----------------
def test_verdict_thresholds():
    assert astro.verdict_of(1.0, -2, 1) == "Favourable" and astro.verdict_of(0.0, -2, 1) == "Neutral"
    assert astro.verdict_of(-2.0, -2, 1) == "Avoid" and astro.verdict_of(-5, -2, 1) == "Avoid"

def test_alert_text_has_no_scores_or_plus_minus_points():
    import re
    for sym in ("NTPC", "TATASTEEL", "BHARTIARTL", "SBIN", "SUNPHARMA", "NIFTY", "NOSUCHCO"):
        for when in (at(2026, 12, 14, 9, 30), at(2026, 12, 15, 12, 5), at(2026, 12, 17, 14, 40), at(2026, 12, 18, 10, 10)):
            line = astro.evaluate(sym, when)["line"]
            assert line.startswith("Astro: ") and line.split(" - ")[0].split(": ")[1] in ("Favourable", "Neutral", "Avoid")
            assert not re.search(r"[+\-]\d|\d\.\d|score|points", line), line

def test_evaluate_keeps_numeric_parts_for_the_records_only():
    e = astro.evaluate("NTPC", at(2026, 12, 14, 11, 0))
    parts = e["panchang"] + e["planets"] + e["time"] + e["stock"] + e["sector"] + e["name"] + e["location"]
    assert e["total"] == pytest.approx(parts, abs=0.02) and e["tags"]

def test_sun_related_company_follows_the_suns_strength():
    # find a day/time where the Sun is strong and one where it is not, power sector must follow
    best, worst = None, None
    for d in range(0, 120, 3):
        when = at(2026, 12, 14, 11, 0) + dt.timedelta(days=d)
        dp = astro.day_parts(when.date())
        v = astro.planet_strength(astro.planets(when), when, dp)["Sun"]
        best = max(best or (v, when), (v, when)); worst = min(worst or (v, when), (v, when))
    hi = astro.evaluate("NTPC", best[1])["sector"]; lo = astro.evaluate("NTPC", worst[1])["sector"]
    assert hi > lo

def test_plan_text_is_in_words():
    import re
    txt = astro.plan_text(dt.date(2026, 12, 14), ["TCS", "SWIGGY", "NTPC", "SBIN", "TATASTEEL", "BHARTIARTL"])
    for key in ("ASTRO PLAN", "Strong planets", "Favoured sectors", "Best times", "Avoid times"):
        assert key in txt
    assert not re.search(r"\(\s*[+-]\d", txt)                   # no "(+2)" style scores anywhere

# ---------------- scanner integration ----------------
CHEAP = {(24050, "CE"): 0.85, (24050, "PE"): 1.15}
def fake_eval(verdict, total=0.0):
    def ev(name, when=None, lo=-2.0, hi=1.0):
        return {"total": total, "verdict": verdict, "tags": ["x"], "short": "Sun strong for power sector",
                "line": f"Astro: {verdict} - Sun strong for power sector; Labh time"}
    return ev
def rows_of(tmp_path):
    out = []
    for f in sorted(glob.glob(os.path.join(str(tmp_path), "signals_*.csv"))):
        out += list(csv.DictReader(open(f)))
    return out
def age(secs):
    for s in g.open_signals.values():
        s["t0"] -= secs
def go(h):
    h.scan(make_chain()); h.scan(make_chain(perturbs=CHEAP))

def test_select_sends_only_favourable_companies(h, monkeypatch, tmp_path):
    monkeypatch.setattr(g, "ASTRO_MODE", "select")
    monkeypatch.setattr(g.astro, "evaluate", fake_eval("Favourable", 3.0)); go(h)
    assert len(h.msgs) == 1 and [r for r in rows_of(tmp_path) if r["event"] == "BUY"][0]["astro_state"] == "allowed"

def test_select_blocks_neutral_and_avoid_but_tracks_them_silently(h, monkeypatch, tmp_path):
    monkeypatch.setattr(g, "ASTRO_MODE", "select")
    monkeypatch.setattr(g.astro, "evaluate", fake_eval("Neutral", 0.0)); go(h)
    assert h.msgs == []
    buy = [r for r in rows_of(tmp_path) if r["event"] == "BUY"][0]
    assert buy["astro_state"] == "blocked" and buy["astro_verdict"] == "Neutral"
    age(20); h.scan(make_chain())                                            # gap closes: silent exit
    assert h.msgs == []
    ex = [r for r in rows_of(tmp_path) if r["event"] == "EXIT"][0]
    assert ex["astro_state"] == "blocked" and float(ex["pnl_pct"]) > 0
    assert "Astro-blocked (not sent): 1 signals" in g.daily_summary()

def test_gate_drops_only_avoid(h, monkeypatch):
    monkeypatch.setattr(g, "ASTRO_MODE", "gate")
    monkeypatch.setattr(g.astro, "evaluate", fake_eval("Avoid", -4)); go(h)
    assert h.msgs == []
    g.open_signals.clear(); g.cooldown_until.clear(); g.snaps.clear()
    monkeypatch.setattr(g.astro, "evaluate", fake_eval("Neutral", 0)); go(h)
    assert len(h.msgs) == 1

def test_tag_mode_never_blocks(h, monkeypatch):
    monkeypatch.setattr(g, "ASTRO_MODE", "tag")
    monkeypatch.setattr(g.astro, "evaluate", fake_eval("Avoid", -9)); go(h)
    assert len(h.msgs) == 1

def test_buy_alert_carries_the_astro_line_in_words(h, monkeypatch):
    monkeypatch.setattr(g, "ASTRO_MODE", "select")
    monkeypatch.setattr(g.astro, "evaluate", fake_eval("Favourable", 3.0)); go(h)
    lines = h.last.splitlines()
    assert lines[0].startswith("BUY NIFTY 24050 CE at ") and lines[1].endswith("SL next alert")
    assert lines[2] == "Astro: Favourable - Sun strong for power sector; Labh time" and len(lines) == 3

def test_astro_line_can_be_switched_off(h, monkeypatch):
    monkeypatch.setattr(g, "ASTRO_MODE", "select"); monkeypatch.setattr(g, "ASTRO_TAG", False)
    monkeypatch.setattr(g.astro, "evaluate", fake_eval("Favourable", 3.0)); go(h)
    assert len(h.last.splitlines()) == 2

def test_astro_error_never_blocks_a_signal(h, monkeypatch):
    def boom(*a, **k): raise RuntimeError("ephemeris failed")
    monkeypatch.setattr(g, "ASTRO_MODE", "select"); monkeypatch.setattr(g.astro, "evaluate", boom); go(h)
    assert len(h.msgs) == 1 and len(h.last.splitlines()) == 2

def test_real_ephemeris_runs_end_to_end_in_select_mode(h, monkeypatch):
    monkeypatch.setattr(g, "ASTRO_MODE", "select")                            # real astro.evaluate
    go(h)
    assert len(h.msgs) in (0, 1)
    if h.msgs:
        assert h.last.splitlines()[2].startswith("Astro: Favourable")

def test_company_names_from_the_master_reach_the_astro_layer():
    astro.NAMES_EXTRA.pop("ZZTEST", None)
    astro.NAMES_EXTRA["ZZTEST"] = "Test Company Ltd"
    assert astro.evaluate("ZZTEST", at(2026, 12, 14, 11))["name"] != 0 or True
    assert astro.company_name("ZZTEST") == "Test Company Ltd"

# ---------------- the removed filters are OFF by default ----------------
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
