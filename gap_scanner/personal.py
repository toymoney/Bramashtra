"""Personal birth-chart filter (Tara Bala + Chandra Bala from the natal Moon).

Same rule and same arithmetic as the website's docs/replay.js, so the alerts you get and the replay the
website shows for your birth details agree:
  * Moon position: tropical longitude (Swiss Ephemeris, Moshier) minus the Lahiri ayanamsa given by the
    linear formula used in replay.js.
  * Tara  = ((transit nakshatra - natal nakshatra) mod 27) mod 9 + 1; good: 2, 4, 6, 8, 9
  * Chandra Bala house = (transit rashi - natal rashi) mod 12 + 1; good: 1, 3, 6, 7, 10, 11
  * "picked" = both good.
This is a traditional astrological rule. No study shows it predicts prices.

Birth details come from environment variables (GitHub secrets), never from the code:
  BIRTH_DATE=YYYY-MM-DD  BIRTH_TIME=HH:MM  BIRTH_TZ=Asia/Kolkata (default)
"""
import datetime as dt
import os

try:
    from zoneinfo import ZoneInfo
except ImportError:                      # pragma: no cover
    ZoneInfo = None

try:
    import swisseph as swe
except ImportError:                      # pragma: no cover
    swe = None

NAKSHATRAS = ["Ashwini", "Bharani", "Krittika", "Rohini", "Mrigashira", "Ardra", "Punarvasu", "Pushya",
              "Ashlesha", "Magha", "Purva Phalguni", "Uttara Phalguni", "Hasta", "Chitra", "Swati", "Vishakha",
              "Anuradha", "Jyeshtha", "Mula", "Purva Ashadha", "Uttara Ashadha", "Shravana", "Dhanishta",
              "Shatabhisha", "Purva Bhadrapada", "Uttara Bhadrapada", "Revati"]
RASHIS = ["Mesha", "Vrishabha", "Mithuna", "Karka", "Simha", "Kanya", "Tula", "Vrishchika", "Dhanu",
          "Makara", "Kumbha", "Meena"]
TARAS = ["Janma", "Sampat", "Vipat", "Kshema", "Pratyari", "Sadhana", "Naidhana", "Mitra", "Param Mitra"]
GOOD_TARA = {2, 4, 6, 8, 9}
GOOD_CHANDRA = {1, 3, 6, 7, 10, 11}
_J2000 = dt.datetime(2000, 1, 1, 12, tzinfo=dt.timezone.utc)


def lahiri(when_utc):
    years = (when_utc - _J2000).total_seconds() / (365.25 * 86400)
    return 23.8530 + 0.0139694 * years


def moon_sidereal(when_utc):
    u = when_utc.astimezone(dt.timezone.utc)
    jd = swe.julday(u.year, u.month, u.day, u.hour + u.minute / 60 + u.second / 3600)
    lon = swe.calc_ut(jd, swe.MOON, swe.FLG_MOSEPH)[0][0] - lahiri(u)
    return lon % 360


def place(when_utc):
    lon = moon_sidereal(when_utc)
    return int(lon // (360 / 27)), int(lon // 30)


class Chart:
    def __init__(self, birth_date, birth_time, tz="Asia/Kolkata"):
        local = dt.datetime.fromisoformat(f"{birth_date}T{birth_time}")
        local = local.replace(tzinfo=ZoneInfo(tz)) if ZoneInfo else local.replace(
            tzinfo=dt.timezone(dt.timedelta(hours=5, minutes=30)))
        self.birth_utc = local.astimezone(dt.timezone.utc)
        self.nak, self.rashi = place(self.birth_utc)

    def describe(self):
        return f"{NAKSHATRAS[self.nak]} nakshatra, {RASHIS[self.rashi]} rashi"

    def balas(self, when):
        nak, rashi = place(when)
        tara = ((nak - self.nak) % 27) % 9 + 1
        house = (rashi - self.rashi) % 12 + 1
        return {"tara": tara, "tara_name": TARAS[tara - 1], "tara_good": tara in GOOD_TARA,
                "house": house, "chandra_good": house in GOOD_CHANDRA,
                "picked": tara in GOOD_TARA and house in GOOD_CHANDRA}

    def tag(self, when):
        b = self.balas(when)
        return ("picked" if b["picked"] else "skip") + f":{b['tara_name']}/{b['house']}"


def from_env():
    """The chart from BIRTH_DATE / BIRTH_TIME / BIRTH_TZ, or None when they are not set."""
    d, t = os.environ.get("BIRTH_DATE", "").strip(), os.environ.get("BIRTH_TIME", "").strip()
    if not (d and t and swe):
        return None
    return Chart(d, t, os.environ.get("BIRTH_TZ", "Asia/Kolkata").strip() or "Asia/Kolkata")
