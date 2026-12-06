import threading
import unittest
from contextlib import contextmanager

from starter_app.composition import container
from starter_app.modules.reservations import ReservationError, ReservationErrorCode, Reservations
from starter_app.modules.reservations.domain import NotEnoughStock, NotPositive, remaining_after
from starter_app.persistence.stock import InMemoryStock, LockingUnitOfWork


class FakeStock:
    def __init__(self, units, log):
        self.units = units
        self.log = log

    def available(self):
        self.log.append("read")
        return self.units

    def save_available(self, units):
        self.log.append(f"save {units}")
        self.units = units


class FakeUnitOfWork:
    def __init__(self, log):
        self.log = log

    @contextmanager
    def atomic(self):
        self.log.append("begin")
        yield
        self.log.append("commit")


def reservations(units=5):
    log = []
    stock = FakeStock(units, log)
    return Reservations(stock=stock, unit_of_work=FakeUnitOfWork(log)), stock, log


class DomainTests(unittest.TestCase):
    def test_takes_available_units(self):
        self.assertEqual(remaining_after(5, 2), 3)
        self.assertEqual(remaining_after(5, 5), 0)

    def test_refuses_nothing_and_too_much(self):
        for requested, refusal in ((0, NotPositive), (-1, NotPositive), (6, NotEnoughStock)):
            with self.subTest(requested=requested), self.assertRaises(refusal):
                remaining_after(5, requested)


class ReserveTests(unittest.TestCase):
    def test_reads_and_saves_inside_one_unit_of_work(self):
        facade, stock, log = reservations()
        result = facade.reserve(units=2)
        self.assertEqual((result.reserved, result.remaining), (2, 3))
        self.assertEqual(log, ["begin", "read", "save 3", "commit"])

    def test_refusal_writes_nothing_and_carries_its_code(self):
        facade, stock, log = reservations()
        with self.assertRaises(ReservationError) as caught:
            facade.reserve(units=6)
        self.assertEqual(caught.exception.code, ReservationErrorCode.NOT_ENOUGH_STOCK)
        self.assertEqual(stock.units, 5)
        self.assertNotIn("commit", log)


class AdapterTests(unittest.TestCase):
    def test_in_memory_stock_round_trips(self):
        stock = InMemoryStock(5)
        stock.save_available(3)
        self.assertEqual(stock.available(), 3)

    def test_competing_reservations_never_oversell(self):
        facade = container(available=50).get(Reservations)
        sold, errors = [], []

        def buy():
            try:
                sold.append(facade.reserve(units=1))
            except ReservationError as exc:
                errors.append(exc)

        threads = [threading.Thread(target=buy) for _ in range(80)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual((len(sold), len(errors)), (50, 30))

    def test_unit_of_work_releases_on_error(self):
        unit_of_work = LockingUnitOfWork()
        with self.assertRaises(RuntimeError), unit_of_work.atomic():
            raise RuntimeError
        with unit_of_work.atomic():
            pass
