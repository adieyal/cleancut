import threading
from collections.abc import Iterator
from contextlib import contextmanager

from starter_app.modules.reservations import Stock, UnitOfWork


class InMemoryStock(Stock):
    def __init__(self, available: int) -> None:
        self._available = available

    def available(self) -> int:
        return self._available

    def save_available(self, units: int) -> None:
        self._available = units


class LockingUnitOfWork(UnitOfWork):
    """One reservation at a time. A database adapter would open a transaction here."""

    def __init__(self) -> None:
        self._lock = threading.Lock()

    @contextmanager
    def atomic(self) -> Iterator[None]:
        with self._lock:
            yield
