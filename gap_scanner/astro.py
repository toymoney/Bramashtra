"""
Vedic-astrology (panchang) overlay for the option-gap scanner.

IMPORTANT: nothing in this file is evidence-based. There is no demonstrated link between planetary positions and
whether a mispriced option converges. It is implemented as a transparent, switchable rule set (ASTRO_MODE) and every
alert is recorded with its astro score, so your own records can show whether it helps.

Inputs   : Swiss Ephemeris (sidereal / Lahiri), NSE location (BKC, Mumbai), company listing date + HQ city
           (gap_scanner/astro_data/company_profiles.csv, cities.csv).
Also     : sector <-> planet matching (a strong Sun favours power / oil & gas / PSU companies, etc.), the company's
           name (numerology + name nakshatra) and its HQ location (Disha Shool + local muhurta at the HQ city).
Options  : each option is analysed as a call or a put: the day's astro DIRECTION for that company (market mood +
           sector planet + the company's own Moon balas) must support the option (bullish -> CE, bearish -> PE),
           plus the strike's ruling planet and the expiry day's character.
Alerts   : shown in WORDS only (Favourable / Neutral / Avoid + reasons); numeric scores exist only in the CSV records.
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
_companies, _sectors = {}, {}
NAMES_EXTRA = {}          # symbol -> company name read from the Upstox instrument master

def _load():
    if _profiles and _companies:
        return
    for row in csv.DictReader(open(os.path.join(HERE, "astro_data", "cities.csv"))):
        _cities[row["city"]] = (float(row["lat"]), float(row["lon"]))
    lines = [l for l in open(os.path.join(HERE, "astro_data", "company_profiles.csv")) if not l.startswith("#")]
    for row in csv.DictReader(lines):
        _profiles[row["symbol"].strip().upper()] = row
    for row in csv.DictReader([l for l in open(os.path.join(HERE, "astro_data", "companies.csv")) if not l.startswith("#")]):
        _companies[row["symbol"].strip().upper()] = row
    for row in csv.DictReader([l for l in open(os.path.join(HERE, "astro_data", "sector_planets.csv")) if not l.startswith("#")]):
        _sectors[row["sector"].strip()] = (row["primary"].strip(), row["secondary"].strip())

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

def score_stock(symbol, moon, wd=None):
    """Listing chart: Tara Bala + Chandra Bala of today's Moon against the Moon at the company's listing."""
    n = natal(symbol)
    if not n:
        return 0.0, []
    return _bala(moon, n["nak"], n["sign"], "listing")

def _bala(moon, nak0, sign0, label):
    count = ((int(moon // (360 / 27)) - nak0) % 27) + 1
    tara = ((count - 1) % 9) + 1
    s = TARA_SCORE[tara]
    house = ((int(moon // 30) - sign0) % 12) + 1
    s += 1.0 if house in (1, 3, 6, 7, 10, 11) else -1.0 if house in (4, 8, 12) else 0.0
    return s, [f"{label}: Tara {TARA_NAME[tara]}", f"{label}: Chandra bala house {house}"]

# ---------------- planet strength, sector, name, location ----------------
SIGN_LORD = ["Mars", "Venus", "Mercury", "Moon", "Sun", "Mercury", "Venus", "Mars", "Jupiter", "Saturn", "Saturn",
             "Jupiter"]
EXALT = {"Sun": 0, "Moon": 1, "Mars": 9, "Mercury": 5, "Jupiter": 3, "Venus": 11, "Saturn": 6, "Rahu": 1}
DEBIL = {"Sun": 6, "Moon": 7, "Mars": 3, "Mercury": 11, "Jupiter": 9, "Venus": 5, "Saturn": 0, "Rahu": 7}
FRIENDS = {"Sun": {"Moon", "Mars", "Jupiter"}, "Moon": {"Sun", "Mercury"}, "Mars": {"Sun", "Moon", "Jupiter"},
           "Mercury": {"Sun", "Venus"}, "Jupiter": {"Sun", "Moon", "Mars"}, "Venus": {"Mercury", "Saturn"},
           "Saturn": {"Mercury", "Venus"}}
ENEMIES = {"Sun": {"Venus", "Saturn"}, "Moon": set(), "Mars": {"Mercury"}, "Mercury": {"Moon"},
           "Jupiter": {"Mercury", "Venus"}, "Venus": {"Sun", "Moon"}, "Saturn": {"Sun", "Moon", "Mars"}}
COMBUST_ORB = {"Moon": 12, "Mars": 17, "Mercury": 14, "Jupiter": 11, "Venus": 10, "Saturn": 15}
STRENGTH_PLANETS = ("Sun", "Moon", "Mars", "Mercury", "Jupiter", "Venus", "Saturn", "Rahu")

def strength_word(v):
    return ("very strong" if v >= 2.5 else "strong" if v >= 1.25 else "moderate" if v > -1.0
            else "weak" if v > -2.0 else "very weak")

def planet_strength(P, when, dp, with_hora=True):
    """Simplified Parashari strength: sign dignity, combustion, Moon brightness, weekday lord, current hora."""
    wd, sun = when.weekday(), P["Sun"][0]
    hora = next((l for a, b, l in dp["hora"] if a <= when < b), None) if with_hora else None
    out = {}
    for p in STRENGTH_PLANETS:
        lon = P[p][0]
        sign = int(lon // 30)
        v = 0.0
        if EXALT[p] == sign:
            v += 2.0
        elif DEBIL[p] == sign:
            v -= 2.0
        elif p == "Rahu":
            v += 1.5 if sign == 10 else 0.0
        else:
            lord = SIGN_LORD[sign]
            v += 1.5 if lord == p else 0.75 if lord in FRIENDS[p] else -0.75 if lord in ENEMIES[p] else 0.0
        if p in COMBUST_ORB and _sep(lon, sun) < COMBUST_ORB[p]:
            v -= 1.0
        if p == "Moon":
            tithi = int(((P["Moon"][0] - sun) % 360) // 12) + 1
            v += 1.0 * (1 - abs(tithi - 15) / 15)                   # brightest around Purnima
        if DAY_LORD[wd] == p:
            v += 1.0
        if hora == p:
            v += 0.5
        out[p] = v
    return out

def sector_nice(sector):
    return sector.replace("_", " ")

def score_sector(sector, strengths):
    pl = _sectors.get(sector)
    if not pl:
        return 0.0, [], ""
    p1, p2 = pl
    v = max(-3.0, min(3.0, strengths[p1] + 0.5 * strengths.get(p2, 0.0)))
    word = f"{p1} {strength_word(strengths[p1])} for {sector_nice(sector)} sector"
    return v, [word], word

CHALDEAN = {}
for _v, _ls in {1: "AIJQY", 2: "BKR", 3: "CGLS", 4: "DMT", 5: "HNX E".replace(" ", ""), 6: "UVW", 7: "OZ", 8: "FP"}.items():
    for _l in _ls:
        CHALDEAN[_l] = _v
NUMBER_PLANET = {1: "Sun", 2: "Moon", 3: "Jupiter", 4: "Rahu", 5: "Mercury", 6: "Venus", 7: "Ketu", 8: "Saturn",
                 9: "Mars"}
# starting syllables of the four padas of each nakshatra (approximation for English spellings)
SYLLABLES = [["chu", "che", "cho", "la"], ["li", "lu", "le", "lo"], ["a", "i", "u", "e"], ["o", "va", "vi", "vu"],
             ["ve", "vo", "ka", "ki"], ["ku", "gha", "ng", "chha"], ["ke", "ko", "ha", "hi"], ["hu", "he", "ho", "da"],
             ["di", "du", "de", "do"], ["ma", "mi", "mu", "me"], ["mo", "ta", "ti", "tu"], ["te", "to", "pa", "pi"],
             ["pu", "sha", "na", "tha"], ["pe", "po", "ra", "ri"], ["ru", "re", "ro", "ta"], ["ti", "tu", "te", "to"],
             ["na", "ni", "nu", "ne"], ["no", "ya", "yi", "yu"], ["ye", "yo", "bha", "bhi"], ["bhu", "dha", "pha", "dha"],
             ["bhe", "bho", "ja", "ji"], ["ju", "je", "jo", "khi"], ["ga", "gi", "gu", "ge"], ["go", "sa", "si", "su"],
             ["se", "so", "da", "di"], ["du", "tha", "jha", "na"], ["de", "do", "cha", "chi"]]
_SYL = {}
for _n, _row in enumerate(SYLLABLES):
    for _p, _syl in enumerate(_row):
        _SYL.setdefault(_syl, (_n, _p))                        # first occurrence wins for shared syllables

def _clean_name(name):
    words = [w for w in "".join(c if c.isalpha() or c == " " else " " for c in name.upper()).split()
             if w not in ("LTD", "LIMITED", "THE", "AND")]
    return words

def name_number(name):
    n = sum(CHALDEAN.get(c, 0) for c in "".join(_clean_name(name)))
    while n > 9:
        n = sum(int(d) for d in str(n))
    return n

def name_nakshatra(name):
    words = _clean_name(name)
    if not words:
        return None
    w = words[0].lower()
    for ln in (4, 3, 2, 1):
        if w[:ln] in _SYL:
            nak, pada = _SYL[w[:ln]]
            return nak, (nak * 4 + pada) // 9
    return None

def company_name(symbol):
    _load()
    sym = symbol.upper()
    return (_companies.get(sym, {}).get("name") or NAMES_EXTRA.get(sym) or "").strip()

def score_name(symbol, moon, strengths):
    nm = company_name(symbol)
    if not nm:
        return 0.0, [], ""
    s, tags, words = 0.0, [], []
    planet = NUMBER_PLANET.get(name_number(nm))
    if planet in strengths:
        s += 0.5 * strengths[planet]
        words.append(f"name ruled by {planet} ({strength_word(strengths[planet])})")
    nn = name_nakshatra(nm)
    if nn:
        b, t = _bala(moon, nn[0], nn[1], "name")
        s += 0.5 * b
        words.append("name star friendly today" if b > 0 else "name star unfriendly today" if b < 0 else "")
    return s, tags, ", ".join(w for w in words if w)

def name_bala(symbol, moon):
    nm = company_name(symbol)
    nn = name_nakshatra(nm) if nm else None
    return _bala(moon, nn[0], nn[1], "name")[0] if nn else 0.0

def market_direction(P, pan, hora_lord):
    """Market-wide mood from the Moon and the hour: >0 leans bullish, <0 leans bearish."""
    d, words = 0.0, []
    if pan["tithi"] <= 15:
        d += 0.5; words.append("waxing Moon")
    else:
        d -= 0.5; words.append("waning Moon")
    cls = NAK_CLASS[pan["nak"]]
    if cls in ("kshipra", "mridu", "chara"):
        d += 0.5
    elif cls in ("tikshna", "ugra"):
        d -= 0.5
    if hora_lord in ("Jupiter", "Venus", "Mercury", "Moon"):
        d += 0.5; words.append(f"{hora_lord} hora (supportive)")
    elif hora_lord in ("Saturn", "Mars"):
        d -= 0.5; words.append(f"{hora_lord} hora (pressure)")
    if P["Mercury"][1] < 0:
        d -= 0.5; words.append("Mercury retrograde")
    if P["Moon"][0] >= 293 + 1 / 3:
        d -= 0.5; words.append("Panchak")
    return d, words

# The raw sector and company terms lean positive (more "good" than "bad" houses, taras and day-lord bonuses), which
# made puts almost never qualify. They are centred on the mean measured over 400 random company/day/time samples
# so that bullish and bearish readings are about equally frequent (tests/test_astro.py checks the balance).
DIR_SECTOR_CENTER = 0.70
DIR_STOCK_CENTER = 0.46
DIR_THRESHOLD = 0.8

def direction_label(d, thr=None):
    thr = DIR_THRESHOLD if thr is None else thr
    return "bullish" if d >= thr else "bearish" if d <= -thr else "mixed"

def score_strike(strike, strengths):
    if not strike:
        return 0.0, ""
    n = sum(int(c) for c in str(int(strike)))
    while n > 9:
        n = sum(int(c) for c in str(n))
    planet = NUMBER_PLANET.get(n)
    if planet in strengths:
        return 0.25 * strengths[planet], f"strike ruled by {planet} ({strength_word(strengths[planet])})"
    return 0.0, ""

def score_expiry(expiry):
    """Character of the option's expiry day (panchang + planets at 15:00 IST on that date)."""
    if not expiry:
        return 0.0, ""
    d = dt.date.fromisoformat(str(expiry)[:10])
    t = dt.datetime(d.year, d.month, d.day, 15, 0, tzinfo=IST)
    P = planets(t)
    pan = panchang(P["Sun"][0], P["Moon"][0])
    v = score_panchang(pan, d.weekday(), P["Moon"][0])[0] + score_planets(P)[0]
    mood = "supportive" if v >= 1.0 else "uneasy" if v <= -1.0 else "average"
    return 0.3 * v, f"expiry on a {d:%A} ({DAY_LORD[d.weekday()]} day) looks {mood}"

def moneyness_word(cp, strike, spot):
    if not strike or not spot:
        return ""
    gap = (strike - spot) / spot
    if abs(gap) <= 0.01:
        return "at the money"
    itm = (strike < spot) if cp == "CE" else (strike > spot)
    return "in the money" if itm else "out of the money"

def hq_of(symbol):
    _load()
    sym = symbol.upper()
    return (_natal.get(sym, {}).get("hq") or _companies.get(sym, {}).get("hq_city") or "").strip()

def score_location(symbol, when):
    """HQ city: Disha Shool (HQ direction from NSE vs the weekday's forbidden direction) + local muhurta at the HQ."""
    hq = hq_of(symbol)
    coords = _cities.get(hq)
    if not hq or not coords or distance_km(NSE, coords) <= 50:
        return 0.0, [], (f"HQ {hq} (same city as NSE)" if hq else "")
    s, words = 0.0, []
    wd = when.weekday()
    if direction(bearing(NSE, coords)) == SHOOL_DIR[wd]:
        s -= 1.0
        words.append(f"HQ {hq} is in today's Disha Shool direction")
    else:
        words.append(f"HQ {hq} direction fine")
    st, _ = score_time(when, day_parts(when.date(), coords[0], coords[1]))
    s += 0.5 * st
    if st >= 1.0:
        words.append(f"local time at {hq} favourable")
    elif st <= -1.5:
        words.append(f"local time at {hq} unfavourable")
    return s, [], ", ".join(words)

# ---------------- public API ----------------
def verdict_of(total, lo=-2.0, hi=1.0):
    return "Favourable" if total >= hi else "Avoid" if total <= lo else "Neutral"

def time_words(t, dp):
    """Plain-language description of the moment (no numbers)."""
    bits = []
    for a, b, name in dp["chog"]:
        if a <= t < b:
            bits.append(f"{name} time")
    for a, b, lord in dp["hora"]:
        if a <= t < b and HORA_SCORE[lord] >= 1.0:
            bits.append(f"{lord} hora")
    if _in(t, dp["abhijit"]):
        bits.append("Abhijit muhurta")
    for key, nm in (("rahu", "Rahu Kaal"), ("yama", "Yamaganda"), ("gulika", "Gulika")):
        if _in(t, dp[key]):
            bits.append(f"{nm} (avoid)")
    return bits

def evaluate(symbol, when=None, lo=-2.0, hi=1.0, cp=None, strike=None, spot=None, expiry=None,
             require_align=False):
    """Analyse `symbol` (and, if given, the specific option: cp = CE/PE, strike, expiry) at `when`.
    Numeric parts are returned for the CSV records; `line` is the words-only text for the alert.
    Verdict: Favourable / Neutral / Avoid. A call needs a bullish reading, a put a bearish one; an option that
    goes against the reading can never be Favourable (and with require_align it must actively be supported)."""
    if not AVAILABLE:
        raise RuntimeError("pyswisseph is not installed")
    _load()
    when = when or dt.datetime.now(IST)
    P = planets(when)
    pan = panchang(P["Sun"][0], P["Moon"][0])
    wd, moon = when.weekday(), P["Moon"][0]
    dp = day_parts(when.date())
    s1, t1 = score_panchang(pan, wd, moon)
    s2, t2 = score_planets(P)
    s3, t3 = score_time(when, dp)
    strengths = planet_strength(P, when, dp)
    sec = _companies.get(symbol.upper(), {}).get("sector", "")
    s5, t5, w_sector = score_sector(sec, strengths) if sec else (0.0, [], "")
    s6, t6, w_name = score_name(symbol, moon, strengths)
    s7, t7, w_loc = score_location(symbol, when)
    s4, t4 = score_stock(symbol, moon)
    hora = next((l for a, b, l in dp["hora"] if a <= when < b), None)
    d_mkt, w_mood = market_direction(P, pan, hora)
    d_total = d_mkt + 0.6 * (s5 - DIR_SECTOR_CENTER) + 0.6 * (s4 + s6 - DIR_STOCK_CENTER)
    mood = direction_label(d_total)
    align, align_pts = "neutral", 0.0
    if cp:
        if (cp == "CE" and mood == "bullish") or (cp == "PE" and mood == "bearish"):
            align, align_pts = "supports", 1.5
        elif (cp == "CE" and mood == "bearish") or (cp == "PE" and mood == "bullish"):
            align, align_pts = "opposes", -2.5
    s8, w_strike = score_strike(strike, strengths)
    s9, w_exp = score_expiry(expiry)
    if cp:
        # timing / place quality is the same for both sides; the company's own strength counts FOR a call and
        # AGAINST a put (a weak sector supports a put), so calls and puts are judged on equal terms
        quality = s1 + s2 + s3 + s7 + s8 + s9
        total = round(quality + align_pts + (1 if cp == "CE" else -1) * d_total, 2)
    else:
        total = round(s1 + s2 + s3 + s4 + s5 + s6 + s7 + s8 + s9, 2)
    verdict = verdict_of(total, lo, hi)
    if verdict == "Favourable" and (align == "opposes" or (require_align and cp and align != "supports")):
        verdict = "Neutral"
    day_words = [f"Moon in {NAK[pan['nak']]}"] + (["Sarvartha Siddhi"] if pan["nak"] in SARVARTHA[wd] else [])
    side = {"CE": "call", "PE": "put"}.get(cp, "")
    if cp and align == "supports":
        head = f"supports this {side} ({mood} reading for this company today)"
    elif cp and align == "opposes":
        head = f"goes against this {side} ({mood} reading for this company today)"
    else:
        head = f"no clear direction ({mood} reading)" if cp else f"{mood} reading"
    money = moneyness_word(cp, strike, spot)
    lines = [f"Astro: {verdict} - {head}"]
    lean = lambda v: "leans bullish" if v >= 0.5 else "leans bearish" if v <= -0.5 else "neutral"
    title_txt = w_name + (f" ({lean(s4 + s6 - DIR_STOCK_CENTER)})" if (w_name or s4) else "")
    for label, text in (("Sector", f"{w_sector} ({lean(s5 - DIR_SECTOR_CENTER)})" if w_sector else ""),
                        ("Mood", ", ".join(w_mood + day_words) + f" ({lean(d_mkt)})"),
                        ("Time", ", ".join(time_words(when, dp))), ("Place", w_loc), ("Title", title_txt),
                        ("Option", "; ".join(x for x in (money, w_strike, w_exp) if x))):
        if text:
            lines.append(f"{label}: {text}")
    return {"total": total, "verdict": verdict, "direction": mood, "align": align,
            "panchang": s1, "planets": s2, "time": s3, "stock": s4, "sector": s5, "name": s6, "location": s7,
            "strike": s8, "expiry": s9, "tags": t1 + t2 + t3 + t4 + t5 + t6 + t7,
            "short": "; ".join(lines[1:]), "line": "\n".join(lines)}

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

def plan_text(date, symbols=(), block=-2.0, minimum=1.0, top=6):
    """Pre-market plan in words: strong/weak planets, favoured sectors, best/avoid windows, favoured companies."""
    _load()
    t0 = dt.datetime(date.year, date.month, date.day, 9, 15, tzinfo=IST)
    dp = day_parts(date)
    slots = [t0 + dt.timedelta(minutes=5 * i) for i in range(73)]            # 09:15 .. 15:15
    market = []
    for t in slots:
        P = planets(t)
        pan = panchang(P["Sun"][0], P["Moon"][0])
        market.append((t, score_panchang(pan, t.weekday(), P["Moon"][0])[0] + score_planets(P)[0]
                       + score_time(t, dp)[0]))
    noon = dt.datetime(date.year, date.month, date.day, 12, 0, tzinfo=IST)
    P = planets(noon)
    pan = panchang(P["Sun"][0], P["Moon"][0])
    st = planet_strength(P, noon, dp, with_hora=False)
    strong = [p for p in sorted(st, key=st.get, reverse=True) if st[p] >= 1.25][:4]
    weak = [p for p in sorted(st, key=st.get) if st[p] <= -1.0][:3]
    sec = {k: max(-3, min(3, st[a] + 0.5 * st.get(b, 0))) for k, (a, b) in _sectors.items()}
    fav_sec = [sector_nice(k) for k, v in sorted(sec.items(), key=lambda x: -x[1]) if v >= 1.25][:5]
    bad_sec = [sector_nice(k) for k, v in sorted(sec.items(), key=lambda x: x[1]) if v <= -1.0][:4]
    d_mkt, _w = market_direction(P, pan, None)
    close = dt.datetime(date.year, date.month, date.day, 15, 15, tzinfo=IST)
    fmt = lambda w: f"{w[0]:%H:%M}-{min(w[1] + dt.timedelta(minutes=5), close):%H:%M}"
    best = sorted(_windows(market, lambda x: x >= 2.0), key=lambda w: -(w[1] - w[0]).total_seconds())[:3]
    avoid = sorted(_windows(market, lambda x: x <= block), key=lambda w: -(w[1] - w[0]).total_seconds())[:3]
    lines = [f"ASTRO PLAN {date:%a %d-%b-%Y}",
             f"Day: Moon in {NAK[pan['nak']]}; {pan['paksha']} paksha" + ("; Sarvartha Siddhi" if pan["nak"] in SARVARTHA[date.weekday()] else ""),
             "Strong planets: " + (", ".join(strong) or "none") + ("  |  Weak: " + ", ".join(weak) if weak else ""),
             f"Market mood: {direction_label(d_mkt * 2)}",
             "Strong sectors (calls favoured): " + (", ".join(fav_sec) or "none"),
             "Weak sectors (puts favoured): " + (", ".join(bad_sec) or "none"),
             "Best times: " + (", ".join(fmt(w) for w in best) or "no standout window"),
             "Avoid times: " + (", ".join(fmt(w) for w in avoid) or "none")]
    ranked = []
    for sym in symbols:
        if sym.upper() in _companies or natal(sym):
            sector = _companies.get(sym.upper(), {}).get("sector", "")
            v = (score_sector(sector, st)[0] if sector else 0.0) + score_name(sym, P["Moon"][0], st)[0] \
                + score_location(sym, noon)[0] + score_stock(sym, P["Moon"][0])[0]
            ranked.append((v, sym))
    if ranked:
        ranked.sort(reverse=True)
        lines.append("Favoured companies: " + ", ".join(s for v, s in ranked[:top] if v >= 1.0))
        lines.append("Avoid today: " + ", ".join(s for v, s in ranked[::-1][:top] if v <= -1.0))
    return "\n".join(lines)

if __name__ == "__main__":
    day = dt.date.fromisoformat(sys.argv[1]) if len(sys.argv) > 1 and "-" in sys.argv[1] else dt.datetime.now(IST).date()
    syms = [a for a in sys.argv[1:] if "-" not in a]
    _load()
    print(plan_text(day, syms or list(_profiles)))
