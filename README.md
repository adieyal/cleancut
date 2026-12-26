# cleancut

A prescriptive clean-architecture standard for Python services, and a checker that enforces it.

The standard places every file: business modules with one public surface, a facade that only delegates, ports, use cases and a pure domain. Outside the modules sit persistence, integrations, platform, shared types, `injector` composition and delivery. Read it with `cleancut standard`, or one rule at a time with `cleancut explain CA013`. The source is [`src/cleancut/standard.md`](src/cleancut/standard.md).

The checker uses only the standard library and finds modules on its own. It needs Python 3.11 or later.

cleancut also ships five [repository checks](#repository-checks) that work in a project of any language or layout. You can use any of them without adopting the standard.

## New project

```sh
uv tool install git+https://github.com/adieyal/cleancut@v0.3.0
cleancut init my-service --package my_service
```

The starter is a small working service, with tests for each layer and a pre-commit hook already configured. Replace its reservations module with your first real one.

## Existing project

1. **Configure** in `pyproject.toml`:

   ```toml
   [tool.clean-architecture]
   package = "my_service"
   source = "src"                       # the folder holding the package
   modules = "modules"                  # the folder holding the business modules
   domain-allow = []                    # pure third-party libraries the domain may import
   application-allow = []               # extra libraries the application layer may import
   exclude = []                         # globs relative to the package, for code not yet migrated

   [tool.clean-architecture.packages]   # only where your names differ from the defaults
   delivery = ["cli", "service", "rpc"]
   persistence = ["infrastructure"]
   platform = ["infrastructure.clock"]  # a dotted prefix overrides its parent
   shared = ["shared", "records"]
   ```

   Map existing package names instead of renaming them; the longest matching prefix wins.

2. **Add the hook.** Pin a release:

   ```yaml
   repos:
     - repo: https://github.com/adieyal/cleancut
       rev: v0.3.0
       hooks:
         - id: cleancut
   ```

   Run `pre-commit run cleancut --all-files` in CI as well. Prove the hook fails on one deliberate violation before you rely on it.

3. **Record the adoption in an ADR.** List the pinned version, the package mapping, every allow-list entry with its reason, and every excluded path with its owner and removal condition.

4. **Roll out a module at a time.** Exclude what hasn't been migrated, and delete each exclusion once that module passes. Never exclude new code. Move a module in behaviour-preserving steps:
   1. Move the files into the layout and export the facade and its types from the root.
   2. Point every caller at the root.
   3. Fix the remaining findings one rule at a time.

   A change in behaviour goes in its own pull request.

## Repository checks

| Check | Fails when |
| --- | --- |
| `adr-check` | An ADR has no number, shares one with another ADR here or on the base branch, or has no known `status`. |
| `adr-required` | A branch changes a contract, such as permissions or dependencies, without an ADR. |
| `ratchet` | A number you want to bring down has risen, such as lint suppressions or type errors. |
| `coverage` | Tests don't run enough of the changed lines, or of a directory. It reads test reports, so it is a command and not a hook. |
| `red-first` | A commit says it is a fix, and no test that came with it fails without the fix. |

An ADR is a file named `NNNN-short-title.md` directly in any `docs/adr/` folder. It starts with front matter that has a `status`: `proposed`, `accepted`, `rejected` or `superseded by NNNN`.

```yaml
default_install_hook_types: [pre-commit, pre-push]   # adr-required and red-first run before a push
repos:
  - repo: https://github.com/adieyal/cleancut
    rev: v0.3.0
    hooks:
      - id: adr-check
      - id: adr-required
      - id: ratchet
      - id: red-first
```

Run them in CI too, because a clone without the hooks checks nothing: `pre-commit run --all-files`, then the same with `--hook-stage pre-push`.

**Settings** live in `cleancut.toml` at the root of the repository. A setting that no check knows is an error. `adr-check` needs no settings.

```toml
base = "origin/main"                     # what a branch is compared with; this is the default

[[adr.contracts]]
label = "dependencies"
paths = ["pyproject.toml", "*/pyproject.toml"]   # `*` also matches `/`

[[adr.contracts]]
label = "public API"
paths = ["clients/*"]
adr = "docs/adr"                         # only an ADR in this folder counts; leave it out to accept any

[adr.duplicates]                         # numbers shared before you adopted the check
"docs/adr/0013" = ["0013-one.md", "0013-other.md"]

[ratchet]
limits = "ratchet.json"

[ratchet.measures.long_files]
builtin = "file-lines"                   # Python, TypeScript and JavaScript, without tests
over = 800
step = 50                                # round limits up, so that small edits leave them alone

[ratchet.measures.suppressions]
builtin = "suppressions"                 # noqa, type: ignore, pragma: no cover, eslint-disable, arch: and so on

[ratchet.measures.private_names]
builtin = "words"                        # whole words, in any case, in every text file that is not a test
words = ["ada", "build-server-1"]
exclude = ["docs/*"]

[ratchet.measures.type_errors]
command = ["uv", "run", "pyright", "--outputjson"]
read = "summary.errorCount"              # where the number is in the JSON it prints
exits = [0, 1]                           # pyright exits with 1 when it finds errors

[coverage]
changed = 90                             # percent of the changed lines that tests must run; this is the default
exclude = ["*/migrations/*"]

[coverage.levels]                        # percent of all lines, for each directory that has a level
"services/api" = 85

[red-first]
links = [".venv", "node_modules"]        # installed dependencies that the old code borrows; this is the default

[[red-first.suites]]
code = ["*/src/*.py"]                    # a fix that changes one of these needs a test
tests = ["*/tests/*"]                    # tests, and the files they use
run = ["test_*.py"]                      # the names of the tests that can be run
project = "pyproject.toml"               # run in the nearest directory above the test that holds this file
command = [".venv/bin/python", "-m", "pytest", "-q", "{test}"]
environment = { PYTHONPATH = "{project}/src" }   # so that the old code is tested, and not the installed code
failed = [1]                             # exit statuses that mean a test failed; this is the default
```

**`adr-required`** compares the working tree with the merge base. A commit trailer `ADR: <path or reason>` also passes, and the hook prints it so that a reviewer sees it. Changing `cleancut.toml` itself always counts as a contract change.

**`ratchet`** keeps its limits in one JSON file. Run `cleancut ratchet --init` to record today's numbers, and `--lower` after one falls. To raise a limit, write `{"limit": 59, "adr": "docs/adr/0009-why.md"}`. Each ADR allows one raise. Set `may-rise = false` on a measure to refuse even that. A `command` prints a whole number as JSON, or an object of names and numbers, so a project can add measures of its own.

**`coverage`** reads lcov reports, which most test runners can write: `cleancut coverage api/coverage.lcov web/lcov.info`. Relative paths in a report start at the directory the report is in, so write it to the directory the tests run in. It lists each changed line that no test runs. A source file that no report mentions is not checked, so tell the test runner to report files that no test loads. With coverage.py that is `source`.

**`red-first`** judges each commit in the branch whose subject starts with "fix", "fixes", "fixed", "bugfix" or "hotfix". It takes the tests that came with the fix, or earlier in the branch, and runs them on copies of the commit before the fix and of the fix itself. One of them must fail on the first and pass on the second. A test that cannot even be loaded without the fix proves nothing. `{tree}` is the root of the copy and `{project}` the directory the command runs in. Check once that the tests load the copy's code: an installed package can come before it. If a fix cannot be tested, give its commit the trailer `Unproven: <reason>`, which the hook prints.

The base is `--base`, else `$CLEANCUT_BASE`, else `base` in `cleancut.toml`. Exit status 1 means there are findings. Status 2 means the check could not run, for example because the base commit is missing. CI needs enough history to find the merge base.

The checks catch mistakes, not evasion: a trailer can hold an empty excuse, a fix can be called something else, and anyone who can merge can change the settings.

## Extending it per project

A project may tighten the standard, never loosen it. Allow lists and excludes are the only ways to loosen it, and each needs a reason in the ADR. Rules specific to one project, such as tenant scoping or framework conventions, are separate hooks in that project. They sit next to `cleancut` and never override it.

## Findings

Run `cleancut check` from the project root. A clean run is silent. Each finding on stderr starts with `path:line: CAnnn message` and includes the layer and a command such as `cleancut explain CA018`. Exit status 1 means architecture findings. Status 2 means the check could not run, including a missing package or zero Python files left to check.

For one statement, put `# arch: CA020 - why, and who finds out` inline or on its own line immediately above it. Unknown or unused rule IDs and missing reasons produce CA000. A single comment may cover two findings from one import statement.

### Coverage and excluded code

```sh
cleancut check --report
cleancut check --config service/pyproject.toml --json
cleancut check --baseline ../base/pyproject.toml --json
```

`--report` prints the checker version, Git HEAD when available, config, source root, package and counts on stdout. HEAD identifies the containing checkout. The checker reads files on disk, including local edits. `--json` emits one object on stdout including `checked`, `excluded`, package-relative `excluded_paths`, effective `suppressions`, raw `suppressed_findings` and deduplicated `findings`. Check `error` for an incomplete run.

Point `--baseline` at a second snapshot's config for the same package. Both source trees must be readable. cleancut lifts exclusions on both sides and compares findings on paths excluded in either snapshot. The advisory lists newly excluded files and added and removed findings, plus a count of existing findings. It matches by package-relative path, enclosing symbol, rule, offending syntax and diagnostic, preserving repeated occurrences. Adding a second `if` to a legacy facade appears even if line numbers shift. Changes to exports and moves can appear on both sides and need review. Advisory findings leave the configured check's exit status unchanged. An unreadable comparison fails with status 2.

Clock and configuration checks follow explicit imports and common local bindings. Broad-handler checks follow straight-line code and `if` branches. Review dynamic bindings, complex control flow and transformations such as clamping a value before delegation separately. The [agent skill](https://github.com/adieyal/llm-skills/tree/main/skills/python-clean-architecture) has the audit checklist.

## Working on cleancut

`uv tool install pre-commit && pre-commit install`, once per clone. A commit then waits for `ruff`; run the tests with `uv run pytest`.

## Versioning

A release tag pins both the rules and the checker. A minor version may add rules; read the changelog in the release notes before bumping `rev`.
