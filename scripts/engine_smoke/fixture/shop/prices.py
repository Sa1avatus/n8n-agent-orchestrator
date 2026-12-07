TAX_RATE = 0.2
MAX_DISCOUNT = 0.5


def with_tax(amount: float) -> float:
    return round(amount * (1 + TAX_RATE), 2)


def discounted(amount: float, percent: float) -> float:
    percent = min(percent, MAX_DISCOUNT)
    return round(amount * (1 - percent / 100), 2)
