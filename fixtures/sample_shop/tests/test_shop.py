"""Existing suite: green, but misses the exact-1000 boundary (R1)."""
from shop import bulk_bonus, discount_amount, discount_eligible, loyalty_points, shipping_fee


def test_below_threshold_not_eligible():
    assert discount_eligible(999) is False


def test_above_threshold_eligible():
    assert discount_eligible(1001) is True


def test_discount_amount_above():
    assert discount_amount(2000) == 200.0


def test_discount_amount_below():
    assert discount_amount(500) == 0


def test_shipping_member_free():
    assert shipping_fee(100, True) == 0


def test_shipping_non_member_threshold():
    assert shipping_fee(600, False) == 0
    assert shipping_fee(100, False) == 49


def test_bulk_bonus():
    assert bulk_bonus(11) == 50
    assert bulk_bonus(5) == 0


def test_loyalty_points_normal():
    assert loyalty_points(1000) == 100
