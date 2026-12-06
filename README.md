# cleancut

A prescriptive clean-architecture standard for Python services, and a checker that enforces it.

The standard places every file: business modules with one public surface, a facade that only delegates, ports, use cases and a pure domain. Outside the modules sit persistence, integrations, platform, shared types, `injector` composition and delivery. Read it with `cleancut standard`, or one rule at a time with `cleancut explain CA013`. The source is [`src/cleancut/standard.md`](src/cleancut/standard.md).

The checker uses only the standard library and finds modules on its own. It needs Python 3.11 or later.

## New project

```sh
uv tool install git+https://github.com/adieyal/cleancut@v0.1.0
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
       rev: v0.1.0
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

## Extending it per project

A project may tighten the standard, never loosen it. Allow lists and excludes are the only ways to loosen it, and each needs a reason in the ADR. Rules specific to one project, such as tenant scoping or framework conventions, are separate hooks in that project. They sit next to `cleancut` and never override it.

## Findings

Each finding prints as `path:line: CAnnn message`. Suppress one on its line, or the line before, with `# arch: CA020 - why, and who finds out`. A suppression without a rule id and a reason is itself a finding. The checker reads declarations, not behaviour, so a clean run does not prove compliance. The agent skill [`python-clean-architecture`](https://github.com/adieyal/llm-skills/tree/main/skills/python-clean-architecture) has the audit checklist for that.

## Versioning

A release tag pins both the rules and the checker. A minor version may add rules; read the changelog in the release notes before bumping `rev`.
