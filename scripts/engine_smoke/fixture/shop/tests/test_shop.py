from shop.cart import total
from shop.prices import discounted, with_tax
from shop.report import tax_line


def test_with_tax():
    assert with_tax(100) == 120.0


def test_discount_percent():
    assert discounted(200, 10) == 180.0


def test_discount_is_capped_at_fifty_percent():
    assert discounted(200, 80) == 100.0


def test_total():
    assert total([("pen", 2.0, 5), ("book", 10.0, 1)], 10) == 21.6


def test_tax_line():
    assert tax_line(50) == "tax 20%: 10.0"
