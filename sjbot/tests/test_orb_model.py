"""Checks for the option model and expiry calendar used by the ORB simulator."""

import math
from datetime import date

import pytest

from sjbot.strategies import orb_momentum as orb


def test_put_call_parity():
    S, K, T, sig, r = 1000.0, 995.0, 20 / 365, 0.25, 0.065
    c = orb.bs_price(S, K, T, sig, r, True)
    p = orb.bs_price(S, K, T, sig, r, False)
    assert c - p == pytest.approx(S - K * math.exp(-r * T), rel=1e-9)


def test_spot_for_price_inverts():
    S, K, T, sig, r = 1500.0, 1492.5, 15 / 365, 0.3, 0.065
    p0 = orb.bs_price(S, K, T, sig, r, True)
    s_stop = orb.spot_for_price(0.7 * p0, S, K, T, sig, r, True)
    assert s_stop < S
    assert orb.bs_price(s_stop, K, T, sig, r, True) == pytest.approx(0.7 * p0, rel=1e-6)
    s_up = orb.spot_for_price(0.7 * p0, S, K * 1.01, T, sig, r, False)
    assert s_up > S


def test_monthly_expiry_rules():
    assert orb.monthly_expiry(date(2024, 3, 4)) == date(2024, 3, 28)     # last Thursday
    assert orb.monthly_expiry(date(2024, 3, 25)) == date(2024, 4, 25)    # < 5 trading days -> roll
    assert orb.monthly_expiry(date(2025, 10, 6)) == date(2025, 10, 28)   # last Tuesday from Sep 2025


def test_costs_positive_and_stt_schedule():
    p = orb.Params()
    c_old = orb.order_costs(100_000, 100_000, 2, date(2023, 1, 2), p)
    c_new = orb.order_costs(100_000, 100_000, 2, date(2026, 6, 1), p)
    assert 0 < c_old < c_new
