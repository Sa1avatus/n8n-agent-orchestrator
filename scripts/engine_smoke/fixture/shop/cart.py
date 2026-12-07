from shop.prices import discounted, with_tax


def total(items: list[tuple[str, float, int]], discount_percent: float = 0) -> float:
    """items are (name, unit_price, quantity)."""
    subtotal = sum(price * qty for _, price, qty in items)
    return with_tax(discounted(subtotal, discount_percent))
