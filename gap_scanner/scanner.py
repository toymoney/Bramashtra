"""
Option gap scanner v3  (Upstox API v2 -> Telegram)

RESEARCH -> LOGIC MAP
 Tham (risk-neutral valuation)      : fair value = discounted risk-neutral value; no-arbitrage parity is the anchor.
 Black-Scholes / Savickas (Weibull) : skew matters -> volatility SMILE fitted per expiry, not one flat vol.
 Terakado (Bachelier)               : second model (normal vol). A SMILE signal needs Black-76 AND Bachelier to agree.
 Muravyev-Pearson-Broussard         : options LAG the stock. (a) STALE signal: re-price each option at the NEW spot
                                      with its OLD market IV and compare with the unchanged quote.
                                      (b) PARITY check on a leg vs the other strikes' implied forward, used as
                                      confirmation. (c) time stop ~120s (90% of gaps close within ~100s),
                                      skip first/last 5 min, quote-confirmation via volume change.
 Poon-Granger (volatility survey)   : implied vol is the best forecast but biased and noisy -> use strike-combined
                                      smile (leave-one-out), blend two models, and compare chain IV with realised
                                      vol; if ATM IV / RV is extreme (event repricing) SMILE signals are suppressed.

SIGNAL TYPES
  SMILE  : Black-76 and Bachelier (leave-one-out smile) both say gap >= THRESHOLD
  STALE  : spot moved since last scan, option quote did not follow, re-priced gap >= THRESHOLD
  PARITY : confirmer (leg disagrees with other strikes' implied forward); never alone
Alert needs SMILE or STALE.  Target = the MOST CONSERVATIVE fair among the triggered models.

pip install requests numpy scipy
env: UPSTOX_ACCESS_TOKEN, TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID
Not investment advice. Paper-trade first.
"""
import os, io, gzip, json, csv, sys, time, math, random, logging, collections, datetime as dt
from urllib.parse import quote as urlquote
import requests
import numpy as np
try:
    from . import astro, personal, seal
except ImportError:                 # run as a plain script
    import astro, personal, seal
from scipy.stats import norm
from scipy.optimize import brentq

# ---------------- config ----------------
UPSTOX_TOKEN = os.environ.get("UPSTOX_ACCESS_TOKEN", "")
TG_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
TG_CHAT = os.environ.get("TELEGRAM_CHAT_ID", "")

THRESHOLD = float(os.environ.get("THRESHOLD", "0.07"))
NEAR = 2
SMILE_WINDOW = 6
MIN_SMILE_POINTS = 4
RISK_FREE = 0.065

MAX_SPREAD_PCT = float(os.environ.get("MAX_SPREAD_PCT", "0"))   # 0 = OFF (was: spread <= 3%)
MIN_OI = int(os.environ.get("MIN_OI", "0"))                    # 0 = OFF
MIN_LOTS = float(os.environ.get("MIN_LOTS", "0"))          # 0 = OFF (was: best bid AND ask >= 3 lots)
EXIT_MIN_LOTS = float(os.environ.get("EXIT_MIN_LOTS", "0"))   # 0 = OFF
LTP_BAND = float(os.environ.get("LTP_BAND", "0"))             # 0 = OFF (was: last trade within 4% of bid/ask)
MAX_QUOTE_AGE_SEC = float(os.environ.get("MAX_QUOTE_AGE_SEC", "0"))   # 0 = OFF
SMILE_MAX_SPREAD = 0.15

# stale-quote (spot-move) signal
MIN_SPOT_MOVE = 0.001        # 0.10% move since last scan
STALE_REF_SEC = 60           # a held STALE gap must be confirmed within this time
STALE_MAX_AGE = 25           # previous snapshot must be this fresh (sec); batch cycle is ~10 s
# parity confirmer
PARITY_TOL = 0.0003          # of forward
# realised-vol regime check
RV_DAYS = 20
RV_MIN_RATIO = 0.5
RV_MAX_RATIO = 2.0

SL_FRACTION = 0.5
IV_SL_DROP = 0.10         # SL if the option's bid IV falls 10% (relative) below its entry IV
OPP_MIN_RICH = 0.02       # opposite leg must be >2% above its fair value to be "armed"
OPP_TOL = 0.01            # opposite leg counts as converged within 1% of its fair
TIME_STOP_SEC = float(os.environ.get("TIME_STOP_SEC", "300"))   # was 120 s: too short to act on
# ---- time to act: hold BEFORE the entry alert and AFTER it ----
ENTRY_HOLD_SEC = float(os.environ.get("ENTRY_HOLD_SEC", "20"))  # the gap must persist this long before the BUY alert ...
ENTRY_MIN_OBS = int(os.environ.get("ENTRY_MIN_OBS", "2"))       # ... and be seen in at least this many consecutive cycles
PENDING_RESET_SEC = 60                                          # a gap that disappears for this long starts over
MIN_HOLD_SEC = float(os.environ.get("MIN_HOLD_SEC", "60"))      # no exit alert for this long after the BUY (time to enter)
EMERGENCY_SL_PCT = float(os.environ.get("EMERGENCY_SL_PCT", "0.15"))   # ... except a fall of this much below entry
GAP_CLOSED_MIN_SEC = 15
COOLDOWN_SEC = 300
MAX_OPEN = int(os.environ.get("MAX_OPEN", "0"))             # 0 = unlimited
RV_FILTER = os.environ.get("RV_FILTER", "0") == "1"       # OFF (was: suppress SMILE when ATM IV / realised vol is extreme)
TICK = 0.05

# ---- data feed + Upstox rate limits (official: 50/s, 500/min, 2000 per 30 min per API) ----
DATA_MODE = os.environ.get("DATA_MODE", "quotes")          # quotes = batched market quotes | chain = legacy
CYCLE_SEC = float(os.environ.get("CYCLE_SEC", "10"))       # one full pass over all hot names
COLD_EVERY = 30                                            # illiquid names are refreshed every 30th cycle
MAX_HOT = int(os.environ.get("MAX_HOT", "80"))               # only the 60 most liquid names are polled every cycle
WINDOW_STRIKES = SMILE_WINDOW + 1
QUOTE_CHUNK = int(os.environ.get("QUOTE_CHUNK", "300"))    # instrument keys per quotes request
LIMIT_PER_SEC = int(os.environ.get("LIMIT_PER_SEC", "5"))
LIMIT_PER_MIN = int(os.environ.get("LIMIT_PER_MIN", "150"))
LIMIT_PER_30MIN = int(os.environ.get("LIMIT_PER_30MIN", "800"))    # quotes API is reported at 1000 / 30 min; stay well under

# ---- "few but best" alert quality ----
STRONG_GAP = float(os.environ.get("STRONG_GAP", "0"))      # 0 = OFF (was: two types agree or gap >= 10%) ...
#                                                            ... otherwise two independent types must agree
MIN_GAP_SPREAD_MULT = float(os.environ.get("MIN_GAP_SPREAD_MULT", "0"))   # 0 = OFF (was: gap >= 3x spread)
CONFIRM = os.environ.get("CONFIRM", "0") == "1"            # OFF (was: live re-quote before alerting)
MAX_ALERTS_PER_DAY = int(os.environ.get("MAX_ALERTS_PER_DAY", "0"))   # 0 = unlimited
MIN_ALERT_GAP_SEC = int(os.environ.get("MIN_ALERT_GAP_SEC", "0"))     # 0 = no spacing
INTERVAL_INDEX = 10       # chain mode only
INTERVAL_HOT = 30
INTERVAL_COLD = 300
INTERVAL_OPEN = 10
MAX_CHAIN_NAMES = 40      # chain mode only: the REST chain call is too expensive for 200+ names

INDEX_NAMES = {"NIFTY", "BANKNIFTY", "SENSEX"}
FALLBACK_UNIVERSE = {
    "NIFTY": "NSE_INDEX|Nifty 50", "BANKNIFTY": "NSE_INDEX|Nifty Bank",
    "SENSEX": "BSE_INDEX|SENSEX", "RELIANCE": "NSE_EQ|INE002A01018",
    "HDFCBANK": "NSE_EQ|INE040A01034", "INFY": "NSE_EQ|INE009A01021",
    "SBIN": "NSE_EQ|INE062A01020", "ICICIBANK": "NSE_EQ|INE090A01021",
    "TCS": "NSE_EQ|INE467B01029",
}

DRY_RUN = os.environ.get("DRY_RUN", "0") == "1"      # print alerts instead of sending
DATA_DIR = os.environ.get("DATA_DIR", "data")        # where signals.csv is recorded
MAX_RUNTIME_MIN = float(os.environ.get("MAX_RUNTIME_MIN", "0"))  # 0 = until market close
STATE_FILE = os.environ.get("STATE_FILE", "state/state.json")   # carried between shifts
SESSION_START = os.environ.get("SESSION_START", "09:15")
SESSION_END = os.environ.get("SESSION_END", "15:15")
MARKET_DAYS = {int(x) for x in os.environ.get("MARKET_DAYS", "0,1,2,3,4,5").split(",")}  # Mon=0 .. Sat=5
FROZEN_SEC = 600          # no spot change anywhere for 10 min -> market treated as closed
DAEMON = os.environ.get("DAEMON", "0") == "1"
ASTRO_MODE = os.environ.get("ASTRO_MODE", "select")         # off | tag (words in alert only) | gate (drop Avoid) | select (only Favourable)
ASTRO_BLOCK = float(os.environ.get("ASTRO_BLOCK", "-2"))   # verdict "Avoid" when the internal score is <= this
ASTRO_MIN = float(os.environ.get("ASTRO_MIN", "1"))        # verdict "Favourable" when the internal score is >= this
ASTRO_PLAN = os.environ.get("ASTRO_PLAN", "1") == "1"      # one pre-market plan message per day
ASTRO_REQUIRE_ALIGN = os.environ.get("ASTRO_REQUIRE_ALIGN", "1") == "1"   # call needs a bullish reading, put a bearish one
ASTRO_TAG = os.environ.get("ASTRO_TAG", "1") == "1"        # add a words-only astro line to BUY alerts
OPS_MESSAGES = os.environ.get("OPS_MESSAGES", "1") == "1"   # start / day-summary / paused notices        # keep running day after day (VPS/Docker)

# --- fewer, better alerts ---
MIN_PREMIUM = float(os.environ.get("MIN_PREMIUM", "0"))              # skip options priced below this (Rs); 0 = OFF
ONE_PER_STOCK_DAY = os.environ.get("ONE_PER_STOCK_DAY", "0") == "1"  # at most one signal per underlying per day
# Send alerts only for these signal types, e.g. "STALE" (empty = all). Other signals are still recorded as
# silent paper trades, and never use up the stock's daily slot for a wanted signal.
ALERT_TYPES = {t.strip().upper() for t in os.environ.get("ALERT_TYPES", "").split(",") if t.strip()}
# --- personal birth chart (BIRTH_DATE / BIRTH_TIME / BIRTH_TZ secrets) ---
ASTRO_PERSONAL = os.environ.get("ASTRO_PERSONAL", "off")             # off | tag (line in alert) | select (send only picked)
# --- risk rules on SENT alerts (silent paper trades are still recorded) ---
RISK_RULES = os.environ.get("RISK_RULES", "0") == "1"                # one at a time, stop after target, pause after 2 SL
RISK_FILE = os.environ.get("RISK_FILE", "state/risk.json")           # carried across days
# --- seals: public proof that each recorded signal existed at that moment ---
SEAL_CHAT_ID = os.environ.get("SEAL_CHAT_ID", "")                    # public Telegram channel; empty = OFF
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
BASE = "https://api.upstox.com/v2"
HDR = {"Accept": "application/json", "Authorization": f"Bearer {UPSTOX_TOKEN}"}
logging.basicConfig(level=getattr(logging, os.environ.get("LOG_LEVEL", "INFO").upper(), logging.INFO),
                    format="%(asctime)s %(message)s")
log = logging.getLogger("gap")

# ---------------- recording ----------------
SIGNAL_FIELDS = ["ts", "event", "symbol", "label", "strike", "cp", "types", "entry", "fair", "target",
                 "sl", "pair", "seen_s", "astro_state", "astro_verdict", "astro_direction", "astro_score", "astro_tags", "quote_age_s", "spot_age_s", "fetch_ms", "chain_ask", "gap_pct", "spot", "fwd", "iv_rv", "reason", "exit_px", "pnl_pct", "held_s", "personal", "seal",
                 "bid", "spread_pct", "bid_qty", "ask_qty", "vol", "oi"]
stats = {"BUY": 0, "EXIT": 0}

def record(event, **kw):
    """Append one row to DATA_DIR/signals.csv (BUY rows on entry, EXIT rows on exit)."""
    stats[event] = stats.get(event, 0) + 1
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        path = os.path.join(DATA_DIR, f"signals_{now_ist().date().isoformat()}.csv")
        new = not os.path.exists(path)
        row = {"ts": now_ist().isoformat(timespec="seconds"), "event": event, **kw}
        if event in ("BUY", "EXIT") and SEALER.enabled:
            row["seal"] = SEALER.seal({k: row[k] for k in SIGNAL_FIELDS if k in row and k != "seal"})
        with open(path, "a", newline="") as f:
            w = csv.DictWriter(f, fieldnames=SIGNAL_FIELDS, extrasaction="ignore")
            if new:
                w.writeheader()
            w.writerow(row)
    except Exception as e:
        log.warning("record failed: %s", e)

SEALER = seal.Sealer(DATA_DIR, TG_TOKEN, SEAL_CHAT_ID, DRY_RUN)
CHART = personal.from_env()

# ---------------- plumbing ----------------
class TokenError(Exception):
    pass

class RateLimited(Exception):
    def __init__(self, retry_after):
        super().__init__(f"429 rate limited, retry after {retry_after}s")
        self.retry_after = retry_after

class RateLimiter:
    """Sliding-window limiter (per second / minute / 30 minutes). The 2,000-per-30-min limit is the one
    that bites: 240 calls/min exhausts it in ~8 minutes and everything after that is a 429."""
    def __init__(self, per_sec, per_min, per_30):
        self.limits = [(1.0, per_sec), (60.0, per_min), (1800.0, per_30)]
        self.calls = collections.deque()
        self.blocked_until = 0.0
        self.total = 0

    def acquire(self):
        while True:
            now = time.time()
            while self.calls and self.calls[0] < now - 1800:
                self.calls.popleft()
            wait = max(0.0, self.blocked_until - now)
            for win, lim in self.limits:
                recent = [t for t in self.calls if t > now - win]
                if len(recent) >= lim:
                    wait = max(wait, recent[-lim] + win - now)
            if wait <= 0:
                self.calls.append(now)
                self.total += 1
                return
            time.sleep(min(wait, 5.0))

    def penalize(self, secs):
        self.blocked_until = max(self.blocked_until, time.time() + secs)

    def used(self, window=1800.0):
        now = time.time()
        return sum(1 for t in self.calls if t > now - window)

limiter = RateLimiter(LIMIT_PER_SEC, LIMIT_PER_MIN, LIMIT_PER_30MIN)

def api_get(path, params):
    limiter.acquire()
    r = requests.get(BASE + path, params=params, headers=HDR, timeout=15)
    if r.status_code == 401:
        raise TokenError("Upstox token invalid or expired")
    if r.status_code == 429:
        try:
            ra = float(r.headers.get("Retry-After") or 30)
        except ValueError:
            ra = 30.0
        limiter.penalize(max(ra, 20.0))
        raise RateLimited(ra)
    r.raise_for_status()
    return r.json()["data"]

def ops(text):
    if OPS_MESSAGES:
        telegram(text)

def telegram(text):
    if DRY_RUN or not TG_TOKEN:
        print("[ALERT]\n" + text + "\n", flush=True)
        return
    try:
        requests.post(f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage",
                      json={"chat_id": TG_CHAT, "text": text}, timeout=10)
    except Exception as e:
        log.warning("telegram failed: %s", e)

def now_ist(): return dt.datetime.now(IST)
def tick_down(x): return math.floor(x / TICK + 1e-9) * TICK

def _hm(txt):
    h, m = txt.split(":")
    return dt.time(int(h), int(m))

def market_open():
    t = now_ist()
    return t.weekday() in MARKET_DAYS and _hm(SESSION_START) <= t.time() <= _hm(SESSION_END)

def session_over():
    t = now_ist()
    return t.weekday() not in MARKET_DAYS or t.time() > _hm(SESSION_END)

def years_to_expiry(expiry):
    exp = dt.datetime.fromisoformat(expiry[:10]).replace(hour=15, minute=30, tzinfo=IST)
    return max((exp - now_ist()).total_seconds(), 60) / (365 * 24 * 3600)

LOT_SIZE = {}    # underlying -> lot size (units per lot)
CONTRACTS = {}   # name -> {"expiry": "YYYY-MM-DD", "strikes": [(K, ce_key, pe_key), ...]}

def _expiry_date(v):
    try:
        if isinstance(v, (int, float)) or str(v).isdigit():
            return dt.datetime.fromtimestamp(float(v) / 1000, IST).date()
        return dt.date.fromisoformat(str(v)[:10])
    except Exception:
        return None

def build_universe():
    """name -> underlying instrument_key for every underlying that has options. Also fills CONTRACTS
    (nearest non-expiry-day expiry, every strike with its CE/PE instrument keys) from the same master file,
    so the batched-quote mode needs no per-underlying API calls."""
    uni, raw, eq_names = {}, collections.defaultdict(list), {}
    CONTRACTS.clear()
    LOT_SIZE.clear()
    try:
        for seg_file in ("NSE", "BSE"):
            url = f"https://assets.upstox.com/market-quote/instruments/exchange/{seg_file}.json.gz"
            data = requests.get(url, timeout=90).content
            for ins in json.loads(gzip.GzipFile(fileobj=io.BytesIO(data)).read()):
                if ins.get("segment") == "NSE_EQ" and ins.get("instrument_type") == "EQ" and ins.get("name"):
                    eq_names[ins.get("instrument_key")] = ins["name"]
                if ins.get("segment") in ("NSE_FO", "BSE_FO") and ins.get("instrument_type") in ("CE", "PE"):
                    sym, key = ins.get("underlying_symbol"), ins.get("underlying_key")
                    if not sym or not key:
                        continue
                    if ins.get("underlying_type") == "INDEX" and sym not in INDEX_NAMES:
                        continue
                    uni[sym] = key
                    raw[sym].append((_expiry_date(ins.get("expiry")), ins.get("strike_price"),
                                     ins["instrument_type"], ins.get("instrument_key")))
                    if ins.get("lot_size"):
                        LOT_SIZE[sym] = int(ins["lot_size"])
    except Exception as e:
        log.warning("instrument master failed (%s) -> fallback list", e)
    for sym, key in uni.items():
        if key in eq_names:
            astro.NAMES_EXTRA[sym] = eq_names[key]
    today = now_ist().date()
    for sym, items in raw.items():
        exps = sorted({e for e, *_ in items if e and e > today})
        if not exps:
            continue
        by_k = collections.defaultdict(dict)
        for e, k, t, key in items:
            if e == exps[0] and k and key:
                by_k[float(k)][t] = key
        strikes = sorted((k, v["CE"], v["PE"]) for k, v in by_k.items() if "CE" in v and "PE" in v)
        if len(strikes) >= 2 * NEAR + 3:
            CONTRACTS[sym] = {"expiry": exps[0].isoformat(), "strikes": strikes}
    return uni or dict(FALLBACK_UNIVERSE)

_expiry_cache = {}
def nearest_expiry(key):
    today = now_ist().date().isoformat()
    hit = _expiry_cache.get(key)
    if hit and hit[0] == today:
        return hit[1]
    contracts = api_get("/option/contract", {"instrument_key": key})
    for c in contracts:
        if c.get("lot_size") and c.get("underlying_symbol"):
            LOT_SIZE[c["underlying_symbol"]] = int(c["lot_size"])
    exps = sorted({str(c["expiry"])[:10] for c in contracts if str(c["expiry"])[:10] > today})
    _expiry_cache[key] = (today, exps[0])
    return exps[0]

# ---------------- batched market quotes (replaces the per-name option chain) ----------------
_chunk = [QUOTE_CHUNK]

def fetch_quotes(keys):
    """Full market quotes for many instrument keys in a few calls. Returns {instrument_token: quote}."""
    out, i = {}, 0
    while i < len(keys):
        part = keys[i:i + _chunk[0]]
        try:
            data = api_get("/market-quote/quotes", {"instrument_key": ",".join(part)})
        except requests.HTTPError as e:
            code = e.response.status_code if e.response is not None else 0
            if code in (400, 414) and _chunk[0] > 40:       # URL too long -> halve and retry
                _chunk[0] //= 2
                log.warning("quotes request rejected (%s), chunk now %d", code, _chunk[0])
                continue
            raise
        for v in (data or {}).values():
            tok = v.get("instrument_token")
            if tok:
                out[tok] = v
        i += len(part)
    return out

def _px(qd, side):
    arr = ((qd.get("depth") or {}).get(side)) or []
    return (arr[0].get("price") or 0) if arr else 0

def _qty(qd, side):
    arr = ((qd.get("depth") or {}).get(side)) or []
    return (arr[0].get("quantity") or 0) if arr else 0

def side_from_quote(key, qd):
    if not key or not qd:
        return None
    return {"instrument_key": key,
            "market_data": {"ltp": qd.get("last_price") or 0, "oi": qd.get("oi") or 0,
                            "volume": qd.get("volume") or 0, "bid_price": _px(qd, "buy"),
                            "ask_price": _px(qd, "sell"), "ts": qd.get("timestamp"),
                            "bid_qty": _qty(qd, "buy"), "ask_qty": _qty(qd, "sell")}}

def window_plan(contract, S):
    """Strikes around spot. Both legs for the inner strikes (parity needs them), only the OTM leg further out
    (the smile only needs those) -> about 21 keys per underlying instead of 30."""
    strikes = contract["strikes"]
    i = min(range(len(strikes)), key=lambda j: abs(strikes[j][0] - S))
    plan = []
    for j in range(max(0, i - WINDOW_STRIKES), min(len(strikes), i + WINDOW_STRIKES + 1)):
        K, ce, pe = strikes[j]
        if abs(j - i) <= NEAR + 1:
            plan.append((K, ce, pe))
        elif K < S:
            plan.append((K, None, pe))
        else:
            plan.append((K, ce, None))
    return plan

def rows_from_quotes(plan, quotes, S):
    return [{"strike_price": K, "underlying_spot_price": S,
             "call_options": side_from_quote(ce, quotes.get(ce)),
             "put_options": side_from_quote(pe, quotes.get(pe))} for K, ce, pe in plan]

def size_ok(name, q, lots=None):
    """Best bid AND best ask must each show >= MIN_LOTS lots (fail closed when the lot size is unknown)."""
    if MIN_LOTS <= 0 and lots is None:
        return True
    lot = LOT_SIZE.get(name)
    if not lot:
        return False
    need = (MIN_LOTS if lots is None else lots) * lot
    return q.get("bid_qty", 0) >= need and q.get("ask_qty", 0) >= need

def ltp_ok(q):
    """Entry sanity: the last trade must be close to the quote. An ask far below the last trade (or a bid far
    above it) is an orphan / stale order, not a price you can actually get."""
    if LTP_BAND <= 0:
        return True
    l = q.get("ltp") or 0
    return l > 0 and q["bid"] * (1 - LTP_BAND) <= l <= q["ask"] * (1 + LTP_BAND)

def fresh_ok(q):
    a = age_s(q.get("ts"))
    return MAX_QUOTE_AGE_SEC <= 0 or a == "" or a <= MAX_QUOTE_AGE_SEC

def age_s(ts):
    try:
        return round((now_ist() - dt.datetime.fromisoformat(ts)).total_seconds(), 1)
    except Exception:
        return ""

_rv_cache = {}
def realised_vol(ukey):
    """Annualised close-to-close vol over RV_DAYS (Poon-Granger: sanity anchor for implied vol)."""
    today = now_ist().date().isoformat()
    hit = _rv_cache.get(ukey)
    if hit and hit[0] == today:
        return hit[1]
    rv = None
    try:
        frm = (now_ist().date() - dt.timedelta(days=45)).isoformat()
        data = api_get(f"/historical-candle/{urlquote(ukey, safe='')}/day/{today}/{frm}", {})
        closes = [c[4] for c in data["candles"]][:RV_DAYS + 1]      # newest first
        if len(closes) >= 10:
            rets = np.diff(np.log(closes[::-1]))
            rv = float(np.std(rets, ddof=1) * math.sqrt(252))
    except Exception as e:
        log.warning("rv %s: %s", ukey, e)
    _rv_cache[ukey] = (today, rv)
    return rv

# ---------------- pricing: Black-76 + Bachelier + Greeks ----------------
def black76(F, K, T, r, sig, cp):
    D, s = math.exp(-r * T), sig * math.sqrt(T)
    d1 = (math.log(F / K) + 0.5 * s * s) / s
    d2 = d1 - s
    if cp == "CE":
        return D * (F * norm.cdf(d1) - K * norm.cdf(d2))
    return D * (K * norm.cdf(-d2) - F * norm.cdf(-d1))

def iv76(price, F, K, T, r, cp):
    D = math.exp(-r * T)
    intrinsic = D * max(0.0, F - K) if cp == "CE" else D * max(0.0, K - F)
    if price <= intrinsic + 1e-6:
        return None
    try:
        return brentq(lambda s: black76(F, K, T, r, s, cp) - price, 1e-4, 5.0)
    except ValueError:
        return None

def bachelier(F, K, T, r, sn, cp):
    """Terakado / Bachelier: normal model, sn is vol in index points."""
    D, s = math.exp(-r * T), sn * math.sqrt(T)
    d = (F - K) / s
    if cp == "CE":
        return D * ((F - K) * norm.cdf(d) + s * norm.pdf(d))
    return D * ((K - F) * norm.cdf(-d) + s * norm.pdf(d))

def ivn(price, F, K, T, r, cp):
    D = math.exp(-r * T)
    intrinsic = D * max(0.0, F - K) if cp == "CE" else D * max(0.0, K - F)
    if price <= intrinsic + 1e-6:
        return None
    try:
        return brentq(lambda s: bachelier(F, K, T, r, s, cp) - price, 1e-6, F)
    except ValueError:
        return None

def greeks(F, K, T, r, sig, cp):
    D, s = math.exp(-r * T), sig * math.sqrt(T)
    d1 = (math.log(F / K) + 0.5 * s * s) / s
    delta = D * (norm.cdf(d1) if cp == "CE" else norm.cdf(d1) - 1)
    gamma = D * norm.pdf(d1) / (F * s)
    vega = D * F * norm.pdf(d1) * math.sqrt(T) / 100
    p0 = black76(F, K, T, r, sig, cp)
    p1 = black76(F, K, max(T - 1 / 365, 1e-6), r, sig, cp)
    return {"delta": delta, "gamma": gamma, "vega": vega, "theta": p1 - p0}

def quote(side):
    md = (side or {}).get("market_data") or {}
    bid, ask = md.get("bid_price") or 0, md.get("ask_price") or 0
    if bid <= 0 or ask <= 0 or ask < bid:
        return None
    return {"bid": bid, "ask": ask, "mid": (bid + ask) / 2, "ltp": md.get("ltp") or 0,
            "oi": md.get("oi") or 0, "vol": md.get("volume") or 0, "key": side.get("instrument_key"),
            "ts": md.get("ts"), "bid_qty": md.get("bid_qty") or 0, "ask_qty": md.get("ask_qty") or 0}

def implied_forward(rows, atm_idx, T, r):
    fs = []
    for i in range(max(0, atm_idx - NEAR), min(len(rows), atm_idx + NEAR + 1)):
        c, p = quote(rows[i].get("call_options")), quote(rows[i].get("put_options"))
        if c and p:
            fs.append(rows[i]["strike_price"] + math.exp(r * T) * (c["mid"] - p["mid"]))
    return float(np.median(fs)) if fs else None

def smile_tables(rows, F, T, r, lo, hi):
    """OTM-side mids -> Black IV table and Bachelier normal-vol table, keyed by row index."""
    tb, tn = {}, {}
    for i in range(lo, hi):
        K = rows[i]["strike_price"]
        cp, side = ("PE", rows[i].get("put_options")) if K < F else ("CE", rows[i].get("call_options"))
        q = quote(side)
        if not q or (q["ask"] - q["bid"]) / q["mid"] > SMILE_MAX_SPREAD:
            continue
        iv = iv76(q["mid"], F, K, T, r, cp)
        if iv:
            tb[i] = (math.log(K / F), iv)
        sn = ivn(q["mid"], F, K, T, r, cp)
        if sn:
            tn[i] = ((K - F) / F, sn / F)
    return tb, tn

def loo_fit(tab, i, x):
    pts = [v for j, v in tab.items() if j != i]
    if len(pts) < MIN_SMILE_POINTS:
        return None
    xs, ys = zip(*pts)
    a, b, c = np.polyfit(xs, ys, 2)
    return a * x * x + b * x + c

def smile_black(tab, i, K, F):
    s = loo_fit(tab, i, math.log(K / F))
    return s if s is not None and 0.01 < s < 3 else None

def smile_normal(tabn, i, K, F):
    s = loo_fit(tabn, i, (K - F) / F)
    return s * F if s is not None and s > 1e-5 else None

# ---------------- state ----------------
open_signals, cooldown_until, liq_hot, next_due, snaps = {}, {}, {}, {}, {}
liq_score = {}                                         # ATM top-of-book depth in lots (liquidity rank)
pending = {}                                           # option key -> gap seen but not yet persistent
alert_state = {"date": "", "n": 0, "last": 0.0, "plan": "", "names": []}   # daily alert cap + spacing
risk = {"date": "", "targets": 0, "sls": 0, "pause_until": ""}     # risk rules on sent alerts

def wanted(types):
    """Is this signal ('SMILE+STALE' or a set of types) one that ALERT_TYPES lets through?"""
    types = types.split("+") if isinstance(types, str) else types
    return not ALERT_TYPES or bool(ALERT_TYPES & set(types))

def stock_done(name, is_wanted=False):
    """ONE_PER_STOCK_DAY: this underlying already produced a signal today. With ALERT_TYPES, a wanted signal
    is held back only by an earlier wanted signal."""
    names = "wanted_names" if (ALERT_TYPES and is_wanted) else "names"
    return ONE_PER_STOCK_DAY and alert_state.get("date") == now_ist().date().isoformat() \
        and name in alert_state.get(names, [])

def load_risk():
    try:
        risk.update(json.load(open(RISK_FILE)))
    except Exception:
        pass

def save_risk():
    try:
        os.makedirs(os.path.dirname(RISK_FILE) or ".", exist_ok=True)
        json.dump(risk, open(RISK_FILE, "w"))
    except Exception as e:
        log.warning("save_risk: %s", e)

def risk_gate():
    """Why a new alert must not be sent now ('' = send)."""
    if not RISK_RULES:
        return ""
    now, today = now_ist(), now_ist().date().isoformat()
    if risk.get("pause_until") and now.isoformat() < risk["pause_until"]:
        return "paused"
    if risk.get("date") != today:
        risk.update(date=today, targets=0, sls=0)
    if any(not s.get("silent") for s in open_signals.values()):
        return "busy"                         # one sent trade at a time
    if risk["targets"] >= 1:
        return "done"                         # a target ends the day
    if risk["sls"] >= 2:
        return "paused"
    return ""

def _next_market_day(d):
    d += dt.timedelta(days=1)
    while d.weekday() not in MARKET_DAYS:
        d += dt.timedelta(days=1)
    return d

def pause_after_losses():
    """Two stop-losses: no more alerts today, then a pause of random length so there is time to think."""
    choice = random.choices(["0", "1", "1.5", "2"], weights=[20, 35, 20, 25])[0]
    d = _next_market_day(now_ist().date())
    hhmm = SESSION_START
    for _ in range({"0": 0, "1": 1, "1.5": 1, "2": 2}[choice]):
        d = _next_market_day(d)
    if choice == "1.5":
        hhmm = "12:30"
    t = _hm(hhmm)
    until = dt.datetime(d.year, d.month, d.day, t.hour, t.minute, tzinfo=IST)
    risk["pause_until"] = until.isoformat()
    save_risk()
    when = until.strftime("%a %d %b, %I:%M %p").replace(" 0", " ")
    telegram("Two stop-losses today. Alerts are paused until " + when +
             ", so there is time to step back.\nPlease don't increase your position size to recover the loss.")
last_S = {}                                            # last spot per underlying (window centring)
live_state = {"seen": False, "last_change": 0.0}   # has any spot price actually moved this shift?

def market_live():
    """False on holidays / Saturdays / before first tick: quotes are frozen, so no signals."""
    return live_state["seen"] and time.time() - live_state["last_change"] <= FROZEN_SEC

def evaluate_exit(s, q, opp_q, live_iv, live_fair, held):
    """Return (verb, code, detail) or None.  verb is 'TARGET HIT' or 'SL'.
    SL reasons: price/time, time stop, formula (fair < entry), IV drop, opposite leg converged / stopped."""
    bid, ask = q["bid"], q["ask"]
    if held < MIN_HOLD_SEC:                       # you need time to enter: stay quiet, except a real collapse
        if bid <= s["entry"] * (1 - EMERGENCY_SL_PCT):
            return "SL", "SL emergency", "price fell sharply right after entry"
        return None
    decay = max(0.0, 1 - held / TIME_STOP_SEC)
    sl_now = tick_down(s["entry"] - SL_FRACTION * (s["fair0"] - s["entry"]) * decay)
    if bid >= s["target"]:
        return "TARGET HIT", "TARGET", "target reached"
    if bid <= sl_now:
        return "SL", "SL price/time", "price/time stop"
    if held >= TIME_STOP_SEC:
        if bid >= s["entry"]:
            return "TIME EXIT", "TIME EXIT", "time stop at a profit"
        return "SL", "SL time stop", "time stop, gap did not close"
    if held < GAP_CLOSED_MIN_SEC:
        return None
    if live_fair and ask >= 0.98 * live_fair:
        if bid >= s["entry"]:
            return "GAP CLOSED", "GAP CLOSED", "gap closed"
        return "SL", "SL gap closed", "gap closed without profit"
    if live_fair and live_fair < s["entry"]:
        return "SL", "SL formula", f"formula: fair {live_fair:.2f} fell below entry {s['entry']:.2f}"
    if live_iv and s.get("entry_iv") and live_iv <= s["entry_iv"] * (1 - IV_SL_DROP):
        return "SL", "SL IV", f"IV fell to {live_iv*100:.1f}% from {s['entry_iv']*100:.1f}%"
    o = s.get("opp")
    if o and o.get("armed") and opp_q:
        if opp_q["mid"] <= o["fair"] * (1 + OPP_TOL):
            return "SL", "SL opposite fair", f"opposite {o['label']} reached its fair {o['fair']:.2f}"
        if opp_q["ask"] >= o["sl"]:
            return "SL", "SL opposite SL", f"opposite {o['label']} hit its SL {o['sl']:.2f}"
    return None

def close_signal(key, s, name, res, bid, opp_q, held):
    verb, code, detail = res
    if s.get("silent"):
        pass                                  # astro-blocked paper trade: recorded, never sent
    elif verb == "SL":
        telegram(f"SL ALERT: EXIT {s['label']} at {bid:.2f}\nReason: {detail}" if bid
                 else f"SL ALERT: EXIT {s['label']} at market\nReason: {detail}")
    elif verb == "GAP CLOSED":
        telegram(f"GAP CLOSED: EXIT {s['label']} at {bid:.2f}")
    elif verb == "TIME EXIT":
        telegram(f"TIME EXIT: EXIT {s['label']} at {bid:.2f}")
    else:
        telegram(f"TARGET HIT: EXIT {s['label']} at {bid:.2f}")
    if RISK_RULES and not s.get("silent"):
        today = now_ist().date().isoformat()
        if risk.get("date") != today:
            risk.update(date=today, targets=0, sls=0)
        if verb == "SL":
            risk["sls"] += 1
            if risk["sls"] == 2:
                pause_after_losses()
        elif verb == "TARGET HIT":
            risk["targets"] += 1
            telegram("Target reached. No more alerts today.")
        save_risk()
    pnl = (bid - s["entry"]) / s["entry"] * 100 if bid else ""
    record("EXIT", symbol=name, label=s["label"], types=s["types"], entry=s["entry"], reason=code,
           astro_state=s.get("astro_state", ""), astro_score=s.get("astro_score", ""),
           exit_px=round(bid, 2) if bid else "", pnl_pct=round(pnl, 2) if bid else "", held_s=int(held),
           personal=s.get("personal", ""))
    o = s.get("opp")
    if o:   # the opposite leg is only recorded (never alerted): short at bid, bought back at ask
        ask = opp_q["ask"] if opp_q else None
        record("SHADOW_EXIT", symbol=name, label=o["label"], pair=s["label"], types=s["types"],
               entry=o["entry"], fair=o["fair"], reason=code, exit_px=round(ask, 2) if ask else "",
               pnl_pct=round((o["entry"] - ask) / o["entry"] * 100, 2) if ask else "", held_s=int(held))
    cooldown_until[key] = time.time() + COOLDOWN_SEC
    open_signals.pop(key, None)

def manage_open(name, rows, F, T, r, tab, quotes):
    for key, s in list(open_signals.items()):
        if s["name"] != name:
            continue
        q = quotes.get(key)
        held = time.time() - s["t0"]
        o = s.get("opp")
        opp_q = quotes.get(o["key"]) if o else None
        if not q:
            if held >= TIME_STOP_SEC:
                close_signal(key, s, name, ("SL", "SL time stop", "no quote after time stop"), None, opp_q, held)
            continue
        lot = LOT_SIZE.get(name)
        if EXIT_MIN_LOTS and lot and q.get("bid_qty", 0) < EXIT_MIN_LOTS * lot and held < TIME_STOP_SEC:
            continue          # bid is a thin / orphan order: not an exit price you could really get
        live_fair = None
        idx = next((i for i, rw in enumerate(rows) if rw["strike_price"] == s["K"]), None)
        if idx is not None:
            sig = smile_black(tab, idx, s["K"], F)
            if sig:
                live_fair = black76(F, s["K"], T, r, sig, s["cp"])
        live_iv = iv76(q["bid"], F, s["K"], T, r, s["cp"])
        res = evaluate_exit(s, q, opp_q, live_iv, live_fair, held)
        if res:
            close_signal(key, s, name, res, q["bid"], opp_q, held)

def opposite_leg(rows, i, cp, K, F, T, r, sigB, sigN, F_spot, prev, types):
    """The other leg at the same strike (e.g. 24050 PE when we BUY 24050 CE). Never alerted, only
    recorded and watched: if it is rich vs its fair and later falls to that fair (or hits its SL),
    that closes our BUY."""
    ocp = "PE" if cp == "CE" else "CE"
    oq = quote(rows[i].get("put_options" if cp == "CE" else "call_options"))
    if not oq:
        return None
    fair = None
    if "STALE" in types and F_spot and prev and prev["iv"].get(oq["key"]):
        fair = black76(F_spot, K, T, r, prev["iv"][oq["key"]], ocp)
    elif sigB and sigN:
        fair = 0.5 * (black76(F, K, T, r, sigB, ocp) + bachelier(F, K, T, r, sigN, ocp))
    elif sigB:
        fair = black76(F, K, T, r, sigB, ocp)
    if not fair or fair <= 0:
        return None
    entry = oq["bid"]                                   # a short would be sold at the bid
    armed = bool(oq["mid"] > fair * (1 + OPP_MIN_RICH))
    return {"key": oq["key"], "label": "", "cp": ocp, "entry": float(entry), "fair": round(float(fair), 2),
            "armed": armed, "sl": round(entry + SL_FRACTION * (entry - fair), 2) if armed else None}

def blocked_by(name, q):
    """The first basic check an option fails, or None."""
    if q["oi"] < MIN_OI:
        return "open interest"
    if MIN_PREMIUM and q["ask"] < MIN_PREMIUM:
        return "low price"
    if MAX_SPREAD_PCT and (q["ask"] - q["bid"]) / q["mid"] > MAX_SPREAD_PCT:
        return "wide spread"
    if not size_ok(name, q):
        return "few lots"
    if not ltp_ok(q):
        return "last trade far away"
    if not fresh_ok(q):
        return "old quote"
    return None

# ---- silent study of smaller gaps: buy at the ask, look at the bid 1 and 5 minutes later. Nothing is sent or traded. ----
STUDY_MIN = float(os.environ.get("STUDY_MIN_GAP", "0.03"))      # 0 = off
STUDY_FILE = os.path.join(os.path.dirname(STATE_FILE) or ".", "study.json")
study = {}            # "STALE 3-4%" -> [count, sum, wins, count, sum, wins] after 1 minute, then after 5 minutes
_watch, _watched = {}, set()

def study_add(name, q, kind, gap):
    top = alert_state.setdefault("top", {}) if alert_state.get("topdate") == now_ist().date().isoformat() else {}
    if gap > top.get(kind, 0):
        top[kind] = round(gap, 4)
        alert_state.update(topdate=now_ist().date().isoformat(), top=top)
    if not STUDY_MIN or gap < STUDY_MIN or (kind, q["key"]) in _watched:
        return
    bucket = "7%+" if gap >= 0.07 else "5-7%" if gap >= 0.05 else "4-5%" if gap >= 0.04 else "3-4%"
    _watched.add((kind, q["key"]))                              # each option once per shift and type
    _watch[(kind, q["key"])] = {"name": name, "row": f"{kind} {bucket}", "ask": q["ask"], "t": time.time(), "one": False}

def study_check(name, quotes):
    now = time.time()
    for k, w in list(_watch.items()):
        if w["name"] != name:
            continue
        age, q = now - w["t"], quotes.get(k[1])
        if age > 600:
            _watch.pop(k)
            continue
        if not q:
            continue
        res = (q["bid"] - w["ask"]) / w["ask"] * 100
        r = study.setdefault(w["row"], [0, 0.0, 0, 0, 0.0, 0])
        if not w["one"] and age >= 60:
            w["one"] = True
            if age <= 120:                                      # rarely scanned stocks can miss the 1-minute look
                r[0] += 1; r[1] += res; r[2] += res > 0
        if age >= 300:
            r[3] += 1; r[4] += res; r[5] += res > 0
            _watch.pop(k)

def study_line():
    rows = [f"{k}: {r[3]} cases, 1 min {r[1] / r[0]:+.1f}%, 5 min {r[4] / r[3]:+.1f}%, {100 * r[5] / r[3]:.0f}% up" if r[0] else
            f"{k}: {r[3]} cases, 5 min {r[4] / r[3]:+.1f}%, {100 * r[5] / r[3]:.0f}% up"
            for k, r in sorted(study.items()) if r[3]]
    return ("\nSmaller gaps study, all days (buy at ask, sell at bid, before charges):\n" + "\n".join(rows)) if rows else ""

def study_save():
    try:
        os.makedirs(os.path.dirname(STUDY_FILE) or ".", exist_ok=True)
        with open(STUDY_FILE, "w") as f:
            json.dump(study, f)
    except OSError as e:
        log.warning("study: %s", e)

def study_load():
    try:
        study.update(json.load(open(STUDY_FILE)))
    except (OSError, ValueError):
        pass

_tallied = set()
def tally(what, key):
    """Counts each option once per shift, never by name: these totals go to the public log."""
    if (what, key) not in _tallied:
        _tallied.add((what, key))
        count(what)

stale_ref = {}      # option key -> IV and basis from just before the stock moved, while a STALE gap is being held

def find_signal(name, rows, S, F, T, r, atm_idx, tab, tabn, regime_ok, prev, quotes):
    D = math.exp(-r * T)
    lo, hi = max(0, atm_idx - NEAR), min(len(rows), atm_idx + NEAR + 1)

    # stale-quote gate (Muravyev): spot moved vs previous scan
    F_spot = None
    if prev and time.time() - prev["t"] <= STALE_MAX_AGE and abs(S / prev["S"] - 1) >= MIN_SPOT_MOVE:
        F_spot = S * prev["basis"]
        count("stock jumps")

    # parity implied forwards per strike (mid, bid, ask)
    par = {}
    for i in range(lo, hi):
        c, p = quote(rows[i].get("call_options")), quote(rows[i].get("put_options"))
        if c and p:
            K = rows[i]["strike_price"]
            par[i] = {"mid": K + (c["mid"] - p["mid"]) / D,
                      "bid": K + (c["bid"] - p["ask"]) / D,
                      "ask": K + (c["ask"] - p["bid"]) / D, "c": c, "p": p}

    best = None
    for i in range(lo, hi):
        K = rows[i]["strike_price"]
        sigB = smile_black(tab, i, K, F)
        sigN = smile_normal(tabn, i, K, F)
        others = [v["mid"] for j, v in par.items() if j != i]
        Fmed = float(np.median(others)) if len(others) >= 2 else None
        for cp, side in (("CE", rows[i].get("call_options")), ("PE", rows[i].get("put_options"))):
            q = quote(side)
            if not q or q["key"] in open_signals or cooldown_until.get(q["key"], 0) > time.time():
                continue
            ask = q["ask"]
            tally("options checked", q["key"])
            why = blocked_by(name, q)
            if why:
                if sigB and ask > 0 and (black76(F, K, T, r, sigB, cp) - ask) / ask >= THRESHOLD:
                    tally("gap stopped by " + why, q["key"])
                continue
            tally("good options", q["key"])
            hits = {}   # type -> (gap, fair)

            # PARITY confirmer
            parity_fair = None
            if Fmed is not None and i in par:
                other = par[i]["p"] if cp == "CE" else par[i]["c"]
                parity_fair = (other["mid"] + D * (Fmed - K)) if cp == "CE" else (other["mid"] - D * (Fmed - K))
                lowside = par[i]["ask"] < Fmed - PARITY_TOL * F if cp == "CE" else par[i]["bid"] > Fmed + PARITY_TOL * F
                if lowside and (parity_fair - ask) / ask >= THRESHOLD:
                    hits["PARITY"] = ((parity_fair - ask) / ask, parity_fair)

            # SMILE: Black-76 AND Bachelier agree, vol regime sane, parity does not contradict
            if sigB and sigN and regime_ok:
                fB, fN = black76(F, K, T, r, sigB, cp), bachelier(F, K, T, r, sigN, cp)
                if parity_fair is None or parity_fair >= ask:
                    study_add(name, q, "SMILE", (min(fB, fN) - ask) / ask)
                if min(fB, fN) > 0 and (fB - ask) / ask >= THRESHOLD and (fN - ask) / ask >= THRESHOLD:
                    if parity_fair is None or parity_fair >= ask:
                        f = min(fB, fN)
                        hits["SMILE"] = ((f - ask) / ask, f)

            # STALE: re-price at new spot with the option's own old IV
            # The entry hold needs the gap to last several scans, but each scan replaces the snapshot, so the
            # pre-move IV is remembered: the gap counts only while the quote still has not caught up.
            ref = stale_ref.get(q["key"])
            if ref and time.time() - ref["t0"] > STALE_REF_SEC:
                stale_ref.pop(q["key"], None)
                ref = None
            if ref is None and F_spot and prev["iv"].get(q["key"]):
                ref = {"iv": prev["iv"][q["key"]], "basis": prev["basis"], "t0": time.time()}
            if ref:
                fS = black76(S * ref["basis"], K, T, r, ref["iv"], cp)
                study_add(name, q, "STALE", (fS - ask) / ask)
                if (fS - ask) / ask >= THRESHOLD:
                    hits["STALE"] = ((fS - ask) / ask, fS)
                    stale_ref[q["key"]] = ref
                else:
                    stale_ref.pop(q["key"], None)

            if not ({"SMILE", "STALE"} & set(hits)):
                continue
            tally("gap passed the basic checks", q["key"])
            want = wanted(hits)
            chosen = bool(ALERT_TYPES) and want
            if stock_done(name, want):
                continue
            # one open trade per underlying; an unwanted silent paper trade does not hold back a wanted signal
            if any(x["name"] == name and not (chosen and not wanted(x.get("types", ""))) for x in open_signals.values()):
                continue
            fair = min(v[1] for v in hits.values())            # conservative target
            gap = (fair - ask) / ask
            spread = (q["ask"] - q["bid"]) / q["mid"]
            agree = len(hits) >= 2
            # "few but best": two independent signal types agree, or one type with a big gap;
            # and the gap must clearly beat the cost of crossing the spread
            if not (agree or chosen or gap >= STRONG_GAP) or gap < MIN_GAP_SPREAD_MULT * spread:
                tally("gap too small for its spread or signal type", q["key"])
                continue
            score = gap / max(spread, 0.005) * (1.5 if agree else 1.0)
            if chosen:
                score += 1e6                                      # a wanted signal always beats an unwanted one
            if gap >= THRESHOLD and (best is None or score > best["score"]):
                types = "+".join(sorted(hits))
                opp = opposite_leg(rows, i, cp, K, F, T, r, sigB, sigN, F_spot, prev, types)
                if opp:
                    opp["label"] = f"{name} {K:g} {opp['cp']}"
                best = {"gap": gap, "K": K, "cp": cp, "q": q, "fair": fair, "i": i, "score": score,
                        "types": types, "sigB": sigB or 0.2, "opp": opp}
    return best

def process_chain(name, ukey, expiry, rows, meta=None):
    """Analyse one underlying's rows (from the batch quotes or the legacy chain). Manages open trades,
    updates the snapshot and returns a candidate context (not yet alerted) or None."""
    meta = meta or {}
    r = RISK_FREE
    if len(rows) < 2 * NEAR + 3:
        return None
    S = rows[0]["underlying_spot_price"]
    T = years_to_expiry(expiry)
    atm_idx = min(range(len(rows)), key=lambda i: abs(rows[i]["strike_price"] - S))

    quotes = {}
    for rw in rows:
        for side in (rw.get("call_options"), rw.get("put_options")):
            q = quote(side)
            if q:
                quotes[q["key"]] = q

    c0, p0 = quote(rows[atm_idx].get("call_options")), quote(rows[atm_idx].get("put_options"))
    liq_hot[name] = bool(c0 and p0 and
                         (not MAX_SPREAD_PCT or max((c0["ask"] - c0["bid"]) / c0["mid"], (p0["ask"] - p0["bid"]) / p0["mid"]) <= MAX_SPREAD_PCT)
                         and min(c0["oi"], p0["oi"]) >= MIN_OI
                         and size_ok(name, c0) and size_ok(name, p0))
    lot = LOT_SIZE.get(name) or 0
    liq_score[name] = (min(c0["bid_qty"], c0["ask_qty"], p0["bid_qty"], p0["ask_qty"]) / lot) if (c0 and p0 and lot) else 0.0

    F = implied_forward(rows, atm_idx, T, r) or S * math.exp(r * T)
    lo, hi = max(0, atm_idx - SMILE_WINDOW), min(len(rows), atm_idx + SMILE_WINDOW + 1)
    tab, tabn = smile_tables(rows, F, T, r, lo, hi)

    # Poon-Granger regime check (only for liquid names: one extra history call per name per day)
    K_atm = rows[atm_idx]["strike_price"]
    sig_atm = loo_fit(tab, -1, math.log(K_atm / F)) if len(tab) >= MIN_SMILE_POINTS else None
    rv = realised_vol(ukey) if (RV_FILTER and sig_atm) else None
    ratio = (sig_atm / rv) if (sig_atm and rv) else None
    regime_ok = (not RV_FILTER) or ratio is None or RV_MIN_RATIO <= ratio <= RV_MAX_RATIO

    manage_open(name, rows, F, T, r, tab, quotes)
    study_check(name, quotes)

    prev = snaps.get(name)
    if prev and prev.get("expiry") != expiry:
        prev = None
    if prev and S != prev["S"]:
        live_state["seen"], live_state["last_change"] = True, time.time()
    best = None
    sa = meta.get("spot_age", "")
    spot_fresh = MAX_QUOTE_AGE_SEC <= 0 or sa == "" or sa <= MAX_QUOTE_AGE_SEC
    if market_live() and spot_fresh and (not MAX_OPEN or sum(1 for x in open_signals.values() if not x.get("silent")) < MAX_OPEN) \
            and (ALERT_TYPES or not any(s["name"] == name for s in open_signals.values())):
        best = find_signal(name, rows, S, F, T, r, atm_idx, tab, tabn, regime_ok, prev, quotes)

    iv_now, vol_now = {}, {}
    for i in range(max(0, atm_idx - NEAR), min(len(rows), atm_idx + NEAR + 1)):
        for cp, side in (("CE", rows[i].get("call_options")), ("PE", rows[i].get("put_options"))):
            q = quote(side)
            if q:
                iv = iv76(q["mid"], F, rows[i]["strike_price"], T, r, cp)
                if iv:
                    iv_now[q["key"]] = iv
                vol_now[q["key"]] = q["vol"]
    snaps[name] = {"t": time.time(), "S": S, "basis": F / S, "iv": iv_now,
                   "vol": vol_now, "expiry": expiry}
    if not best:
        return None
    return {"name": name, "ukey": ukey, "best": best, "S": S, "F": F, "T": T, "r": r,
            "expiry": expiry, "ratio": ratio, "meta": meta}

def count(what):
    """Day totals for the summary, so a silent day can be explained."""
    today = now_ist().date().isoformat()
    if alert_state.get("fdate") != today:
        alert_state.update(fdate=today, funnel={})
    f = alert_state.setdefault("funnel", {})
    f[what] = f.get(what, 0) + 1

def funnel_line():
    f = alert_state.get("funnel", {}) if alert_state.get("fdate") == now_ist().date().isoformat() else {}
    stopped = sorted(((v, k[len("gap stopped by "):]) for k, v in f.items() if k.startswith("gap stopped by ")), reverse=True)
    top = alert_state.get("top", {}) if alert_state.get("topdate") == now_ist().date().isoformat() else {}
    return (f"\nOptions checked: {f.get('options checked', 0)} , good enough to trade: {f.get('good options', 0)}"
            f"\nStock jumps seen: {f.get('stock jumps', 0)}"
            f"\nBiggest gap on a good option: " +
            (", ".join(f"{k} {100 * v:.1f}%" for k, v in sorted(top.items())) or "none") + " (7% needed)"
            f"\n7% gaps stopped by: " + (", ".join(f"{k} {v}" for v, k in stopped) or "none") +
            f"\nPassed the basic checks: {f.get('gap passed the basic checks', 0)}"
            f"\nGaps first seen: {f.get('first seen', 0)} , lasted long enough: {f.get('held 20 s', 0)}")

def note_drop(why):
    """Count signals dropped by the live re-check. The log is public, so it never names the option."""
    drops = alert_state.setdefault("drops", {})
    drops[why] = drops.get(why, 0) + 1
    log.warning("live re-check dropped a signal: %s", why)

def drops_line():
    d = alert_state.get("drops") if alert_state.get("date") == now_ist().date().isoformat() else None
    if not d:
        return ""
    return (f"\nDropped by the last-second price check: {sum(d.values())} ("
            + ", ".join(f"{k} {v}" for k, v in sorted(d.items(), key=lambda x: -x[1])) + ")")

def emit_signal(ctx):
    """Caps -> live confirmation -> open the trade -> record -> Telegram BUY alert."""
    best, name, S, F, T, r = ctx["best"], ctx["name"], ctx["S"], ctx["F"], ctx["T"], ctx["r"]
    q, K, cp, fair = best["q"], best["K"], best["cp"], best["fair"]
    seen = 0.0
    if ENTRY_HOLD_SEC > 0 or ENTRY_MIN_OBS > 1:   # hold: a gap that vanishes in seconds is not something you can enter
        now, p = time.time(), pending.get(q["key"])
        if p is None or now - p["last"] > PENDING_RESET_SEC:
            pending[q["key"]] = {"name": name, "first": now, "last": now, "n": 1}
            count("first seen")
            return False
        p["last"], p["n"] = now, p["n"] + 1
        seen = now - p["first"]
        if seen < ENTRY_HOLD_SEC or p["n"] < ENTRY_MIN_OBS:
            return False
        pending.pop(q["key"], None)
        count("held 20 s")
    today = now_ist().date().isoformat()
    if alert_state["date"] != today:
        alert_state.update(date=today, n=0, last=0.0, names=[], wanted_names=[], drops={})
    if MAX_ALERTS_PER_DAY and alert_state["n"] >= MAX_ALERTS_PER_DAY:
        log.info("skip %s %s: daily alert cap reached", name, K)
        return False
    if time.time() - alert_state["last"] < MIN_ALERT_GAP_SEC:
        return False

    entry, chain_ask, spot_age = q["ask"], q["ask"], ctx["meta"].get("spot_age", "")
    bid, bid_qty, ask_qty = q["bid"], q.get("bid_qty", 0), q.get("ask_qty", 0)
    gap = best["gap"]
    if CONFIRM:       # re-quote the option and the underlying together right before alerting
        try:
            lq = fetch_quotes([q["key"], ctx["ukey"]])
            oq, uq = lq.get(q["key"]), lq.get(ctx["ukey"])
            live_ask, S_live = _px(oq or {}, "sell"), (uq or {}).get("last_price")
            if not live_ask or not S_live:
                raise ValueError("no live quote")
            iv_ref = iv76(chain_ask, F, K, T, r, cp) or best["sigB"]
            F_live = F * S_live / S
            fair = fair + black76(F_live, K, T, r, iv_ref, cp) - black76(F, K, T, r, iv_ref, cp)
            gap = (fair - live_ask) / live_ask
            live_bid = _px(oq, "buy")
            live_q = {"bid_qty": _qty(oq, "buy"), "ask_qty": _qty(oq, "sell")}
            if live_bid <= 0 or live_bid > live_ask:
                raise ValueError("no live bid")
            live_spread = (live_ask - live_bid) / ((live_ask + live_bid) / 2)
            if (MAX_SPREAD_PCT and live_spread > MAX_SPREAD_PCT) or gap < MIN_GAP_SPREAD_MULT * live_spread:
                raise ValueError("spread too wide on re-quote")
            if not size_ok(name, live_q):
                raise ValueError("too few lots on re-quote")
            entry, bid, bid_qty, ask_qty = live_ask, live_bid, live_q["bid_qty"], live_q["ask_qty"]
            spot_age = age_s((uq or {}).get("timestamp"))
        except Exception as e:
            log.info("skip %s %s %s: not confirmed (%s)", name, K, cp, e)
            note_drop(str(e) if type(e) is ValueError else type(e).__name__)
            cooldown_until[q["key"]] = time.time() + 60
            return False
        if gap < THRESHOLD * 0.85:
            log.info("skip %s %s %s: gap vanished on re-quote (%.1f%%)", name, K, cp, gap * 100)
            note_drop("gap closed")
            cooldown_until[q["key"]] = time.time() + 60
            return False

    lot = LOT_SIZE.get(name) or 0
    bid_lots, ask_lots = (int(x // lot) if lot else "?" for x in (bid_qty, ask_qty))
    spread_pct = (entry - bid) / ((entry + bid) / 2) * 100
    target = tick_down(fair)
    sl = tick_down(entry - SL_FRACTION * (fair - entry))      # internal; announced only when hit
    entry_iv = iv76(entry, F, K, T, r, cp) or 0
    label = f"{name} {K:g} {cp}"
    opp = best.get("opp")

    # astrology overlay (panchang + planets + time of day + the company's listing chart / HQ direction)
    ev, astro_state = None, ""
    if ASTRO_MODE != "off" and astro.AVAILABLE:
        try:
            ev = astro.evaluate(name, now_ist(), ASTRO_BLOCK, ASTRO_MIN, cp=cp, strike=K, spot=S,
                                expiry=ctx["expiry"], require_align=ASTRO_REQUIRE_ALIGN)
            bad = (ASTRO_MODE == "gate" and ev["verdict"] == "Avoid") or \
                  (ASTRO_MODE == "select" and ev["verdict"] != "Favourable")
            astro_state = "blocked" if bad else "allowed"
        except Exception as e:
            log.warning("astro failed for %s: %s", name, e)
    # personal birth chart, then the risk rules: either can keep the alert silent (it is still recorded)
    personal_tag, pb = "", None
    if CHART and ASTRO_PERSONAL != "off":
        try:
            pb = CHART.balas(now_ist())
            personal_tag = CHART.tag(now_ist())
            if ASTRO_PERSONAL == "select" and not pb["picked"] and astro_state != "blocked":
                astro_state = "personal"
        except Exception as e:
            log.warning("personal chart failed: %s", e)
    if not wanted(best["types"]):
        astro_state = "other-type"
    if astro_state not in ("blocked", "personal", "other-type"):
        astro_state = risk_gate() or "allowed"
    silent = astro_state != "allowed"
    alert_state.setdefault("names", []).append(name)
    if wanted(best["types"]):
        alert_state.setdefault("wanted_names", []).append(name)
    open_signals[q["key"]] = {"name": name, "label": label, "K": K, "cp": cp, "entry": entry,
                              "fair0": fair, "target": target, "t0": time.time(),
                              "types": best["types"], "entry_iv": entry_iv, "opp": opp, "silent": silent,
                              "astro_state": astro_state, "astro_score": ev["total"] if ev else "",
                              "astro_verdict": ev["verdict"] if ev else "", "personal": personal_tag}
    ratio = ctx["ratio"]
    record("BUY", symbol=name, label=label, strike=K, cp=cp, types=best["types"], entry=entry, seen_s=round(seen, 1),
           astro_state=astro_state, astro_verdict=ev["verdict"] if ev else "",
           astro_direction=(ev.get("direction", "") + "/" + ev.get("align", "")) if ev else "",
           astro_score=ev["total"] if ev else "",
           astro_tags=("|".join(ev["tags"]) if ev else ""),
           fair=round(fair, 2), target=target, sl=sl, gap_pct=round(gap * 100, 2),
           spot=S, fwd=round(F, 2), iv_rv=round(ratio, 2) if ratio else "",
           quote_age_s=age_s(q.get("ts")), spot_age_s=spot_age,
           fetch_ms=ctx["meta"].get("fetch_ms", ""), chain_ask=chain_ask, personal=personal_tag,
           bid=bid, spread_pct=round(spread_pct, 2), bid_qty=bid_qty, ask_qty=ask_qty, vol=q.get("vol", ""), oi=q.get("oi", ""))
    if opp:
        record("SHADOW_OPEN", symbol=name, label=opp["label"], pair=label, strike=K, cp=opp["cp"],
               types=best["types"], entry=opp["entry"], fair=opp["fair"], target=opp["fair"],
               sl=opp["sl"] if opp["armed"] else "", spot=S, fwd=round(F, 2))
    if silent:
        log.info("not sent %s: %s", label, astro_state)
        return False
    msg = f"BUY {label} at {entry:.2f}\nTarget {target:.2f} , SL next alert"
    if ALERT_TYPES:
        msg = (f"{'+'.join(sorted(ALERT_TYPES & set(best['types'].split('+'))))} SIGNAL (paper trade test)\n{msg}\n"
               f"Gap {gap * 100:.1f}% , stock now {S:g}\n"
               f"Bid {bid:.2f} x {bid_lots} lots , ask {entry:.2f} x {ask_lots} lots , spread {spread_pct:.1f}%\n"
               f"Volume today {q.get('vol', 0):,.0f} , open interest {q.get('oi', 0):,.0f}")
    if ASTRO_TAG and ev:
        msg += "\n" + ev["line"]                    # words only: Favourable / Neutral / Avoid + reasons
    if pb:
        msg += (f"\nYour chart: {pb['tara_name']} tara, Moon {pb['house']} from your Moon"
                f" ({'favourable' if pb['picked'] else 'not favourable'})")
    telegram(msg)
    alert_state["n"] += 1
    alert_state["last"] = time.time()
    log.info("signal %s %s entry %.2f fair %.2f gap %.1f%% score %.0f", label, best["types"], entry, fair,
             gap * 100, best["score"])
    return True

def scan(name, ukey):
    """Legacy per-name option-chain path (DATA_MODE=chain, and the unit tests)."""
    expiry = nearest_expiry(ukey)
    rows = sorted(api_get("/option/chain", {"instrument_key": ukey, "expiry_date": expiry}),
                  key=lambda x: x["strike_price"])
    ctx = process_chain(name, ukey, expiry, rows)
    if ctx:
        emit_signal(ctx)

def select_due(universe, cycle_no):
    """Indices + open trades + the MAX_HOT most liquid names every cycle; everything else every COLD_EVERY-th."""
    now = time.time()
    for k in [k for k, v in pending.items() if now - v["last"] > PENDING_RESET_SEC]:
        del pending[k]
    has_open = {s["name"] for s in open_signals.values()} | {v["name"] for v in pending.values()}
    names = [n for n in universe if n in CONTRACTS]
    must = [n for n in names if n in INDEX_NAMES or n in has_open]
    hot = sorted((n for n in names if n not in must and liq_hot.get(n, True)),
                 key=lambda n: liq_score.get(n, 1e9), reverse=True)[:MAX_HOT]    # unknown names first
    cold = [n for n in names if n not in must and n not in hot]
    return must + hot + (cold if cycle_no % COLD_EVERY == 0 else [])

def run_cycle(universe, cycle_no):
    """One pass in quotes mode: a handful of batched calls cover every due underlying
    (~21 keys each), instead of one option-chain call per name."""
    due = select_due(universe, cycle_no)
    need = [n for n in due if n not in last_S]
    if need:                                   # first pass only: spots to centre the strike windows
        spots = fetch_quotes([universe[n] for n in need])
        for n in need:
            px = (spots.get(universe[n]) or {}).get("last_price")
            if px:
                last_S[n] = px
    plan, keys = {}, []
    for n in due:
        if n not in last_S:
            continue
        plan[n] = window_plan(CONTRACTS[n], last_S[n])
        keys.append(universe[n])
        keys += [k for _, c, p in plan[n] for k in (c, p) if k]
    if not keys:
        return 0
    t0 = time.time()
    quotes = fetch_quotes(keys)
    fetch_ms = int((time.time() - t0) * 1000)
    cands = []
    for n in plan:
        uq = quotes.get(universe[n])
        S = (uq or {}).get("last_price")
        if not S:
            continue
        last_S[n] = S
        rows = rows_from_quotes(plan[n], quotes, S)
        ctx = process_chain(n, universe[n], CONTRACTS[n]["expiry"], rows,
                            {"spot_age": age_s(uq.get("timestamp")), "fetch_ms": fetch_ms})
        if ctx:
            cands.append(ctx)
    for ctx in cands:
        emit_signal(ctx)
    return len(plan)

def interval_for(name):
    if any(s["name"] == name for s in open_signals.values()):
        return INTERVAL_OPEN
    if name in INDEX_NAMES:
        return INTERVAL_INDEX
    return INTERVAL_HOT if liq_hot.get(name, True) else INTERVAL_COLD

def save_state():
    save_risk()
    try:
        os.makedirs(os.path.dirname(STATE_FILE) or ".", exist_ok=True)
        with open(STATE_FILE, "w") as f:
            json.dump({"saved": time.time(), "date": now_ist().date().isoformat(),
                       "open": open_signals, "cooldown": cooldown_until, "snaps": snaps,
                       "rv": _rv_cache, "expiry": _expiry_cache, "alerts": alert_state,
                       "calls": [t for t in limiter.calls if t > time.time() - 1800],
                       "liq": liq_hot, "score": liq_score, "last_S": last_S}, f)
    except Exception as e:
        log.warning("save_state: %s", e)

def load_state():
    study_load()                                                # kept across days, unlike the rest
    return _load_today()

def _load_today():
    """Restore open signals etc. from the previous shift (same day, saved < 30 min ago)."""
    try:
        d = json.load(open(STATE_FILE))
    except Exception:
        return False
    if d.get("date") != now_ist().date().isoformat() or time.time() - d.get("saved", 0) > 1800:
        return False
    open_signals.update(d.get("open", {}))
    cooldown_until.update(d.get("cooldown", {}))
    snaps.update(d.get("snaps", {}))
    alert_state.update(d.get("alerts", {}))
    limiter.calls.extend(d.get("calls", []))        # the 30-minute window does not reset at a shift change
    liq_hot.update(d.get("liq", {})); liq_score.update(d.get("score", {})); last_S.update(d.get("last_S", {}))
    _rv_cache.update({k: tuple(v) for k, v in d.get("rv", {}).items()})
    _expiry_cache.update({k: tuple(v) for k, v in d.get("expiry", {}).items()})
    return True

def daily_summary():
    path = os.path.join(DATA_DIR, f"signals_{now_ist().date().isoformat()}.csv")
    try:
        rows = list(csv.DictReader(open(path)))
    except Exception:
        return "Day summary: no signals today."
    sent = [r for r in rows if r.get("astro_state") in ("allowed", "")]
    blocked = [r for r in rows if r.get("astro_state") not in ("allowed", "")]
    buys = [r for r in sent if r["event"] == "BUY"]
    pnl = [float(r["pnl_pct"]) for r in sent if r["event"] == "EXIT" and r["pnl_pct"] != ""]
    bp = [float(r["pnl_pct"]) for r in blocked if r["event"] == "EXIT" and r["pnl_pct"] != ""]
    txt = f"Day summary {now_ist().date().isoformat()}: {len(buys)} signals"
    if pnl:
        txt += (f", {len(pnl)} closed, win {100*sum(x>0 for x in pnl)/len(pnl):.0f}%, "
                f"avg P/L {sum(pnl)/len(pnl):+.1f}% (at bid, before costs)")
    if blocked:
        txt += (f"\nNot sent (recorded as paper trades): {sum(r['event']=='BUY' for r in blocked)} signals"
                + (f", paper avg P/L {sum(bp)/len(bp):+.1f}%" if bp else ""))
    return txt

def run_session():
    started = time.time()
    if session_over() and not DAEMON:
        # a start that arrives after market hours (GitHub's scheduler can be hours late): stop quietly,
        # no Telegram messages and no next shift
        log.warning("started after the session (%s IST): nothing to do", now_ist().strftime("%a %H:%M"))
        gh_out = os.environ.get("GITHUB_OUTPUT")
        if gh_out:
            with open(gh_out, "a") as f:
                f.write("continue=false\n")
        return
    universe = build_universe()
    watch = os.environ.get("WATCHLIST")
    if watch:
        keep = {w.strip().upper() for w in watch.split(",")} | INDEX_NAMES
        universe = {n: k for n, k in universe.items() if n in keep}
    mode = "quotes" if (DATA_MODE == "quotes" and CONTRACTS) else "chain"
    if DATA_MODE == "quotes" and mode == "chain":
        log.warning("no option contracts loaded from the instrument master -> falling back to chain mode")
    if mode == "chain" and len(universe) > MAX_CHAIN_NAMES:
        keep = [n for n in universe if n in INDEX_NAMES] + [n for n in universe if n not in INDEX_NAMES]
        universe = {n: universe[n] for n in keep[:MAX_CHAIN_NAMES]}
    if ASTRO_MODE != "off" and not astro.AVAILABLE:
        ops("Astro layer is OFF: pyswisseph is not installed.")
    elif ASTRO_MODE != "off" and ASTRO_PLAN and alert_state.get("plan") != now_ist().date().isoformat():
        try:
            telegram(astro.plan_text(now_ist().date(), list(universe), ASTRO_BLOCK, ASTRO_MIN))
            alert_state["plan"] = now_ist().date().isoformat()
        except Exception as e:
            log.warning("astro plan failed: %s", e)
    missing = [n for n in universe if n not in LOT_SIZE]
    if missing:
        log.warning("lot size unknown for %d underlyings (they cannot pass the %g-lot filter)", len(missing), MIN_LOTS)
        if len(missing) == len(universe):
            ops("WARNING: lot sizes could not be read from the instrument master, so the size filter blocks every alert.")
    if mode == "quotes":
        log.info("quotes mode: %d of %d underlyings have option contracts", sum(n in CONTRACTS for n in universe), len(universe))
    for n in universe:
        next_due[n] = 0
    stats["BUY"] = stats["EXIT"] = 0
    live_state.update({"seen": False, "last_change": 0.0})
    restored = load_state()
    load_risk()
    if not restored:
        if CHART and ASTRO_PERSONAL != "off":
            ops(f"Personal chart filter: {ASTRO_PERSONAL} (birth Moon {CHART.describe()})")
        ops(f"Gap scanner started: {len(universe)} underlyings ({mode} mode), window {SESSION_START}-{SESSION_END} IST"
            + (" [DRY RUN]" if DRY_RUN else ""))
    mode_txt = ",".join(sorted(ALERT_TYPES)) or "all"
    if alert_state.get("types_told", "all") != mode_txt:          # say it once when the setting changes
        ops(f"Alerts now: {mode_txt} signals only. Everything else is recorded silently." if ALERT_TYPES
            else "Alerts now: all signal types.")
    alert_state["types_told"] = mode_txt
    by_runtime = False
    warned_frozen = False
    last_rl_msg = 0.0
    last_beat = time.time()
    cycle = 0
    try:
        while True:
            if MAX_RUNTIME_MIN and (time.time() - started) / 60 >= MAX_RUNTIME_MIN:
                by_runtime = True
                break
            if session_over():
                break
            if not market_open():
                time.sleep(30)
                continue
            if not warned_frozen and time.time() - started > 900 and not market_live():
                warned_frozen = True
                ops("No live price movement detected for 15 min (holiday or closed session?). "
                    "Alerts are paused until prices move.")
            t0 = time.time()
            calls0 = limiter.total
            try:
                if mode == "quotes":
                    run_cycle(universe, cycle)
                else:
                    now = time.time()
                    due = sorted((n for n in universe if next_due[n] <= now), key=lambda n: next_due[n])
                    if due:
                        scan(due[0], universe[due[0]])
                        next_due[due[0]] = time.time() + interval_for(due[0])
                    else:
                        time.sleep(0.5)
            except TokenError:
                telegram("Upstox token invalid or expired. Update UPSTOX_ACCESS_TOKEN and restart.")
                sys.exit(2)
            except RateLimited as e:
                log.warning("429 from Upstox, pausing %.0fs (calls in last 30 min: %d)", e.retry_after, limiter.used())
                if time.time() - last_rl_msg > 1800:
                    last_rl_msg = time.time()
                    ops("Upstox rate limit hit; scanner is slowing down automatically.")
            except Exception as e:
                log.warning("cycle error: %s", e)
            cycle += 1
            if time.time() - last_beat > 300:
                last_beat = time.time()
                log.info("heartbeat: cycle %d, %d underlyings, API calls last 30 min %d/%d, open %d, alerts today %d",
                         cycle, len(universe), limiter.used(), LIMIT_PER_30MIN, len(open_signals), alert_state["n"])
            if mode == "quotes":
                # pace so that the calls used by this cycle, repeated for 30 minutes, stay inside the budget
                min_cycle = (limiter.total - calls0) * 1800.0 / LIMIT_PER_30MIN
                time.sleep(max(0.5, max(CYCLE_SEC, min_cycle) - (time.time() - t0)))
    finally:
        log.warning("day totals so far:%s", (funnel_line() + study_line()).replace("\n", " | "))
        study_save()
        save_state()
        carry = by_runtime and not session_over()
        if session_over():
            still = ", ".join(s["label"] for s in open_signals.values())
            ops(daily_summary() + funnel_line() + drops_line() + study_line() + (f"\nStill open at close: {still}" if still else ""))
        elif not carry:
            ops("Scanner stopped unexpectedly.")
        gh_out = os.environ.get("GITHUB_OUTPUT")
        if gh_out:
            with open(gh_out, "a") as f:
                f.write(f"continue={'true' if carry else 'false'}\n")

def sleep_until_next_session():
    t = now_ist()
    nxt = t.replace(hour=9, minute=10, second=0, microsecond=0)
    if t >= nxt:
        nxt += dt.timedelta(days=1)
    while nxt.weekday() >= 5:
        nxt += dt.timedelta(days=1)
    time.sleep(max(60, (nxt - t).total_seconds()))

def main():
    if not DAEMON:
        run_session()
        return
    while True:                       # VPS / Docker mode
        if not session_over():
            run_session()
        sleep_until_next_session()

if __name__ == "__main__":
    main()
