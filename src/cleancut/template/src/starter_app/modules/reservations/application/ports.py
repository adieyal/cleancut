from contextlib import AbstractContextManager
from typing import Protocol


class Stock(Protocol):
    def available(self) -> int: ...

    def save_available(self, units: int) -> None: ...


class UnitOfWork(Protocol):
    def atomic(self) -> AbstractContextManager[None]: ...
