from shop.prices import TAX_RATE


def tax_line(subtotal: float) -> str:
    return f"tax {int(TAX_RATE * 100)}%: {round(subtotal * TAX_RATE, 2)}"
