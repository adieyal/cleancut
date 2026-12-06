from injector import Injector, Module, provider, singleton

from .modules.reservations import Reservations, Stock, UnitOfWork
from .persistence.stock import InMemoryStock, LockingUnitOfWork


class ReservationsModule(Module):
    def __init__(self, *, available: int) -> None:
        self._available = available

    @singleton
    @provider
    def stock(self) -> Stock:
        return InMemoryStock(self._available)

    @singleton
    @provider
    def unit_of_work(self) -> UnitOfWork:
        return LockingUnitOfWork()

    @singleton
    @provider
    def reservations(self, stock: Stock, unit_of_work: UnitOfWork) -> Reservations:
        return Reservations(stock=stock, unit_of_work=unit_of_work)


def container(*, available: int) -> Injector:
    return Injector([ReservationsModule(available=available)])
