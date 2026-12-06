from enum import StrEnum


class ReservationErrorCode(StrEnum):
    NOT_POSITIVE = "not_positive"
    NOT_ENOUGH_STOCK = "not_enough_stock"


class ReservationError(Exception):
    def __init__(self, code: ReservationErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code
