"""
Vedic-astrology (panchang) overlay for the option-gap scanner.

IMPORTANT: nothing in this file is evidence-based. There is no demonstrated link between planetary positions and
whether a mispriced option converges. It is implemented as a transparent, switchable rule set (ASTRO_MODE) and every
alert is recorded with its astro score, so your own records can show whether it helps.

Inputs   : Swiss Ephemeris (sidereal / Lahiri), NSE location (BKC, Mumbai), company listing date + HQ city
           (gap_scanner/astro_data/company_profiles.csv, cities.csv).
Scores   : panchang (tithi, nakshatra class, yoga, karana, Sarvartha Siddhi, Panchak)
           + planets (Mercury retrograde, Moon with Saturn / Rahu-Ketu / Jupiter, Moon sign dignity)
           + time of day (Rahu Kaal, Yamaganda, Gulika, Abhijit muhurta, Choghadiya, planetary Hora)
           + stock (Tara Bala and Chandra Bala from the company's listing chart, Disha Shool of the HQ direction).
CLI      : python -m gap_scanner.astro [YYYY-MM-DD] [SYMBOL ...]
"""
import csv, math, os, sys, datetime as dt

try:
    import swisseph as swe
except ImportError:                      # the scanner still runs, the astro layer is just off
    swe = None
AVAILABLE = swe is not None

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
NSE = (19.0644, 72.8652)                 # lat, lon: Exchange Plaza, Bandra Kurla Complex, Mumbai
HERE = os.path.dirname(os.path.abspath(__file__))
FLAGS = 0
if AVAILABLE:
    swe.set_sid_mode(swe.SIDM_LAHIRI)
    FLAGS = swe.FLG_SIDEREAL | swe.FLG_MOSEPH | swe.FLG_SPEED

NAK = ["Ashwini", "Bharani", "Krittika", "Rohini", "Mrigashira", "Ardra", "Punarvasu", "Pushya", "Ashlesha",
       "Magha", "Purva Phalguni", "Uttara Phalguni", "Hasta", "Chitra", "Swati", "Vishakha", "Anuradha",
       "Jyeshtha", "Mula", "Purva Ashadha", "Uttara Ashadha", "Shravana", "Dhanishta", "Shatabhisha",
       "Purva Bhadrapada", "Uttara Bhadrapada", "Revati"]
YOGA = ["Vishkambha", "Priti", "Ayushman", "Saubhagya", "Shobhana", "Atiganda", "Sukarma", "Dhriti", "Shula",
        "Ganda", "Vriddhi", "Dhruva", "Vyaghata", "Harshana", "Vajra", "Siddhi", "Vyatipata", "Variyana",
        "Parigha", "Shiva", "Siddha", "Sadhya", "Shubha", "Shukla", "Brahma", "Indra", "Vaidhriti"]
BAD_YOGA = {0, 5, 8, 9, 12, 14, 16, 18, 26}
GOOD_YOGA = {15, 20}                                           # Siddhi, Siddha
KARANA_CYCLE = ["Bava", "Balava", "Kaulava", "Taitila", "Gara", "Vanija", "Vishti"]
SIGNS = ["Aries", "Taurus", "Gemini", "Cancer", "Leo", "Virgo", "Libra", "Scorpio", "Sagittarius",
         "Capricorn", "Aquarius", "Pisces"]

# nakshatra classes (classical muhurta grouping) -> score for starting a trade
NAK_CLASS = {}
for _cls, _idx in {"kshipra": (0, 7, 12), "mridu": (4, 26, 13, 16), "chara": (6, 14, 21, 22, 23),
                   "sthira": (3, 11, 20, 25), "ugra": (1, 9, 10, 19, 24), "mishra": (2, 15),
                   "tikshna": (5, 8, 17, 18)}.items():
    for _i in _idx:
        NAK_CLASS[_i] = _cls
CLASS_SCORE = {"kshipra": 1.5, "mridu": 1.0, "chara": 1.0, "sthira": 0.5, "mishra": 0.0, "ugra": -0.5,
               "tikshna": -1.5}
# weekday (Mon=0) -> nakshatras that make Sarvartha Siddhi yoga
SARVARTHA = {0: {3, 4, 7, 16, 21}, 1: {0, 2, 8, 25}, 2: {3, 16, 12, 2, 4}, 3: {0, 6, 7, 16, 26},
             4: {0, 6, 16, 26, 21}, 5: {3, 14, 21}, 6: {12, 18, 11, 20, 25, 0, 7}}
TITHI_SCORE = {3: 1.0, 8: 1.0, 13: 1.0, 5: 0.5, 10: 0.5, 2: 0.5, 7: 0.5, 12: 0.5, 4: -1.0, 9: -1.0, 14: -1.0}

# day parts (1-based eighth of daylight), index = weekday Mon..Sun
RAHU = [2, 7, 5, 6, 4, 3, 8]
YAMA = [3, 2, 1, 7, 6, 5, 4]
GULIKA = [6, 5, 4, 3, 2, 1, 7]
CHOG_CYCLE = ["Udveg", "Chal", "Labh", "Amrit", "Kaal", "Shubh", "Rog"]
CHOG_FIRST = ["Amrit", "Rog", "Labh", "Shubh", "Chal", "Kaal", "Udveg"]      # Mon..Sun
CHOG_SCORE = {"Amrit": 1.5, "Shubh": 1.0, "Labh": 1.0, "Chal": 0.0, "Udveg": -1.0, "Rog": -1.0, "Kaal": -1.5}
HORA_ORDER = ["Sun", "Venus", "Mercury", "Moon", "Saturn", "Jupiter", "Mars"]
DAY_LORD = ["Moon", "Mars", "Mercury", "Jupiter", "Venus", "Saturn", "Sun"]     # Mon..Sun
HORA_SCORE = {"Jupiter": 1.0, "Venus": 1.0, "Mercury": 0.5, "Moon": 0.5, "Sun": 0.0, "Mars": -0.5, "Saturn": -1.0}
SHOOL_DIR = ["E", "N", "N", "S", "W", "E", "W"]                                # Mon..Sun
TARA_SCORE = {1: 0.0, 2: 1, 3: -1, 4: 1, 5: -1, 6: 1, 7: -1, 8: 1, 9: 1}
TARA_NAME = {1: "Janma", 2: "Sampat", 3: "Vipat", 4: "Kshema", 5: "Pratyari", 6: "Sadhaka", 7: "Vadha",
             8: "Mitra", 9: "Parama-mitra"}

# ---------------- ephemeris helpers ----------------
def _jd(t):
    u = t.astimezone(dt.timezone.utc)
    return swe.julday(u.year, u.month, u.day, u.hour + u.minute / 60 + u.second / 3600)

def _from_jd(j):
    y, mo, d, h = swe.revjul(j)
    return (dt.datetime(y, mo, d, tzinfo=dt.timezone.utc) + dt.timedelta(hours=h)).astimezone(IST)

def planets(when):
    jd = _jd(when)
    out = {}
    for name, body in (("Sun", swe.SUN), ("Moon", swe.MOON), ("Mars", swe.MARS), ("Mercury", swe.MERCURY),
                       ("Jupiter", swe.JUPITER), ("Venus", swe.VENUS), ("Saturn", swe.SATURN),
                       ("Rahu", swe.MEAN_NODE)):
        x = swe.calc_ut(jd, body, FLAGS)[0]
        out[name] = (x[0] % 360, x[3])
    out["Ketu"] = ((out["Rahu"][0] + 180) % 360, out["Rahu"][1])
    return out

def panchang(sun, moon):
    d = (moon - sun) % 360
    tithi = int(d // 12) + 1                                   # 1..30
    k = int(d // 6)                                            # 0..59
    if k == 0:
        karana = "Kinstughna"
    elif k >= 57:
        karana = ["Shakuni", "Chatushpada", "Naga"][k - 57]
    else:
        karana = KARANA_CYCLE[(k - 1) % 7]
    return {"tithi": tithi, "paksha": "Shukla" if tithi <= 15 else "Krishna",
            "nak": int(moon // (360 / 27)), "yoga": int(((sun + moon) % 360) // (360 / 27)), "karana": karana}

_sun_cache = {}
def sun_times(date, lat=NSE[0], lon=NSE[1]):
    key = (date, round(lat, 3), round(lon, 3))
    if key not in _sun_cache:
        start = dt.datetime(date.year, date.month, date.day, tzinfo=IST)
        j0 = _jd(start)
        rise = swe.rise_trans(j0, swe.SUN, swe.CALC_RISE, (lon, lat, 0), 1013.25, 15)[1][0]
        sset = swe.rise_trans(j0, swe.SUN, swe.CALC_SET, (lon, lat, 0), 1013.25, 15)[1][0]
        _sun_cache[key] = (_from_jd(rise), _from_jd(sset))
    return _sun_cache[key]

def day_parts(date, lat=NSE[0], lon=NSE[1]):
    sr, ss = sun_times(date, lat, lon)
    length = ss - sr
    eighth, wd = length / 8, date.weekday()
    part = lambda i: (sr + eighth * (i - 1), sr + eighth * i)
    first = CHOG_CYCLE.index(CHOG_FIRST[wd])
    lord = HORA_ORDER.index(DAY_LORD[wd])
    return {"sunrise": sr, "sunset": ss, "rahu": part(RAHU[wd]), "yama": part(YAMA[wd]), "gulika": part(GULIKA[wd]),
            "abhijit": (sr + length * 7 / 15, sr + length * 8 / 15),
            "chog": [(sr + eighth * i, sr + eighth * (i + 1), CHOG_CYCLE[(first + i) % 7]) for i in range(8)],
            "hora": [(sr + length / 12 * i, sr + length / 12 * (i + 1), HORA_ORDER[(lord + i) % 7])
                     for i in range(12)]}

def _in(t, window):
    return window[0] <= t < window[1]

# ---------------- scoring ----------------
def score_panchang(pan, wd, moon):
    s, tags = 0.0, []
    t = pan["tithi"]
    tp = ((t - 1) % 15) + 1
    v = -1.5 if t == 30 else TITHI_SCORE.get(tp, 0.0)
    s += v
    tags.append(f"{pan['paksha']} tithi {tp}" + (" (Amavasya)" if t == 30 else ""))
    cls = NAK_CLASS[pan["nak"]]
    s += CLASS_SCORE[cls]
    tags.append(f"Moon {NAK[pan['nak']]} ({cls})")
    if pan["nak"] in SARVARTHA[wd]:
        s += 1.5
        tags.append("Sarvartha Siddhi")
    y = pan["yoga"]
    if y in BAD_YOGA:
        s -= 1.0
    elif y in GOOD_YOGA:
        s += 1.0
    tags.append(f"yoga {YOGA[y]}")
    if pan["karana"] == "Vishti":
        s -= 1.5
        tags.append("Vishti (Bhadra)")
    elif pan["karana"] in ("Kinstughna", "Shakuni", "Chatushpada", "Naga"):
        s -= 0.5
    if moon >= 293 + 1 / 3:                                    # Dhanishta 2nd half .. Revati
        s -= 0.5
        tags.append("Panchak")
    return s, tags

def _sep(a, b):
    d = abs(a - b) % 360
    return min(d, 360 - d)

def score_planets(P):
    s, tags = 0.0, []
    moon = P["Moon"][0]
    if P["Mercury"][1] < 0:
        s -= 1.0
        tags.append("Mercury retrograde")
    if _sep(moon, P["Saturn"][0]) < 10:
        s -= 1.0
        tags.append("Moon-Saturn")
    if min(_sep(moon, P["Rahu"][0]), _sep(moon, P["Ketu"][0])) < 12:
        s -= 1.0
        tags.append("Moon near Rahu/Ketu")
    if _sep(moon, P["Jupiter"][0]) < 10:
        s += 1.0
        tags.append("Moon-Jupiter")
    sign = int(moon // 30)
    if sign in (1, 3):
        s += 0.5
    elif sign == 7:
        s -= 0.5
    tags.append(f"Moon in {SIGNS[sign]}")
    return s, tags

def score_time(t, dp):
    s, tags = 0.0, []
    if _in(t, dp["rahu"]):
        s -= 2.0
        tags.append("Rahu Kaal")
    if _in(t, dp["yama"]):
        s -= 1.0
        tags.append("Yamaganda")
    if _in(t, dp["gulika"]):
        s -= 1.0
        tags.append("Gulika")
    if _in(t, dp["abhijit"]):
        s += 1.5
        tags.append("Abhijit")
    for a, b, name in dp["chog"]:
        if a <= t < b:
            s += CHOG_SCORE[name]
            tags.append(name)
    for a, b, lord in dp["hora"]:
        if a <= t < b:
            s += HORA_SCORE[lord]
            tags.append(f"{lord} hora")
    return s, tags

# ---------------- company profile (listing chart + HQ) ----------------
_profiles, _cities, _natal = {}, {}, {}

def _load():
    if _profiles:
        return
    for row in csv.DictReader(open(os.path.join(HERE, "astro_data", "cities.csv"))):
        _cities[row["city"]] = (float(row["lat"]), float(row["lon"]))
    lines = [l for l in open(os.path.join(HERE, "astro_data", "company_profiles.csv")) if not l.startswith("#")]
    for row in csv.DictReader(lines):
        _profiles[row["symbol"].strip().upper()] = row

def distance_km(a, b):
    p1, p2 = math.radians(a[0]), math.radians(b[0])
    h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(b[1] - a[1]) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(h))

def bearing(a, b):
    p1, p2, dl = math.radians(a[0]), math.radians(b[0]), math.radians(b[1] - a[1])
    x = math.sin(dl) * math.cos(p2)
    y = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return (math.degrees(math.atan2(x, y)) + 360) % 360

def direction(b):
    return "N" if (b >= 315 or b < 45) else "E" if b < 135 else "S" if b < 225 else "W"

def natal(symbol):
    _load()
    sym = symbol.upper()
    if sym not in _profiles:
        return None
    if sym not in _natal:
        r = _profiles[sym]
        y, m, d = map(int, r["listing_date"].split("-"))
        hh, mm = map(int, (r.get("listing_time") or "10:00").split(":"))
        moon = planets(dt.datetime(y, m, d, hh, mm, tzinfo=IST))["Moon"][0]
        _natal[sym] = {"nak": int(moon // (360 / 27)), "sign": int(moon // 30), "hq": r.get("hq_city", "").strip()}
    return _natal[sym]

def score_stock(symbol, moon, wd):
    n = natal(symbol)
    if not n:
        return 0.0, []
    s, tags = 0.0, []
    count = ((int(moon // (360 / 27)) - n["nak"]) % 27) + 1
    tara = ((count - 1) % 9) + 1
    s += TARA_SCORE[tara]
    tags.append(f"Tara {TARA_NAME[tara]}")
    house = ((int(moon // 30) - n["sign"]) % 12) + 1             # today's Moon counted from the listing Moon
    if house in (1, 3, 6, 7, 10, 11):
        s += 1.0
    elif house in (4, 8, 12):
        s -= 1.0
    tags.append(f"Chandra bala house {house}")
    hq = _cities.get(n["hq"])
    if hq and distance_km(NSE, hq) > 50:
        if direction(bearing(NSE, hq)) == SHOOL_DIR[wd]:
            s -= 1.0
            tags.append(f"Disha Shool (HQ {n['hq']} is {SHOOL_DIR[wd]} of NSE)")
    return s, tags

# ---------------- public API ----------------
def evaluate(symbol, when=None):
    """Astro score for `symbol` at `when` (default now). Higher = more favourable."""
    if not AVAILABLE:
        raise RuntimeError("pyswisseph is not installed")
    when = when or dt.datetime.now(IST)
    P = planets(when)
    pan = panchang(P["Sun"][0], P["Moon"][0])
    wd = when.weekday()
    s1, t1 = score_panchang(pan, wd, P["Moon"][0])
    s2, t2 = score_planets(P)
    s3, t3 = score_time(when, day_parts(when.date()))
    s4, t4 = score_stock(symbol, P["Moon"][0], wd)
    return {"total": round(s1 + s2 + s3 + s4, 2), "panchang": s1, "planets": s2, "time": s3, "stock": s4,
            "tags": t1 + t2 + t3 + t4, "short": ", ".join(t3[:2] + t1[1:2] + t4[:1])}

def _windows(scores, label_ok):
    """Collapse [(time, score)] into contiguous windows where label_ok(score)."""
    out, start, last = [], None, None
    for t, sc in scores:
        if label_ok(sc):
            start = start or t
            last = t
        elif start:
            out.append((start, last)); start = None
    if start:
        out.append((start, last))
    return out

def plan_text(date, symbols=(), block=-2.0, top=5):
    """Pre-market plan: day character, best/avoid time windows inside 09:15-15:15, best/avoid stocks."""
    t0 = dt.datetime(date.year, date.month, date.day, 9, 15, tzinfo=IST)
    slots = [t0 + dt.timedelta(minutes=5 * i) for i in range(73)]            # 09:15 .. 15:15
    market = []
    for t in slots:
        P = planets(t)
        pan = panchang(P["Sun"][0], P["Moon"][0])
        s = score_panchang(pan, t.weekday(), P["Moon"][0])[0] + score_planets(P)[0] + \
            score_time(t, day_parts(date))[0]
        market.append((t, s))
    P = planets(t0)
    pan = panchang(P["Sun"][0], P["Moon"][0])
    day_tags = score_panchang(pan, date.weekday(), P["Moon"][0])[1][:3] + score_planets(P)[1][:2]
    close = dt.datetime(date.year, date.month, date.day, 15, 15, tzinfo=IST)
    fmt = lambda w: f"{w[0]:%H:%M}-{min(w[1] + dt.timedelta(minutes=5), close):%H:%M}"
    best = sorted(_windows(market, lambda x: x >= 2.0), key=lambda w: -(w[1] - w[0]).total_seconds())[:3]
    avoid = sorted(_windows(market, lambda x: x <= block), key=lambda w: -(w[1] - w[0]).total_seconds())[:3]
    lines = [f"ASTRO PLAN {date:%a %d-%b-%Y}", "Day: " + "; ".join(day_tags),
             "Best windows: " + (", ".join(fmt(w) for w in best) or "none above +2"),
             f"Blocked windows (score <= {block:g}): " + (", ".join(fmt(w) for w in avoid) or "none")]
    noon = dt.datetime(date.year, date.month, date.day, 12, 0, tzinfo=IST)
    ranked = []
    for sym in symbols:
        if natal(sym):
            ranked.append((score_stock(sym, planets(noon)["Moon"][0], date.weekday())[0], sym))
    if ranked:
        ranked.sort(reverse=True)
        lines.append("Favourable stocks: " + ", ".join(f"{s} ({v:+.0f})" for v, s in ranked[:top] if v > 0))
        lines.append("Avoid today: " + ", ".join(f"{s} ({v:+.0f})" for v, s in ranked[::-1][:top] if v < 0))
    else:
        lines.append("Stock ranking: no listing data in company_profiles.csv for the watched names.")
    return "\n".join(lines)

if __name__ == "__main__":
    day = dt.date.fromisoformat(sys.argv[1]) if len(sys.argv) > 1 and "-" in sys.argv[1] else dt.datetime.now(IST).date()
    syms = [a for a in sys.argv[1:] if "-" not in a]
    _load()
    print(plan_text(day, syms or list(_profiles)))
