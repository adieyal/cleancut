from ..domain import NotEnoughStock, NotPositive, remaining_after
from .dtos import Reservation
from .errors import ReservationError, ReservationErrorCode
from .ports import Stock, UnitOfWork


class ReserveStock:
    def __init__(self, *, stock: Stock, unit_of_work: UnitOfWork) -> None:
        self._stock = stock
        self._unit_of_work = unit_of_work

    def execute(self, *, units: int) -> Reservation:
        with self._unit_of_work.atomic():
            remaining = _remaining(self._stock.available(), units)
            self._stock.save_available(remaining)
        return Reservation(reserved=units, remaining=remaining)


def _remaining(available: int, units: int) -> int:
    try:
        return remaining_after(available, units)
    except NotPositive as exc:
        raise ReservationError(ReservationErrorCode.NOT_POSITIVE, str(exc)) from exc
    except NotEnoughStock as exc:
        raise ReservationError(ReservationErrorCode.NOT_ENOUGH_STOCK, str(exc)) from exc
