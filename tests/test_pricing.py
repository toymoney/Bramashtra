import math
from gap_scanner import scanner as g

F, K, T, R = 24000.0, 24000.0, 7 / 365, 0.065

def test_put_call_parity():
    for K in (23800, 24000, 24200):
        c, p = g.black76(F, K, T, R, .15, "CE"), g.black76(F, K, T, R, .15, "PE")
        assert abs((c - p) - math.exp(-R * T) * (F - K)) < 1e-6

def test_iv_roundtrip():
    p = g.black76(F, 24100, T, R, .18, "CE")
    assert abs(g.iv76(p, F, 24100, T, R, "CE") - .18) < 1e-6
    pn = g.bachelier(F, 24100, T, R, 2800, "PE")
    assert abs(g.ivn(pn, F, 24100, T, R, "PE") - 2800) < 1e-3

def test_bachelier_close_to_black_near_atm():
    sn = g.ivn(g.black76(F, F, T, R, .14, "CE"), F, F, T, R, "CE")
    for K in (23900, 24000, 24100):
        b, n = g.black76(F, K, T, R, .14, "CE"), g.bachelier(F, K, T, R, sn, "CE")
        assert abs(n / b - 1) < 0.01

def test_greeks_signs():
    c, p = g.greeks(F, K, T, R, .15, "CE"), g.greeks(F, K, T, R, .15, "PE")
    assert 0 < c["delta"] < 1 and -1 < p["delta"] < 0
    assert c["theta"] < 0 and c["gamma"] > 0 and c["vega"] > 0

def test_iv_none_below_intrinsic():
    assert g.iv76(1.0, F, 23000, T, R, "CE") is None
