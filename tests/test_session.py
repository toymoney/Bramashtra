import datetime as dt, json, os, time
from conftest import make_chain
from gap_scanner import scanner as g

def at(monkeypatch, y, m, d, hh, mm):
    monkeypatch.setattr(g, "now_ist", lambda: dt.datetime(y, m, d, hh, mm, tzinfo=g.IST))

def test_window_mon_to_sat_0915_to_1515(monkeypatch):
    at(monkeypatch, 2026, 12, 14, 9, 15); assert g.market_open()          # Monday 09:15
    at(monkeypatch, 2026, 12, 14, 9, 14); assert not g.market_open()
    at(monkeypatch, 2026, 12, 14, 15, 15); assert g.market_open()
    at(monkeypatch, 2026, 12, 14, 15, 16); assert not g.market_open() and g.session_over()
    at(monkeypatch, 2026, 12, 12, 10, 0); assert g.market_open()          # Saturday
    at(monkeypatch, 2026, 12, 13, 10, 0); assert not g.market_open() and g.session_over()  # Sunday

def test_frozen_market_gives_no_signals(h):
    g.live_state.update({"seen": False, "last_change": 0.0})
    h.scan(make_chain()); h.scan(make_chain(perturb=(24050, "CE"), mult=0.85))
    assert h.msgs == []                       # same spot twice -> looks closed -> no alert

def test_market_goes_frozen_after_10_min(h):
    g.live_state.update({"seen": True, "last_change": time.time() - g.FROZEN_SEC - 5})
    h.scan(make_chain()); h.scan(make_chain(perturb=(24050, "CE"), mult=0.85))
    assert h.msgs == []

def test_state_survives_shift_handover(h):
    h.scan(make_chain()); h.scan(make_chain(perturb=(24050, "CE"), mult=0.85))
    assert len(g.open_signals) == 1
    g.save_state()
    g.open_signals.clear(); g.snaps.clear()
    assert g.load_state() is True
    assert len(g.open_signals) == 1 and "NIFTY" in g.snaps

def test_old_state_is_ignored(h):
    g.save_state()
    d = json.load(open(g.STATE_FILE)); d["saved"] -= 3600
    json.dump(d, open(g.STATE_FILE, "w"))
    assert g.load_state() is False

def test_daily_summary_text(h):
    h.scan(make_chain()); h.scan(make_chain(perturb=(24050, "CE"), mult=0.85))
    for s in g.open_signals.values(): s["t0"] -= 20
    h.scan(make_chain())
    txt = g.daily_summary()
    assert "1 signals" in txt and "win 100%" in txt

def _run(monkeypatch, h, tmp_path, hh, mm, runtime):
    at(monkeypatch, 2026, 12, 14, hh, mm)
    out = tmp_path / "gh_out"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    monkeypatch.setattr(g, "MAX_RUNTIME_MIN", runtime)
    monkeypatch.setattr(g, "build_universe", lambda: {"NIFTY": "k"})
    monkeypatch.setattr(g.time, "sleep", lambda s: None)
    h.rows = make_chain()
    g.run_session()
    return out.read_text() if out.exists() else ""

def test_shift_end_requests_handover_quietly(monkeypatch, h, tmp_path):
    out = _run(monkeypatch, h, tmp_path, 10, 0, runtime=0.0005)
    assert "continue=true" in out
    assert not any("stopped" in m.lower() or "summary" in m.lower() for m in h.msgs)

def test_session_end_sends_summary_and_stops_chain(monkeypatch, h, tmp_path):
    # the last shift is running when 15:15 passes: day summary, no next shift
    clock = iter([dt.datetime(2026, 12, 14, 15, 14, tzinfo=g.IST)] * 3)
    monkeypatch.setattr(g, "now_ist", lambda: next(clock, dt.datetime(2026, 12, 14, 15, 20, tzinfo=g.IST)))
    out = tmp_path / "gh_out"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    monkeypatch.setattr(g, "MAX_RUNTIME_MIN", 0)
    monkeypatch.setattr(g, "build_universe", lambda: {"NIFTY": "k"})
    monkeypatch.setattr(g.time, "sleep", lambda s: None)
    h.rows = make_chain()
    g.run_session()
    assert "continue=false" in out.read_text()
    assert any(m.startswith("Day summary") for m in h.msgs)

def test_start_after_session_end_is_silent(monkeypatch, h, tmp_path):
    out = _run(monkeypatch, h, tmp_path, 16, 6, runtime=0)      # GitHub's schedule arriving hours late
    assert "continue=false" in out and h.msgs == []

def test_first_shift_announces_start(monkeypatch, h, tmp_path):
    _run(monkeypatch, h, tmp_path, 10, 0, runtime=0.0005)
    assert h.msgs and h.msgs[0].startswith("Gap scanner started")
