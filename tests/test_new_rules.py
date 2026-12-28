"""Fewer alerts (minimum premium, one per stock per day), the personal birth-chart filter,
the risk rules on sent alerts, and the seals."""
import csv, datetime as dt, glob, hashlib, json, os
import pytest
from conftest import make_chain
from gap_scanner import scanner as g, personal, seal

CHEAP = {(24000, "CE"): 0.85, (24000, "PE"): 1.15}

def rows_of(tmp_path):
    out = []
    for f in sorted(glob.glob(os.path.join(str(tmp_path), "signals_*.csv"))):
        out += list(csv.DictReader(open(f)))
    return out

def go(h):
    h.scan(make_chain()); h.scan(make_chain(perturbs=CHEAP))

def close_all(h, gain):
    """Close every open trade as a target hit (gain=True) or a stop-loss (gain=False)."""
    for key, s in list(g.open_signals.items()):
        res = ("TARGET HIT", "TARGET", "target") if gain else ("SL", "SL price/time", "stop")
        g.close_signal(key, s, s["name"], res, s["entry"] * (1.1 if gain else 0.9), None, 70)

@pytest.fixture(autouse=True)
def clean(monkeypatch, tmp_path):
    g.risk.update({"date": "", "targets": 0, "sls": 0, "pause_until": ""})
    g.alert_state["names"] = []
    monkeypatch.setattr(g, "RISK_FILE", str(tmp_path / "state" / "risk.json"))
    monkeypatch.setattr(g, "CHART", None)
    monkeypatch.setattr(g, "SEALER", seal.Sealer(str(tmp_path)))       # sealing off unless a test turns it on

# ---------- fewer alerts ----------
def test_minimum_premium_blocks_cheap_options(h, monkeypatch):
    monkeypatch.setattr(g, "MIN_PREMIUM", 10_000.0); go(h)
    assert h.msgs == []
    monkeypatch.setattr(g, "MIN_PREMIUM", 1.0); go(h)
    assert h.last.startswith("BUY NIFTY 24000")

def test_one_signal_per_stock_per_day(h, monkeypatch, tmp_path):
    monkeypatch.setattr(g, "ONE_PER_STOCK_DAY", True); go(h)
    assert len(h.msgs) == 1
    close_all(h, True); g.cooldown_until.clear(); h.msgs.clear()
    go(h)
    assert h.msgs == [] and sum(r["event"] == "BUY" for r in rows_of(tmp_path)) == 1

# ---------- personal chart ----------
def test_ajay_birth_moon():
    c = personal.Chart("1989-09-13", "10:50", "Asia/Kolkata")
    assert c.describe() == "Dhanishta nakshatra, Makara rashi"

def test_balas_follow_the_rule():
    c = personal.Chart("1989-09-13", "10:50")
    b = c.balas(dt.datetime(2026, 12, 27, 5, 30, tzinfo=dt.timezone.utc))    # same moment the website test used
    assert (b["tara_name"], b["house"], b["picked"]) == ("Pratyari", 7, False)

def test_chart_reads_secrets(monkeypatch):
    monkeypatch.setenv("BIRTH_DATE", "1989-09-13"); monkeypatch.setenv("BIRTH_TIME", "10:50")
    assert personal.from_env().describe().startswith("Dhanishta")
    monkeypatch.delenv("BIRTH_DATE")
    assert personal.from_env() is None

class FakeChart:
    def __init__(self, picked): self.picked = picked
    def balas(self, when): return {"tara_name": "Sampat" if self.picked else "Vipat", "house": 3, "picked": self.picked}
    def tag(self, when): return ("picked" if self.picked else "skip") + ":x/3"

def test_personal_select_sends_only_picked(h, monkeypatch, tmp_path):
    monkeypatch.setattr(g, "ASTRO_PERSONAL", "select")
    monkeypatch.setattr(g, "CHART", FakeChart(False)); go(h)
    assert h.msgs == []
    buy = [r for r in rows_of(tmp_path) if r["event"] == "BUY"][0]
    assert buy["astro_state"] == "personal" and buy["personal"].startswith("skip")     # still recorded
    close_all(h, True); g.cooldown_until.clear()
    monkeypatch.setattr(g, "CHART", FakeChart(True)); go(h)
    assert h.last.startswith("BUY") and "Your chart: Sampat tara" in h.last

# ---------- risk rules ----------
def test_one_sent_trade_at_a_time(h, monkeypatch):
    monkeypatch.setattr(g, "RISK_RULES", True); go(h)
    assert len(h.msgs) == 1 and g.risk_gate() == "busy"            # another stock's signal would stay silent
    next(iter(g.open_signals.values()))["silent"] = True
    assert g.risk_gate() == ""                                       # silent paper trades don't block

def test_target_ends_the_day(h, monkeypatch):
    monkeypatch.setattr(g, "RISK_RULES", True); go(h)
    close_all(h, True)
    assert "No more alerts today" in h.last
    g.cooldown_until.clear(); h.msgs.clear(); go(h)
    assert h.msgs == []

def test_two_stop_losses_pause(h, monkeypatch):
    monkeypatch.setattr(g, "RISK_RULES", True)
    for _ in range(2):
        go(h); close_all(h, False); g.cooldown_until.clear()
    assert "Alerts are paused until" in h.last and "don't increase" in h.last
    until = dt.datetime.fromisoformat(g.risk["pause_until"])
    assert until.date() > g.now_ist().date()
    assert json.load(open(g.RISK_FILE))["pause_until"] == g.risk["pause_until"]     # survives the shift change
    h.msgs.clear(); go(h)
    assert h.msgs == []

def test_pause_lengths_vary(monkeypatch):
    seen = set()
    monkeypatch.setattr(g, "telegram", lambda t: None)
    for i in range(60):
        g.random.seed(i); g.pause_after_losses(); seen.add(g.risk["pause_until"][:16])
    assert len(seen) >= 3

# ---------- seals ----------
def test_seals_chain_and_verify(h, monkeypatch, tmp_path):
    posted = []
    s = seal.Sealer(str(tmp_path), chat_id="@chan")
    monkeypatch.setattr(s, "_post", lambda text, image=None: posted.append(text) or str(len(posted)))
    monkeypatch.setattr(g, "SEALER", s)
    go(h); close_all(h, True)
    rows = rows_of(tmp_path)
    assert [r["seal"] for r in rows if r["event"] in ("BUY", "EXIT")] == ["1", "2"]
    chain = [ln.split() for ln in open(tmp_path / "chain.txt").read().splitlines()]
    lines = open(glob.glob(str(tmp_path / "seals_*.jsonl"))[0]).read().splitlines()
    prev = seal.GENESIS
    for (seq, ts, digest, msg), line in zip(chain, lines):                # what the website recomputes
        prev = hashlib.sha256((prev + "\n" + line).encode()).hexdigest()
        assert prev == digest and digest in posted[int(seq) - 1]
        assert json.loads(line)["row"]["event"] in ("BUY", "EXIT")
    # the chain continues across shifts
    s2 = seal.Sealer(str(tmp_path), chat_id="@chan")
    assert (s2.seq, s2.prev) == (2, prev)

def test_tampering_breaks_the_seal(tmp_path):
    s = seal.Sealer(str(tmp_path), chat_id="@chan"); s._post = lambda t, image=None: "1"
    s.seal({"ts": "2026-12-28T09:42:00+05:30", "event": "BUY", "pnl_pct": ""})
    line = open(glob.glob(str(tmp_path / "seals_*.jsonl"))[0]).read().splitlines()[0]
    digest = open(tmp_path / "chain.txt").read().split()[2]
    forged = line.replace('"BUY"', '"EXIT"')
    assert hashlib.sha256((seal.GENESIS + "\n" + forged).encode()).hexdigest() != digest

def test_late_start_after_session_stops_quietly(h, monkeypatch, tmp_path):
    out = tmp_path / "gh_out"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    monkeypatch.setattr(g, "session_over", lambda: True)
    monkeypatch.setattr(g, "build_universe", lambda: (_ for _ in ()).throw(AssertionError("should not run")))
    g.run_session()
    assert h.msgs == [] and out.read_text() == "continue=false\n"

def test_card_time_equals_chain_time(tmp_path):
    clock = iter(dt.datetime(2026, 12, 28, 10, 39, 41 + i, tzinfo=g.IST) for i in range(10))
    s = seal.Sealer(str(tmp_path), chat_id="@c", now=lambda: next(clock))
    posted = []
    s._post = lambda text, image=None: posted.append(text) or "1"
    s.seal({"ts": "2026-12-28T10:39:41+05:30", "event": "BUY"})
    chain_ts = open(tmp_path / "chain.txt").read().split()[1]
    assert chain_ts[11:19] in posted[0]
