"""The checker accepts the starter, and each rule rejects a real violation."""

import pytest

from cleancut import checker
from cleancut.cli import init

MODULE = "modules/reservations"

# rule id -> files to change. A value starting with "+" is appended; otherwise it replaces the file.
VIOLATIONS = {
    "CA000": {f"{MODULE}/domain.py": "+\nX = 1  # arch: ignore this\n"},
    "CA001": {"helpers.py": "VALUE = 1\n"},
    "CA002": {f"{MODULE}/utils.py": "VALUE = 1\n"},
    "CA003": {f"{MODULE}/domain.py": "+\nfrom .application.dtos import Reservation\n"},
    "CA004": {"delivery/cli.py": "+\nfrom demo.modules.reservations.facade import Reservations\n"},
    "CA005": {f"{MODULE}/domain.py": "+\nimport logging\n"},
    "CA006": {f"{MODULE}/application/use_cases.py": "+\nimport httpx\n"},
    "CA007": {f"{MODULE}/application/dtos.py": "+\nfrom typing import Protocol\n\n"
              "class Clock(Protocol):\n    def now(self) -> int: ...\n"},
    "CA008": {f"{MODULE}/application/ports.py": "+\nclass Order:\n    pass\n"},
    "CA009": {f"{MODULE}/application/ports.py": "+\nclass Ledger(Protocol):\n"
              "    def commit(self) -> None: ...\n"},
    "CA010": {f"{MODULE}/application/ports.py": "+\nclass Lookup(Protocol):\n"
              "    def find(self, key: str) -> dict: ...\n"},
    "CA011": {f"{MODULE}/application/dtos.py": "+\nclass Draft:\n    units: int\n"},
    "CA012": {f"{MODULE}/application/errors.py": "+\nclass OtherError(Exception):\n    pass\n"},
    "CA013": {f"{MODULE}/application/use_cases.py": "+\nclass CancelStock:\n"
              "    def execute(self) -> None: ...\n\n    def undo(self) -> None: ...\n"},
    "CA014": {f"{MODULE}/application/helpers.py": "class Cancel:\n    def execute(self) -> None: ...\n"},
    "CA015": {f"{MODULE}/facade.py": "+\n    def reserve_some(self, *, units: int) -> Reservation:\n"
              "        if units > 10:\n            units = 10\n"
              "        return self._reserve.execute(units=units)\n"},
    "CA016": {f"{MODULE}/__init__.py": "+\nfrom .application.use_cases import ReserveStock\n"},
    "CA017": {f"{MODULE}/__init__.py": "+\nfrom .application.dtos import Basket\n",
              f"{MODULE}/application/dtos.py": "+\n@dataclass(frozen=True)\nclass Basket:\n"
              "    units: int\n\n    def add(self, units: int) -> None: ...\n"},
    "CA018": {f"{MODULE}/application/use_cases.py": "+\nfrom datetime import datetime\n\n"
              "def _stamp() -> datetime:\n    return datetime.now()\n"},
    "CA019": {"persistence/stock.py": "+\nimport os\nPATH = os.environ['STOCK_PATH']\n"},
    "CA020": {f"{MODULE}/application/use_cases.py": "+\ndef _safe() -> None:\n    try:\n"
              "        pass\n    except Exception:\n        pass\n"},
    "CA021": {"composition.py": "+\nfor _ in range(3):\n    pass\n"},
    "CA022": {"persistence/stock.py": "+\nimport requests\n\ndef _fetch() -> None:\n"
              "    requests.get('https://example.com')\n"},
    "CA023": {"composition.py": "+\ndef create_reservations() -> Reservations:\n"
              "    return container(available=1).get(Reservations)\n"},
}


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "demo-project"
    init(root, "demo")
    return root


def run(project, changes, capsys):
    for relative, text in changes.items():
        target = project / "src" / "demo" / relative
        if text.startswith("+"):
            target.write_text(target.read_text(encoding="utf-8") + text[1:], encoding="utf-8")
        else:
            target.write_text(text, encoding="utf-8")
    code = checker.run(project / "pyproject.toml")
    return code, capsys.readouterr().err


def test_accepts_the_starter(project, capsys):
    code, err = run(project, {}, capsys)
    assert code == 0, err


def test_every_rule_in_the_index_has_a_violation():
    from cleancut.rules import standard

    indexed = {line.split("|")[1].strip() for line in standard().splitlines() if line.startswith("| CA")}
    assert indexed == set(VIOLATIONS)


@pytest.mark.parametrize("rule", sorted(VIOLATIONS))
def test_each_rule_rejects_a_violation(project, capsys, rule):
    code, err = run(project, VIOLATIONS[rule], capsys)
    assert code == 1, err
    assert f": {rule} " in err


def test_a_reasoned_suppression_silences_one_rule(project, capsys):
    code, err = run(project, {f"{MODULE}/domain.py": "+\nimport logging  # arch: CA005 - demo\n"}, capsys)
    assert code == 0, err


def test_a_dotted_mapping_overrides_its_parent(project, capsys):
    pyproject = project / "pyproject.toml"
    pyproject.write_text(pyproject.read_text() + '\n[tool.clean-architecture.packages]\n'
                         'platform = ["persistence.clock"]\n', encoding="utf-8")
    code, err = run(project, {"persistence/clock.py": "from datetime import datetime\n\n"
                              "def now() -> datetime:\n    return datetime.now()\n"}, capsys)
    assert code == 0, err


def exclude(project, *patterns):
    pyproject = project / "pyproject.toml"
    text = pyproject.read_text(encoding="utf-8")
    listed = ", ".join(f'"{pattern}"' for pattern in patterns)
    pyproject.write_text(text.replace("[tool.clean-architecture]\n",
                                      f"[tool.clean-architecture]\nexclude = [{listed}]\n", 1),
                         encoding="utf-8")


def test_an_excluded_file_in_a_module_root_is_not_a_layout_finding(project, capsys):
    exclude(project, f"{MODULE}/utils.py")
    code, err = run(project, VIOLATIONS["CA002"], capsys)
    assert code == 0, err


def test_an_excluded_folder_in_a_module_root_is_not_a_layout_finding(project, capsys):
    exclude(project, f"{MODULE}/legacy/*")
    (project / "src" / "demo" / MODULE / "legacy").mkdir()
    code, err = run(project, {f"{MODULE}/legacy/__init__.py": "", f"{MODULE}/legacy/old.py": "VALUE = 1\n"},
                    capsys)
    assert code == 0, err


def test_a_folder_only_partly_excluded_is_still_a_layout_finding(project, capsys):
    exclude(project, f"{MODULE}/legacy/old.py")
    (project / "src" / "demo" / MODULE / "legacy").mkdir()
    code, err = run(project, {f"{MODULE}/legacy/__init__.py": "", f"{MODULE}/legacy/old.py": "VALUE = 1\n"},
                    capsys)
    assert code == 1, err
    assert f"{MODULE}/legacy:1: CA002 " in err


def test_excluding_one_file_still_reports_the_others(project, capsys):
    exclude(project, f"{MODULE}/old.py")
    code, err = run(project, VIOLATIONS["CA002"], capsys)
    assert code == 1, err
    assert f"{MODULE}/utils.py:1: CA002 " in err
