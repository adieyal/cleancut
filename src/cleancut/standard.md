# The standard

Every rule here is mandatory in an adopting package. `[CA0nn]` marks a rule that `cleancut check` enforces. `[review]` marks one that only a review can check, using the [audit checklist](https://github.com/adieyal/llm-skills/blob/main/skills/python-clean-architecture/references/audit-checklist.md). Passing the checker does not prove compliance, because it reads declarations, not behaviour.

## Where code goes

| The code answers | Place |
|---|---|
| What does this mean, what is legal, what must never happen? | A module's `domain` |
| Which steps run, in what order, through which ports? | A module's `application/use_cases` |
| What does the module need from outside? | A module's `application/ports.py` |
| How do callers ask for it? | A module's `facade.py`, exported by its `__init__.py` |
| How is state we own read and written? | `persistence/` |
| How do we talk to a system we don't own? | `integrations/` |
| How does the process run (clock, logging, task queue, storage mechanics)? | `platform/` |
| Which pure types do all layers share (ids, units)? | `shared/` |
| Which implementation backs which port? | `composition` (`injector` Modules) |
| How does a request, command or job arrive and get answered? | `delivery/` |

```text
src/<package>/
├── __init__.py, __main__.py   entry points: may import anything
├── modules/
│   ├── __init__.py            empty
│   └── <module>/
│       ├── __init__.py        the module's only public surface
│       ├── facade.py
│       ├── domain.py          or domain/ once it needs a second file
│       └── application/
│           ├── __init__.py    empty
│           ├── ports.py
│           ├── dtos.py
│           ├── errors.py
│           └── use_cases.py   or use_cases/ once it needs a second file
├── persistence/<technology>/<module>.py
├── integrations/<provider>/...
├── platform/...
├── shared/...
├── composition.py             or composition/<module>.py
└── delivery/{http,cli,jobs,rpc}/...
```

- Every file sits in one of these places, and every package directory has an `__init__.py`. A project with different top-level names maps them in its config instead of renaming. [CA001]
- A module root holds only `__init__.py`, `facade.py`, `domain.py` or `domain/`, and `application/`. Create a file when the first operation needs it, never as empty scaffolding. [CA002], [review]
- Inside `application/` a helper may sit in its own file (`application/mapping.py`). Name it after what it does; never `utils.py`, `helpers.py` or `common.py`. [review]

## Placement

- **A new business decision goes in a module.** A decision is any new reason to allow, reject, skip, select, transform or keep a write. One guard added to an existing method still counts. A change to how an existing rule behaves, such as a threshold or another field in the same calculation, stays with that rule's current owner. [review]
- **One owner per operation.** Before writing code, record each affected operation's caller, facade method, use case, domain decision, writer and transaction scope. Moving an operation moves its decision and its write together. [review]
- **Split modules by change, not size.** A module is one responsibility with its own vocabulary and invariants. Split when workflows, invariants and callers change independently. Never create a module that only wraps an adapter. [review]
- **Modules talk through roots.** A module's application layer may import another module's root and call its facade. Domain, facade and root never import another module. Nothing outside a module imports its submodules. [CA003], [CA004]
- **An operation that spans modules belongs to the module that owns its decision.** It calls the others through their facades. Composition never hosts it. [review]
- **Settle open outcomes first.** When a rule's result for some input is unspecified, ask before implementing it. Record a concrete input and expected result for each changed rule. [review]

## Inside a module

### `__init__.py`: the public surface

```python
"""Reservations. Import from here, never from a submodule."""

from .application.dtos import Reservation
from .application.errors import ReservationError, ReservationErrorCode
from .application.ports import Stock, UnitOfWork
from .facade import Reservations

__all__ = ["Reservation", "ReservationError", "ReservationErrorCode", "Reservations", "Stock", "UnitOfWork"]
```

- Only relative re-exports and an `__all__` that matches them exactly. No definitions, logic or star imports. [CA016]
- Exactly one facade. Never a use case or a function. [CA016]
- It exports exactly two surfaces and nothing else: [review]
  - **For callers:** the facade, every module type in a facade method's parameters and results (followed through DTO fields), and every error and error-code enum a facade method raises.
  - **For adapters:** every port, and every type in the ports' signatures.
- An exported class other than the facade, a Protocol, an Enum or an exception has no public methods, except properties. A domain entity that a port exchanges is the one exception; only adapters may call its methods. [CA017], [review]
- Every export has a consumer outside the module. [review]

### `facade.py`

```python
class Reservations:
    def __init__(self, *, stock: Stock, unit_of_work: UnitOfWork) -> None:
        self._reserve = ReserveStock(stock=stock, unit_of_work=unit_of_work)

    def reserve(self, *, units: int) -> Reservation:
        return self._reserve.execute(units=units)
```

- One public class. Its constructor takes the module's ports as keyword arguments and builds the use cases. [CA015]
- Each public method is one business operation that delegates to one use case. No `if`, `try`, `with`, `while`, `match` or conditional expressions. Move comprehension filters into a use case. The only loop allowed re-yields a use case's stream (`async for event in ...: yield event`). [CA015], [review]
- Signatures are fully typed. Methods return DTOs or primitives, never entities, ORM rows or transaction handles. [CA010], [review]
- It exposes no use case or port as a public attribute and constructs no adapter. [review]
- In a multi-tenant system, every method takes the scope (tenant, workspace or actor) and passes it to every port call. [review]

### `domain`

- Pure: the standard library minus I/O, the environment and randomness (`os`, `sys`, `pathlib`, `io`, `logging`, `asyncio`, `time`, `random`, `secrets`, `socket`, `subprocess`, `sqlite3`, ...), plus the project's `domain-allow` list. [CA005]
- Imports only its own module's domain and `shared`. [CA003]
- Time, ids and policy settings arrive as arguments. [CA018]
- Use the object that fits the contract: [review]

  | Object | Contract |
  |---|---|
  | Entity | Identity and lifecycle; its methods allow only legal transitions |
  | Value object | Frozen dataclass with value equality, validating itself |
  | Aggregate | A root that controls changes to its members |
  | Pure function | A calculation over supplied values |
  | Domain error | A broken business rule. It never leaves the module; the use case translates it |

- Enums for a closed vocabulary are `StrEnum`. Frozen containers don't freeze nested lists or dicts, so guard nested mutation where an invariant depends on it. [review]

### `application/ports.py`

```python
class Stock(Protocol):
    def available(self) -> int: ...
    def save_available(self, units: int) -> None: ...


class UnitOfWork(Protocol):
    def atomic(self) -> AbstractContextManager[None]: ...
```

- Every Protocol in the module lives here, and only Protocols, type aliases and imports live here. [CA007], [CA008]
- Signatures are fully typed: no `Any`, and no containers without element types (`dict[str, int]`, not `dict`). Use module types and primitives, never ORM rows, query sets, SDK objects, requests or DataFrames. [CA010], [review]
- A port describes a capability, not a decision. If a method name says `decide`, `choose`, `infer` or `recommend`, that decision belongs in the domain. [review]
- Transaction methods (`atomic`, `transaction`, `begin`, `commit`, `rollback`) belong only on a Protocol whose name ends in `UnitOfWork`. [CA009]
- A read that serves several records takes a sequence of ids and returns a mapping keyed by id, so a use case never calls a port once per item in a loop. [review]

### `application/dtos.py`

- Every class is a `@dataclass(frozen=True)` or an Enum. Fields are typed with primitives, `Decimal`, enums, other DTOs, or tuples and mappings of those. [CA011], [CA010]
- No behaviour beyond pure formatting. [review]

### `application/errors.py`

```python
class ReservationErrorCode(StrEnum):
    NOT_POSITIVE = "not_positive"
    NOT_ENOUGH_STOCK = "not_enough_stock"


class ReservationError(Exception):
    def __init__(self, code: ReservationErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code
```

- One base error per module. Every other error derives from it, and code enums sit beside it. [CA012]
- Delivery maps codes to HTTP statuses or exit codes. The application never knows them. [review]
- Expected failures that the caller handles as data are a result DTO, not an exception. [review]

### `application/use_cases`

```python
class ReserveStock:
    def __init__(self, *, stock: Stock, unit_of_work: UnitOfWork) -> None:
        self._stock = stock
        self._unit_of_work = unit_of_work

    def execute(self, *, units: int) -> Reservation:
        with self._unit_of_work.atomic():
            remaining = _remaining(self._stock.available(), units)
            self._stock.save_available(remaining)
        return Reservation(reserved=units, remaining=remaining)
```

- One class per business operation. Its only public method is `execute`, sync or async. Dependencies are keyword-only constructor arguments. [CA013]
- Private helpers (`_name`) may sit beside it, as methods or module functions. No public functions. [CA013]
- A public class with `execute` or `__call__` anywhere else in `application/` is a misplaced use case. [CA014]
- Imports: its own module's application and domain, other modules' roots, `shared`, the standard library without I/O (`asyncio` and `logging` are allowed), and the project's `application-allow` list. [CA003], [CA006]
- It loads through ports, asks the domain, writes through ports and returns a DTO. It translates domain errors with `raise ModuleError(...) from exc`. [review]
- **Transactions:** the use case chooses the scope through a `UnitOfWork` port, and the adapter carries it out. No external I/O (HTTP, mail, uploads) runs inside a transaction or while holding a lock. Effects that must follow a commit run after the unit of work exits. A single port operation that is atomic by itself needs no unit of work. [CA009], [review]

## Outside modules

### `persistence/` and `integrations/`

- They import module roots, `shared`, `platform` and their own package, never each other, delivery or composition. [CA003]
- An adapter implements one module's port. It maps rows and payloads to module types and translates storage and provider exceptions into the port's errors with `from exc`. Provider SDK types stay inside it. [review]
- Adapters decide nothing: no statuses, business timestamps, eligibility or retention. They take configuration (URLs, keys, limits, timeouts) as constructor arguments and never read the environment. [CA019], [review]
- Persistence reads no clock and makes no ids; the use case passes them in. [CA018]
- Every network call has a timeout. [CA022]
- Every query is scoped to the tenant or workspace when the system has one. [review]
- A lock is taken only inside the use case's unit of work. The unit-of-work adapter is the only code that opens transactions for the module. [review]

### `platform/` and `shared/`

- `platform` holds technical machinery with no business meaning (the real clock, logging setup, task registration, file storage). It imports only `platform` and `shared`. A module reaches it through a port. [CA003]
- `shared` holds pure types every layer may use. It follows the domain's purity rules and imports only `shared`. [CA003], [CA005]

### `composition`

```python
class ReservationsModule(Module):
    def __init__(self, *, available: int) -> None:
        self._available = available

    @singleton
    @provider
    def stock(self) -> Stock:
        return InMemoryStock(self._available)

    @singleton
    @provider
    def reservations(self, stock: Stock, unit_of_work: UnitOfWork) -> Reservations:
        return Reservations(stock=stock, unit_of_work=unit_of_work)


def container(*, available: int) -> Injector:
    return Injector([ReservationsModule(available=available)])
```

- Wiring uses [`injector`](https://pypi.org/project/injector/). Composition defines one `Module` per business module, whose `@provider` methods each build one thing from the things they name, with the provided type as the return annotation. Its only public function is `container()`, which returns the `Injector`. [CA023]
- Delivery and entry points get facades with `container(...).get(Facade)`. Nothing inside `modules/` imports `injector`. [CA003], [CA006]
- When a call needs values known only at run time (a workspace id, a callback), provide a factory port whose method takes them, rather than a loose function. [CA023], [review]
- It only constructs: it reads configuration, picks an adapter (by config or feature flag; an unknown identifier fails), and passes adapters to facades. `@singleton` only for objects safe to share across requests. [review]
- No loops, `try`, `with`, I/O or business branching. [CA021], [review]
- It may import every layer except delivery. [CA003]

### `delivery/`

- Parse input, get the facade from `container()`, call it, and map results and error codes to the response. Nothing else. [review]
- Imports: module roots, composition, platform, shared, delivery. Never persistence or integrations directly. [CA003], [CA004]
- Jobs and commands take serializable ids, carry the tenant or scope explicitly, and keep their retry and idempotency behaviour. [review]
- A command and an HTTP view that need the same logic call the same facade method. [review]

## Everywhere

- **Configuration** is read only in composition, delivery, platform and entry points. [CA019]
- **A broad `except`** (bare `except`, `Exception`, `BaseException`) in a module or composition must re-raise on every path. Catch the exception you expect. [CA020]
- **Suppress** a rule for one statement with `# arch: CA020 - why, and who finds out`. Put it inline or on its own line immediately above the statement. Each rule ID must exist and match a finding. Missing reasons and unused suppressions are findings. [CA000]
- **Tests** sit outside the package and may import anything. Domain tests use plain values, use-case tests use fake ports, and adapter tests use the real technology. Only a module's own tests import its internals. [review]

## What keeps simple things simple

These are allowed on purpose. Don't add ceremony that the rules don't ask for.

- A layer stays one file (`domain.py`, `use_cases.py`) until it needs a second.
- A module with one operation has one use case, a facade with one method, and no `dtos.py` or `errors.py` until it returns a structure or raises a rule.
- A use case may return a port's DTO unchanged, and a read-only use case may be a single line.
- Private helpers live next to their only caller.
- A pure third-party library a project relies on (`attrs`, `pydantic` for value validation) goes on the `domain-allow` or `application-allow` list once, recorded in the project's adoption ADR.
- Code that is not a long-running service, such as a one-off script, a migration, a notebook or a pure library with no I/O, sits outside the checked package.

## Rule index

| Id | Rule |
|---|---|
| CA000 | A suppression names an applicable rule and gives a reason |
| CA001 | Every file sits in a known place; every package has `__init__.py` |
| CA002 | A module root holds only `__init__.py`, `facade.py`, `domain`, `application` |
| CA003 | Imports follow the direction of layers and packages |
| CA004 | Outside a module, import only its root |
| CA005 | Domain and shared code are pure |
| CA006 | The application layer imports no I/O library |
| CA007 | Protocols live only in `application/ports.py` |
| CA008 | `ports.py` holds only Protocols, type aliases and imports |
| CA009 | Transaction methods live only on a `...UnitOfWork` port |
| CA010 | Port, DTO and facade signatures are fully and precisely typed |
| CA011 | DTOs are frozen dataclasses or Enums |
| CA012 | One base error per module |
| CA013 | A use case has one public method, `execute`, and keyword-only dependencies |
| CA014 | Workflow classes live in `use_cases` |
| CA015 | A facade is one class that only delegates |
| CA016 | The module root only re-exports, with one facade and a matching `__all__` |
| CA017 | Exported classes carry no behaviour |
| CA018 | Modules, shared code and persistence read no clock and make no ids |
| CA019 | Only composition, delivery, platform and entry points read configuration |
| CA020 | A broad `except` re-raises |
| CA021 | Composition only constructs |
| CA022 | Network calls have timeouts |
| CA023 | Composition is `injector` Modules with typed providers and one `container()` |
