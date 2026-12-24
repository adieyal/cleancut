import subprocess
from pathlib import Path

import pytest

from cleancut.cli import main
from cleancut.repository import git_environment

ADR = "---\nstatus: proposed\n---\n\n# Decision\n"


class Checkout:
    """A repository with a `main` branch, on a topic branch that the checks compare with `main`."""

    def __init__(self, root: Path, capsys) -> None:
        self.root, self._capsys = root, capsys
        root.mkdir()
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", "t@example.com")
        self.git("config", "user.name", "Tester")

    def git(self, *args: str) -> None:
        subprocess.run(["git", *args], cwd=self.root, check=True, capture_output=True, env=git_environment())

    def write(self, path: str, text: str = ADR) -> None:
        (self.root / path).parent.mkdir(parents=True, exist_ok=True)
        (self.root / path).write_text(text, encoding="utf-8")

    def remove(self, path: str) -> None:
        (self.root / path).unlink()

    def commit(self, message: str = "change") -> None:
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", message)

    def branch(self) -> None:
        """Commit what is there to main, and go on in a topic branch."""
        self.commit("base")
        self.git("switch", "-qc", "topic")

    def run(self, *args: str) -> tuple[int, str, str]:
        """Exit status, stdout and stderr of `cleancut ...`."""
        self._capsys.readouterr()
        status = main(list(args))
        return (status, *self._capsys.readouterr())


@pytest.fixture
def checkout(tmp_path, monkeypatch, capsys) -> Checkout:
    made = Checkout(tmp_path / "repo", capsys)
    monkeypatch.chdir(made.root)
    monkeypatch.setenv("CLEANCUT_BASE", "main")
    return made
