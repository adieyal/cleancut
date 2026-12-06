import argparse

from starter_app.composition import container
from starter_app.modules.reservations import ReservationError, Reservations


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("available", type=int)
    parser.add_argument("requested", type=int)
    args = parser.parse_args()
    reservations = container(available=args.available).get(Reservations)
    try:
        result = reservations.reserve(units=args.requested)
    except ReservationError as exc:
        parser.exit(1, f"{exc} ({exc.code})\n")
    print(f"Remaining units: {result.remaining}")


if __name__ == "__main__":
    main()
