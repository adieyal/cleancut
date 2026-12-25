import json
import shutil
import textwrap

import pytest

from cleancut import checker
from cleancut.cli import init, main

FACADE = "modules/reservations/facade.py"
CLOCK = "persistence/clock.py"


@pytest.fixture
def config(tmp_path):
    root = tmp_path / "service"
    init(root, "demo")
    return root / "pyproject.toml"


def write(config, relative, text):
    path = config.parent / "src/demo" / relative
    path.write_text(textwrap.dedent(text), encoding="utf-8")


def exclude(config, pattern):
    header = "[tool.clean-architecture]"
    config.write_text(config.read_text().replace(header, f'{header}\nexclude = ["{pattern}"]'))


def findings(config):
    return [(f.rule, f.line) for f in checker.check(checker.load_config(config))]


def test_empty_scope_fails(config, capsys):
    exclude(config, "*")
    assert checker.run(config) != 0
    assert "0 checked" in capsys.readouterr().err


def test_empty_package_fails(config, capsys):
    config.write_text('[tool.clean-architecture]\npackage = "empty"\n')
    (config.parent / "src/empty").mkdir()
    assert main(["check", "--config", str(config), "--json"]) != 0
    report = json.loads(capsys.readouterr().out)
    assert report["checked"] == report["excluded"] == 0


def test_missing_config_is_structured(tmp_path, capsys):
    assert main(["check", "--config", str(tmp_path / "missing"), "--json"]) == 2
    assert "missing" in json.loads(capsys.readouterr().out)["error"]


def test_inline_and_standalone_suppressions(config):
    write(config, CLOCK, """\
        from datetime import datetime
        first = datetime.now()  # arch: CA018 - legacy
        second = datetime.now()
        # arch: CA018 - third only
        third = datetime.now()
        fourth = datetime.now()
        text = "# arch: CA018 - no"
        fifth = datetime.now()
    """)
    assert findings(config) == [("CA018", 3), ("CA018", 6), ("CA018", 8)]


def test_unknown_and_stale_suppressions(config):
    write(config, CLOCK, "x = 1  # arch: CA999 - unknown\ny = 2  # arch: CA018 - stale\n")
    assert findings(config) == [("CA000", 1), ("CA000", 2)]


def test_scope_and_binding_counts(config, capsys):
    exclude(config, CLOCK)
    write(config, CLOCK, "invalid syntax!")
    write(config, "modules/reservations/domain.py",
          "from sqlite3 import Cursor, Connection  # arch: CA005 - legacy\n")
    args = ["check", "--config", str(config)]
    assert main(args + ["--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["config"] == str(config.resolve())
    assert report["package"] == "demo"
    assert report["checked"] == len(list((config.parent / "src/demo").rglob("*.py"))) - 1
    assert report["excluded"] == 1
    assert report["suppressions"] == 1 and report["suppressed_findings"] == 2
    assert report["findings"] == []
    assert main(args + ["--report"]) == 0
    assert "1 excluded" in capsys.readouterr().out


def test_actual_explain_command(config, capsys):
    write(config, CLOCK, "from datetime import datetime\nx = datetime.now()")
    assert checker.run(config) == 1
    err = capsys.readouterr().err
    assert "cleancut explain CA018" in err and "CA0nn" not in err
    assert "persistence" in err


@pytest.mark.parametrize("statement,rule", [
    ("from datetime import datetime as dt; dt.now()", "CA018"),
    ("import datetime as d; d.date.today()", "CA018"),
    ("import time as t; t.time_ns()", "CA018"),
    ("from time import time as seconds; seconds()", "CA018"),
    ("from uuid import uuid4 as make_id; make_id()", "CA018"),
    ("import os as system; system.environ['KEY']", "CA019"),
    ("from os import environ; environ['KEY']", "CA019"),
    ("from os import environ as env; env.get('KEY')", "CA019"),
    ("from os import getenv as read; read('KEY')", "CA019"),
])
def test_aliases(config, statement, rule):
    write(config, CLOCK, statement)
    assert findings(config) == [(rule, 1)]


def test_local_bindings_do_not_leak(config):
    write(config, CLOCK, """\
        from datetime import datetime as dt
        from os import environ as env
        def custom(dt, env):
            return dt.now(), env['X']
        def local():
            dt = service()
            return dt.now()
        def unrelated():
            from example import getenv
            return getenv('X')
        def real():
            return dt.now(), env['X']
        def isolated():
            import time as timer
            return timer.time()
        def other(timer):
            return timer.time()
        values = [env for env in records]
    """)
    assert sorted(findings(config)) == [("CA018", 12), ("CA018", 15), ("CA019", 12)]


def test_a_comprehension_in_a_class_does_not_see_the_class_names(config):
    write(config, CLOCK, """\
        import os
        class Settings:
            os = None
            read = [os.getenv(name) for name in names]
            own = [name for name in os.environ]
            later = [value for name in names for value in os.environ]
    """)
    assert findings(config) == [("CA019", 4), ("CA019", 6)]


@pytest.mark.parametrize("body,expected", [
    ("if debug: raise\npass", True),
    ("if debug: raise\nelse: return", True),
    ("def nested(): raise ValueError()", True),
    ("if debug: raise\nelse: raise ValueError()", False),
    ("if debug: log()\nraise", False),
    ("try: log()\nfinally: raise", False),
])
def test_broad_handler(config, body, expected):
    write(config, "modules/reservations/application/helpers.py",
          "def f():\n    try: work()\n    except Exception:\n" + textwrap.indent(body, "        "))
    assert findings(config) == ([("CA020", 3)] if expected else [])


def test_filtered_comprehension_only(config):
    write(config, FACADE, """\
        class Definitions:
            def computed_attributes(self) -> tuple[str, ...]:
                return tuple(field.name for field in self.fields() if field.computed)
            def declared_attributes(self) -> tuple[str, ...]:
                return tuple(field.name for field in self.fields())
            def compare(self) -> bool:
                return CompareStates().execute()
    """)
    assert findings(config) == [("CA015", 3)]


def test_advisory_compares_syntax_and_multiplicity(config, capsys):
    exclude(config, FACADE)
    original = ("class Mailbox:\n    def apply_label_change(self) -> None:\n"
                "        if archived: return\n        if offline: return\n")
    write(config, FACADE, original)
    base = shutil.copytree(config.parent, config.parent.parent / "base") / config.name
    args = ["check", "--config", str(config), "--baseline", str(base), "--json"]

    def compare():
        assert main(args) == 0
        report = json.loads(capsys.readouterr().out)
        assert report["findings"] == []
        return report["advisory"]

    write(config, FACADE, "\n" + original + "        if not changes: return\n")
    delta = compare()
    assert delta["existing"] == 2 and delta["removed"] == []
    assert [(f["rule"], f["line"], f["symbol"]) for f in delta["added"]] == [
        ("CA015", 6, "Mailbox.apply_label_change")]
    write(config, FACADE, original.replace("offline", "archived"))
    delta = compare()
    assert len(delta["added"]) == len(delta["removed"]) == delta["existing"] == 1
    write(config, FACADE, "\n" + original)
    assert compare()["added"] == []


def test_same_line_suppression_only_covers_last_statement(config):
    write(config, CLOCK, "from time import time\na = time(); b = time()  # arch: CA018 - second read\n")
    assert findings(config) == [("CA018", 2)]


def test_multiline_suppression_and_handler_header(config):
    write(config, CLOCK, """\
        from datetime import datetime
        value = (
            datetime.now()
        )  # arch: CA018 - legacy
        next_value = datetime.now()
    """)
    write(config, "modules/reservations/application/helpers.py",
          "try: work()\nexcept Exception: pass  # arch: CA020 - optional callback\n")
    assert findings(config) == [("CA018", 5)]


def test_constant_true_guard_cannot_fall_through(config):
    write(config, "modules/reservations/application/helpers.py",
          "try: work()\nexcept Exception:\n    if True: raise\n")
    assert findings(config) == []


def test_exception_binding_shadows_import(config):
    write(config, CLOCK, """\
        from os import environ as env
        try: work()
        except ValueError as env:
            print(env)
    """)
    assert findings(config) == []


def test_new_exclusion_distinguishes_existing_debt(config, capsys):
    write(config, CLOCK, "from time import time\na = time()\n")
    base = shutil.copytree(config.parent, config.parent.parent / "base") / config.name
    exclude(config, CLOCK)
    args = ["check", "--config", str(config), "--baseline", str(base), "--json"]
    assert main(args) == 0
    delta = json.loads(capsys.readouterr().out)["advisory"]
    assert delta["newly_excluded"] == [CLOCK]
    assert delta["existing"] == 1 and delta["added"] == []
    write(config, "persistence/other.py", "from os import getenv\nvalue = getenv('KEY')\n")
    assert main(args) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["findings"][0]["explain"] == "cleancut explain CA019"
    assert report["advisory"]["added"] == []


def test_advisory_tracks_moves_between_methods(config, capsys):
    exclude(config, FACADE)
    body = "class Mailbox:\n    def read(self) -> None:\n        if archived: return\n"
    write(config, FACADE, body)
    base = shutil.copytree(config.parent, config.parent.parent / "base") / config.name
    write(config, FACADE, body.replace("read", "write"))
    assert main(["check", "--config", str(config), "--baseline", str(base), "--json"]) == 0
    delta = json.loads(capsys.readouterr().out)["advisory"]
    assert delta["added"][0]["symbol"] == "Mailbox.write"
    assert delta["removed"][0]["symbol"] == "Mailbox.read"
