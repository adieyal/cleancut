"""Reservation rules: how much a request may take from stock."""


class NotPositive(Exception):
    """The request asks for no units, or fewer than none."""


class NotEnoughStock(Exception):
    """The request asks for more units than are available."""


def remaining_after(available: int, requested: int) -> int:
    if requested <= 0:
        raise NotPositive("Request at least one unit")
    if requested > available:
        raise NotEnoughStock(f"Only {available} units are available")
    return available - requested
