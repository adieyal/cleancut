"""adr-check and adr-required, run on real repositories."""

import pytest

CONTRACTS = """
[[adr.contracts]]
label = "dependencies"
paths = ["pyproject.toml", "*/pyproject.toml"]

[[adr.contracts]]
label = "wire format"
paths = "clients/*"
adr = "docs/adr"
"""


def with_front_matter(lines: str) -> str:
    return f"---\n{lines}\n---\n\n# Title\n"


# --- adr-check --------------------------------------------------------------------------------

def test_unique_numbers_with_gaps_in_several_directories_pass(checkout):
    for path in ("docs/adr/0001-first.md", "docs/adr/0004-gap.md", "shop/docs/adr/0001-refunds.md"):
        checkout.write(path)
    checkout.write(".gitignore", "vendor/\n")
    checkout.write("vendor/docs/adr/bad.md", "ignored by git")
    checkout.branch()
    assert checkout.run("adr-check") == (0, "", "")


def test_a_duplicate_number_fails_and_names_the_next_free_one(checkout):
    checkout.branch()
    for name in ("0012-a.md", "0013-b.md", "0013-c.md", "0032-d.md"):
        checkout.write(f"shop/docs/adr/{name}")
    status, _, found = checkout.run("adr-check")
    assert status == 1 and found.count("\n") == 1
    assert "number 0013 is used twice: 0013-b.md, 0013-c.md" in found and "is 0033" in found


@pytest.mark.parametrize("name", ["unnumbered.md", "0000-zero.md", "12-short.md"])
def test_a_name_without_a_number_fails(checkout, name):
    checkout.branch()
    checkout.write("docs/adr/0005-valid.md")
    checkout.write(f"docs/adr/{name}")
    status, _, found = checkout.run("adr-check")
    assert status == 1 and f"{name}: the name must be" in found and "is 0006" in found


def test_a_number_that_main_took_meanwhile_fails(checkout):
    checkout.write("docs/adr/0016-shared.md")
    checkout.branch()
    checkout.write("docs/adr/0017-mine.md")
    checkout.commit()
    checkout.git("switch", "-q", "main")
    checkout.write("docs/adr/0017-theirs.md")
    checkout.write("docs/adr/0018-latest.md")
    checkout.commit()
    checkout.git("switch", "-q", "topic")
    status, _, found = checkout.run("adr-check")
    assert status == 1 and "is 0019" in found
    assert "0017-mine.md: main already has 0017 (0017-theirs.md)" in found


def test_known_duplicates_are_allowed_exactly_and_only_while_they_exist(checkout):
    checkout.write("cleancut.toml", '[adr.duplicates]\n"docs/adr/0013" = ["0013-a.md", "0013-b.md"]\n')
    checkout.write("docs/adr/0013-a.md")
    checkout.write("docs/adr/0013-b.md")
    checkout.branch()
    assert checkout.run("adr-check")[0] == 0
    checkout.write("docs/adr/0013-c.md")
    assert "0013-c.md" in checkout.run("adr-check")[2]
    checkout.remove("docs/adr/0013-b.md")
    checkout.remove("docs/adr/0013-c.md")
    assert "'docs/adr/0013' is no longer a duplicate" in checkout.run("adr-check")[2]


@pytest.mark.parametrize("lines", [
    "status: proposed", "status: accepted", "status: rejected", "status: superseded by 0019",
    "status: 'accepted'", "status: proposed # until the review", "# a note\nstatus: proposed", "tags:\n- a\n- b\nstatus: proposed",
    "meta:\n  status: draft\nstatus: proposed", "link: https://example.com/a:b\nstatus: proposed",
])
def test_known_statuses_pass(checkout, lines):
    checkout.write("docs/adr/0001-a.md", with_front_matter(lines))
    checkout.branch()
    assert checkout.run("adr-check") == (0, "", "")


@pytest.mark.parametrize("text, problem", [
    ("# No front matter\n", "it needs front matter"),
    ("", "it needs front matter"),
    ("---\nstatus: proposed\n# Unclosed\n", "no closing `---`"),
    ("---\n---\n", "it has no status"),
    (with_front_matter("status:"), "it has no status"),
    (with_front_matter("meta:\n  status: proposed"), "it has no status"),
    (with_front_matter("status: draft"), "its status is 'draft'"),
    (with_front_matter("status: superseded by 19"), "its status is"),
    (with_front_matter("status: superseded by 0000"), "its status is"),
    (with_front_matter("status:proposed"), "is not `key: value`"),
    (with_front_matter("- status: proposed"), "is not `key: value`"),
    (with_front_matter("status: proposed\nstatus: accepted"), "has 'status' twice"),
])
def test_bad_front_matter_fails(checkout, text, problem):
    checkout.write("docs/adr/0001-a.md", text)
    checkout.branch()
    status, _, found = checkout.run("adr-check")
    assert status == 1 and problem in found


def test_a_missing_base_stops_the_check_only_when_someone_named_it(checkout, monkeypatch):
    checkout.write("docs/adr/0001-a.md")
    checkout.branch()
    assert checkout.run("adr-check", "--base", "nowhere")[0] == 2
    monkeypatch.delenv("CLEANCUT_BASE")
    assert checkout.run("adr-check")[0] == 0  # there is no origin/main yet, as in a new project


# --- adr-required -----------------------------------------------------------------------------

@pytest.fixture
def contracts(checkout):
    checkout.write("cleancut.toml", CONTRACTS)
    checkout.write("docs/adr/0001-first.md")
    checkout.write("app.py", "a = 1\n")
    checkout.branch()
    return checkout


def test_ordinary_changes_need_no_adr(contracts):
    contracts.write("app.py", "a = 2\n")
    contracts.write("new.py", "b = 1\n")
    assert contracts.run("adr-required") == (0, "", "")


@pytest.mark.parametrize("commit", [True, False])
def test_a_contract_change_without_an_adr_fails_committed_or_not(contracts, commit):
    contracts.write("shop/api/pyproject.toml", "")
    if commit:
        contracts.commit()
    status, _, found = contracts.run("adr-required")
    assert status == 1
    assert "dependencies (shop/api/pyproject.toml) changed without an ADR" in found
    assert "`ADR: <path or reason>`" in found


def test_an_adr_in_the_branch_passes_and_is_shown(contracts):
    contracts.write("pyproject.toml", "")
    contracts.write("shop/docs/adr/0001-new.md")
    status, shown, _ = contracts.run("adr-required")
    assert status == 0 and "dependencies (pyproject.toml): shop/docs/adr/0001-new.md" in shown


def test_a_contract_can_name_the_directory_its_adr_belongs_in(contracts):
    contracts.write("clients/a.py", "")
    contracts.write("shop/docs/adr/0001-new.md")
    status, _, found = contracts.run("adr-required")
    assert status == 1 and "wire format (clients/a.py)" in found and "one in docs/adr," in found
    contracts.write("docs/adr/0002-new.md")
    assert contracts.run("adr-required")[0] == 0


def test_deleting_an_adr_records_nothing(contracts):
    contracts.write("pyproject.toml", "")
    contracts.remove("docs/adr/0001-first.md")
    assert contracts.run("adr-required")[0] == 1


def test_a_trailer_with_a_reason_passes_and_is_shown(contracts):
    contracts.write("pyproject.toml", "")
    contracts.commit("Update a package\n\nadr:  ")
    assert contracts.run("adr-required")[0] == 1
    contracts.commit("Say why\n\nadr: none, patch update")
    status, shown, _ = contracts.run("adr-required")
    assert status == 0 and "ADR trailer: none, patch update" in shown


def test_changing_the_checks_own_settings_needs_an_adr(contracts):
    contracts.write("cleancut.toml", CONTRACTS.replace("clients/*", "nothing/*"))
    status, _, found = contracts.run("adr-required")
    assert status == 1 and "guardrails (cleancut.toml)" in found


@pytest.mark.parametrize("config, problem", [
    ("", "needs at least one [[adr.contracts]]"),
    ("[adr]\ncontract = []\n", "unknown settings: contract"),
    ('[[adr.contracts]]\nlabel = "x"\n', "needs a `label` and `paths`"),
    ('[[adr.contracts]]\nlabel = "x"\npaths = "a"\nadr = "docs"\n', "docs is not a docs/adr directory"),
    ("[adrs]\n", "unknown settings: adrs"),
    ("[adr\n", "cleancut.toml:"),
])
def test_settings_that_would_check_nothing_are_refused(checkout, config, problem):
    checkout.write("cleancut.toml", config)
    checkout.branch()
    status, _, found = checkout.run("adr-required")
    assert status == 2 and problem in found


def test_a_missing_base_stops_adr_required(contracts):
    status, _, found = contracts.run("adr-required", "--base", "nowhere")
    assert status == 2 and "no commit 'nowhere'" in found


def test_git_hook_variables_do_not_redirect_the_checks(contracts, tmp_path, monkeypatch):
    contracts.write("pyproject.toml", "")
    monkeypatch.setenv("GIT_DIR", str(tmp_path / "other" / ".git"))
    monkeypatch.setenv("GIT_INDEX_FILE", str(tmp_path / "other" / ".git" / "index"))
    assert contracts.run("adr-required")[0] == 1
