"""A tiny shopping cart. It has a bug on purpose, for the examples in the README."""


def total(prices, discount=0):
    """Add up the prices and take off a discount in percent."""
    return sum(prices) - discount


def cheapest(prices):
    """The lowest price, or None if the cart is empty."""
    return min(prices) if prices else None
