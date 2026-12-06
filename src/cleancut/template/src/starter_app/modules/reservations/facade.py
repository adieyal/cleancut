from .application.dtos import Reservation
from .application.ports import Stock, UnitOfWork
from .application.use_cases import ReserveStock


class Reservations:
    def __init__(self, *, stock: Stock, unit_of_work: UnitOfWork) -> None:
        self._reserve = ReserveStock(stock=stock, unit_of_work=unit_of_work)

    def reserve(self, *, units: int) -> Reservation:
        return self._reserve.execute(units=units)
