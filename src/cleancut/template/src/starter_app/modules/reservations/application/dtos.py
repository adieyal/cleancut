from dataclasses import dataclass


@dataclass(frozen=True)
class Reservation:
    reserved: int
    remaining: int
