import subprocess
import sys

from cleancut import __version__
from cleancut.cli import main


def test_explain_prints_the_rule_and_where_it_applies(capsys):
    assert main(["explain", "ca013"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("CA013: A use case has one public method")
    assert "keyword-only constructor arguments" in out


def test_explain_rejects_an_unknown_rule(capsys):
    assert main(["explain", "CA999"]) == 2


def test_init_creates_a_project_whose_own_tests_pass(tmp_path):
    root = tmp_path / "shop"
    assert main(["init", str(root), "--package", "shop"]) == 0
    assert (root / ".pre-commit-config.yaml").read_text().count(f"rev: v{__version__}") == 1
    assert (root / "src/shop/modules/reservations/facade.py").is_file()
    tests = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests"], cwd=root,
                           env={"PYTHONPATH": str(root / "src")}, capture_output=True, text=True, check=False)
    assert tests.returncode == 0, tests.stderr
    cli = subprocess.run([sys.executable, "-m", "shop.delivery.cli", "5", "6"], cwd=root,
                         env={"PYTHONPATH": str(root / "src")}, capture_output=True, text=True, check=False)
    assert cli.returncode == 1 and "not_enough_stock" in cli.stderr
