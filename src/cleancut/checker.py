"""Check one package against the cleancut standard (standard.md in this package).

Reads [tool.clean-architecture] from pyproject.toml. Standard library only.
Each finding prints as `path:line: CAnnn message`; `cleancut explain CAnnn` shows the rule.
Suppress one finding on its line, or the line before, with `# arch: CA012 - reason`.
A suppression without a rule id and a reason is itself a finding.
"""

from __future__ import annotations

import ast
import fnmatch
import io
import re
import sys
import tokenize
import tomllib
from collections.abc import Iterator
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path

from . import rules
from .bindings import Reads

OUTER_KINDS = ("delivery", "persistence", "integrations", "platform", "composition", "shared")
APPLICATION_ROLES = frozenset({"application", "ports", "dtos", "errors", "use_cases"})
INSIDE_MODULE = APPLICATION_ROLES | {"domain"}

# Standard-library modules that do I/O, read the environment, or are non-deterministic.
DOMAIN_BANNED = frozenset({
    "asyncio", "concurrent", "ctypes", "dbm", "ftplib", "glob", "http", "imaplib", "io", "logging",
    "mmap", "multiprocessing", "os", "pathlib", "poplib", "random", "secrets", "select", "selectors",
    "shelve", "shutil", "signal", "smtplib", "socket", "socketserver", "sqlite3", "ssl", "subprocess",
    "sys", "tempfile", "threading", "time", "urllib", "webbrowser", "wsgiref", "xmlrpc",
})
APPLICATION_BANNED = DOMAIN_BANNED - {"asyncio", "concurrent", "io", "logging"}
ALWAYS_ALLOWED = frozenset({"__future__", "typing_extensions"})

BARE_CONTAINERS = frozenset({
    "dict", "list", "set", "frozenset", "tuple", "Dict", "List", "Set", "FrozenSet", "Tuple",
    "Mapping", "MutableMapping", "Sequence", "MutableSequence", "Iterable", "Iterator",
    "AsyncIterable", "AsyncIterator", "Collection", "Callable", "Awaitable", "Generator",
    "AsyncGenerator",
})
TRANSACTION_METHODS = frozenset({"atomic", "transaction", "begin", "commit", "rollback"})
REQUESTS_VERBS = frozenset({"get", "post", "put", "patch", "delete", "head", "options", "request"})
SDK_CLIENTS = frozenset({"OpenAI", "AsyncOpenAI", "AzureOpenAI", "AsyncAzureOpenAI", "Anthropic",
                         "AsyncAnthropic"})
SUPPRESSION = re.compile(r"#\s*arch:\s*(?P<body>.*)$")
SUPPRESSION_BODY = re.compile(r"^(?P<ids>CA\d{3}(?:\s*,\s*CA\d{3})*)\s+-\s+\S")
BRANCHING = (ast.If, ast.IfExp, ast.Try, ast.While, ast.Match, ast.With, ast.AsyncWith)
COMPOSITION_WORK = (ast.For, ast.AsyncFor, ast.While, ast.Try, ast.With, ast.AsyncWith)


@dataclass(frozen=True)
class Config:
    root: Path
    package: str
    source: Path
    modules: str
    packages: dict[str, list[str]]
    domain_allow: frozenset[str]
    application_allow: frozenset[str]
    exclude: tuple[str, ...]

    @property
    def package_dir(self) -> Path:
        return self.source / self.package


@dataclass(frozen=True)
class Place:
    """Where a file sits: its kind and, inside a module, the module and the file's role."""

    kind: str
    module: str | None = None
    role: str | None = None


@dataclass(frozen=True)
class Finding:
    path: Path
    line: int
    rule: str
    message: str
    symbol: str = field(default="", compare=False)
    syntax: str = field(default="", compare=False)
    statement: tuple[int, int] | None = field(default=None, compare=False)


DEFINITIONS = (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)


def offending_syntax(node: ast.AST) -> str:
    """Ignore positions and unrelated changes to a branch or definition's body."""
    if isinstance(node, (ast.If, ast.While, ast.IfExp)):
        return f"{type(node).__name__} {ast.unparse(node.test)}"
    if isinstance(node, DEFINITIONS):
        return node.name
    if isinstance(node, ast.ExceptHandler):
        return ast.unparse(node.type) if node.type else "except"
    return ast.unparse(node)


@dataclass
class SourceFile:
    path: Path
    name: str
    place: Place
    tree: ast.Module
    lines: list[str]
    findings: list[Finding] = field(default_factory=list)

    @cached_property
    def parents(self) -> dict[ast.AST, ast.AST]:
        return {child: parent for parent in ast.walk(self.tree) for child in ast.iter_child_nodes(parent)}

    def report(self, node: ast.AST | int, rule: str, message: str) -> None:
        if isinstance(node, int):
            self.findings.append(Finding(self.path, node, rule, message))
            return
        names = []
        statement = None
        current = node
        while current is not self.tree:
            if statement is None and isinstance(current, (ast.stmt, ast.ExceptHandler)):
                statement = (current.lineno, current.col_offset)
            if isinstance(current, DEFINITIONS):
                names.append(current.name)
            current = self.parents[current]
        self.findings.append(Finding(self.path, node.lineno, rule, message, ".".join(reversed(names)),
                                     offending_syntax(node), statement))


def load_config(path: Path) -> Config:
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    section = data.get("tool", {}).get("clean-architecture")
    if not isinstance(section, dict) or not isinstance(section.get("package"), str) or not section["package"]:
        raise SystemExit(f"{path}: add [tool.clean-architecture] with at least `package = \"...\"`")
    packages = {kind: [kind] for kind in OUTER_KINDS}
    packages.update({kind: list(names) for kind, names in section.get("packages", {}).items()})
    unknown = set(packages) - set(OUTER_KINDS)
    if unknown:
        raise SystemExit(f"{path}: unknown package kinds {sorted(unknown)}; use {list(OUTER_KINDS)}")
    domain_allow = frozenset(section.get("domain-allow", ()))
    root = path.resolve().parent
    return Config(
        root=root,
        package=section["package"],
        source=root / section.get("source", "src"),
        modules=section.get("modules", "modules"),
        packages=packages,
        domain_allow=domain_allow,
        application_allow=domain_allow | frozenset(section.get("application-allow", ())),
        exclude=tuple(section.get("exclude", ())),
    )


# --- Placement -------------------------------------------------------------------------------


def classify(parts: tuple[str, ...], config: Config) -> Place:
    """Place a dotted module path, given relative to the package and without `__init__`."""
    if not parts or parts == ("__main__",):
        return Place("entry")
    head = parts[0]
    if head == config.modules:
        if len(parts) == 1:
            return Place("modules-init")
        module = parts[1]
        if len(parts) == 2:
            return Place("module", module, "root")
        layer = parts[2]
        if layer in ("facade", "domain"):
            return Place("module", module, layer)
        if layer == "application":
            if len(parts) == 3:
                return Place("module", module, "application")
            roles = {"ports": "ports", "dtos": "dtos", "errors": "errors", "use_cases": "use_cases"}
            return Place("module", module, roles.get(parts[3], "application"))
        return Place("module", module, "stray")
    matches = [(len(prefix), kind) for kind, names in config.packages.items() for name in names
               if parts[: len(prefix := tuple(name.split(".")))] == prefix]
    return Place(max(matches)[1]) if matches else Place("unplaced")


def module_parts(path: Path, config: Config) -> tuple[str, ...]:
    parts = path.relative_to(config.package_dir).with_suffix("").parts
    return parts[:-1] if parts[-1] == "__init__" else parts


# --- Imports ---------------------------------------------------------------------------------


def imported_modules(source: SourceFile, known: set[str]) -> Iterator[tuple[ast.AST, str]]:
    """Yield (node, absolute module name) for every import. Resolves relative imports and
    `from package import submodule`."""
    own = source.name.split(".")
    base_package = own if source.path.name == "__init__.py" else own[:-1]
    for node in ast.walk(source.tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield node, alias.name
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                anchor = base_package[: len(base_package) - node.level + 1]
                target = ".".join(anchor + ([node.module] if node.module else []))
            else:
                target = node.module or ""
            for alias in node.names:
                candidate = f"{target}.{alias.name}"
                yield node, candidate if candidate in known else target


def internal_import_allowed(src: Place, tgt: Place) -> bool:
    same = src.kind == "module" and tgt.kind == "module" and src.module == tgt.module
    other_root = tgt.kind == "module" and tgt.role == "root" and not same
    match src.kind, src.role:
        case "module", "domain":
            return (same and tgt.role == "domain") or tgt.kind == "shared"
        case "module", role if role in APPLICATION_ROLES:
            return (same and tgt.role in INSIDE_MODULE) or other_root or tgt.kind == "shared"
        case "module", "facade":
            return (same and tgt.role in INSIDE_MODULE) or tgt.kind == "shared"
        case "module", "root":
            return same
        case "module", _:
            return True  # a stray file is reported as CA002
        case "modules-init", _:
            return False
        case ("persistence" | "integrations"), _:
            return (tgt.kind == "module" and tgt.role == "root") or tgt.kind in {
                "shared", "platform", src.kind}
        case "platform", _:
            return tgt.kind in {"platform", "shared"}
        case "shared", _:
            return tgt.kind == "shared"
        case "composition", _:
            return tgt.kind not in {"delivery", "entry"}
        case "delivery", _:
            return tgt.kind in {"delivery", "composition", "platform", "shared"} or (
                tgt.kind == "module" and tgt.role == "root")
        case _:
            return True  # entry points may import anything; unplaced files are reported as CA001


def check_internal_import(source: SourceFile, node: ast.AST, target: Place) -> None:
    src = source.place
    if target.kind == "module" and target.role != "root" and src.module != target.module:
        source.report(node, "CA004", f"import module {target.module!r} from its package root only")
    elif not internal_import_allowed(src, target):
        where = src.kind + (f" {src.role}" if src.role else "")
        to = target.kind + (f" {target.role}" if target.role else "")
        source.report(node, "CA003", f"{where} may not import {to}")


def check_external_import(source: SourceFile, node: ast.AST, name: str, config: Config) -> None:
    src = source.place
    top = name.split(".")[0]
    if top in ALWAYS_ALLOWED:
        return
    if src.kind == "shared" or src.role == "domain":
        banned, allow, rule = DOMAIN_BANNED, config.domain_allow, "CA005"
    elif src.kind == "module" and src.role != "stray":
        banned, allow, rule = APPLICATION_BANNED, config.application_allow, "CA006"
    else:
        return
    if top in allow or (top in sys.stdlib_module_names and top not in banned):
        return
    reason = "does I/O or is non-deterministic" if top in banned else "is not on the allow list"
    layer = "shared code" if src.kind == "shared" else f"module {src.role}"
    source.report(node, rule, f"{layer} may not import {top!r}: it {reason}. Reach it through a "
                  "port, or add it to the project's allow list")


# --- Shape helpers ---------------------------------------------------------------------------


def base_names(node: ast.ClassDef) -> list[str]:
    names = []
    for base in node.bases:
        target = base.value if isinstance(base, ast.Subscript) else base
        if isinstance(target, ast.Name):
            names.append(target.id)
        elif isinstance(target, ast.Attribute):
            names.append(target.attr)
    return names


def is_protocol(node: ast.ClassDef) -> bool:
    return "Protocol" in base_names(node)


def is_enum(node: ast.ClassDef) -> bool:
    return any(name.endswith(("Enum", "Flag")) for name in base_names(node))


def is_exception(node: ast.ClassDef) -> bool:
    return any(name.endswith(("Error", "Exception")) for name in base_names(node))


def is_frozen_dataclass(node: ast.ClassDef) -> bool:
    for decorator in node.decorator_list:
        if not isinstance(decorator, ast.Call):
            continue
        func = decorator.func
        name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", "")
        frozen = any(k.arg == "frozen" and isinstance(k.value, ast.Constant) and k.value.value is True
                     for k in decorator.keywords)
        if name == "dataclass" and frozen:
            return True
    return False


def is_docstring(node: ast.stmt) -> bool:
    return isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(
        node.value.value, str)


def is_type_alias(node: ast.stmt) -> bool:
    if type(node).__name__ == "TypeAlias":
        return True
    return isinstance(node, ast.AnnAssign) and getattr(
        node.annotation, "id", getattr(node.annotation, "attr", "")) == "TypeAlias"


def is_type_checking_block(node: ast.stmt) -> bool:
    return isinstance(node, ast.If) and getattr(
        node.test, "id", getattr(node.test, "attr", "")) == "TYPE_CHECKING"


def methods(node: ast.ClassDef) -> list[ast.FunctionDef | ast.AsyncFunctionDef]:
    return [item for item in node.body if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))]


def is_public(name: str) -> bool:
    return not name.startswith("_")


def is_property(method: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    return any(isinstance(d, ast.Name) and d.id in {"property", "cached_property"}
               for d in method.decorator_list)


def annotation_problems(node: ast.expr | None) -> Iterator[str]:
    if node is None:
        yield "missing annotation"
        return
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        try:
            node = ast.parse(node.value, mode="eval").body
        except SyntaxError:
            return
    yield from _annotation_problems(node, subscripted=False)


def _annotation_problems(node: ast.expr, subscripted: bool) -> Iterator[str]:
    if isinstance(node, ast.Subscript):
        yield from _annotation_problems(node.value, subscripted=True)
        yield from _annotation_problems(node.slice, subscripted=False)
    elif isinstance(node, (ast.Name, ast.Attribute)):
        name = node.id if isinstance(node, ast.Name) else node.attr
        if name == "Any":
            yield "`Any`"
        elif name in BARE_CONTAINERS and not subscripted:
            yield f"bare `{name}` without element types"
    elif isinstance(node, ast.BinOp):
        yield from _annotation_problems(node.left, False)
        yield from _annotation_problems(node.right, False)
    elif isinstance(node, (ast.Tuple, ast.List)):
        for element in node.elts:
            yield from _annotation_problems(element, False)


def check_signature(source: SourceFile, method: ast.FunctionDef | ast.AsyncFunctionDef, owner: str) -> None:
    arguments = method.args
    params = arguments.posonlyargs + arguments.args + arguments.kwonlyargs
    if params and params[0].arg in {"self", "cls"}:
        params = params[1:]
    for param in params:
        for problem in annotation_problems(param.annotation):
            source.report(param, "CA010", f"{owner}.{method.name}({param.arg}): {problem}")
    if method.name != "__init__":
        for problem in annotation_problems(method.returns):
            source.report(method, "CA010", f"{owner}.{method.name} return: {problem}")


def call_name(node: ast.Call) -> tuple[str, str]:
    """(owner, name) of a call: `datetime.now()` gives ("datetime", "now")."""
    func = node.func
    if isinstance(func, ast.Name):
        return "", func.id
    if isinstance(func, ast.Attribute):
        owner = func.value
        return (owner.id if isinstance(owner, ast.Name) else getattr(owner, "attr", "")), func.attr
    return "", ""


# --- Shape rules -----------------------------------------------------------------------------


def check_module_layout(config: Config, files: list[Path]) -> Iterator[Finding]:
    allowed = {"__init__.py", "facade.py", "domain.py", "domain", "application", "__pycache__"}
    modules_dir = config.package_dir / config.modules
    for directory in sorted(p for p in modules_dir.glob("*") if p.is_dir() and p.name != "__pycache__"):
        for entry in sorted(directory.iterdir()):
            if entry.name not in allowed and not is_excluded(entry, config):
                yield Finding(entry, 1, "CA002", "a module root holds only __init__.py, facade.py, "
                              "domain.py or domain/, and application/")
        if (directory / "domain.py").exists() and (directory / "domain").exists():
            yield Finding(directory / "domain.py", 1, "CA002", "use domain.py or domain/, not both")
        application = directory / "application"
        if (application / "use_cases.py").exists() and (application / "use_cases").exists():
            yield Finding(application / "use_cases.py", 1, "CA002",
                          "use use_cases.py or use_cases/, not both")
    for directory in sorted({path.parent for path in files}):
        if not (directory / "__init__.py").exists():
            yield Finding(directory, 1, "CA001", "add __init__.py: every package directory needs one")


def check_ports(source: SourceFile) -> None:
    for node in source.tree.body:
        if is_docstring(node) or isinstance(node, (ast.Import, ast.ImportFrom)):
            continue
        if is_type_alias(node) or is_type_checking_block(node):
            continue
        if isinstance(node, ast.ClassDef) and is_protocol(node):
            for method in methods(node):
                if method.name in TRANSACTION_METHODS and not node.name.endswith("UnitOfWork"):
                    source.report(method, "CA009", f"put {method.name}() on a separate Protocol "
                                  "whose name ends in UnitOfWork")
                if is_public(method.name):
                    check_signature(source, method, f"port {node.name}")
        elif isinstance(node, ast.ClassDef):
            source.report(node, "CA008", f"{node.name} is not a Protocol: move it to dtos.py or errors.py")
        else:
            source.report(node, "CA008", "ports.py holds only Protocols, type aliases and imports")


def check_dtos(source: SourceFile) -> None:
    for node in source.tree.body:
        if not isinstance(node, ast.ClassDef):
            continue
        if not (is_enum(node) or is_frozen_dataclass(node)):
            source.report(node, "CA011", f"{node.name}: make it @dataclass(frozen=True) or an Enum")
        for item in node.body:
            if isinstance(item, ast.AnnAssign):
                for problem in annotation_problems(item.annotation):
                    source.report(item, "CA010", f"field of {node.name}: {problem}")


def check_errors(source: SourceFile) -> None:
    classes = [n for n in source.tree.body if isinstance(n, ast.ClassDef)]
    local = {c.name for c in classes}
    errors = [c for c in classes if not is_enum(c)]
    roots = [c for c in errors if not set(base_names(c)) & local]
    for root in roots:
        if not is_exception(root):
            source.report(root, "CA012", f"{root.name}: errors.py holds exceptions and their code Enums")
    for extra in roots[1:]:
        source.report(extra, "CA012", f"{extra.name}: derive every error from the module's one base "
                      f"error, {roots[0].name}")


def check_use_cases(source: SourceFile) -> None:
    for node in source.tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and is_public(node.name):
            source.report(node, "CA013", f"{node.name}: no public functions in use cases; make it "
                          "private or a use case class")
        if not isinstance(node, ast.ClassDef) or not is_public(node.name):
            continue
        public = {m.name for m in methods(node) if is_public(m.name)}
        if public != {"execute"}:
            source.report(node, "CA013", f"use case {node.name} has exactly one public method, "
                          f"execute (found {sorted(public) or 'none'})")
        for method in methods(node):
            if method.name == "__call__":
                source.report(method, "CA013", f"{node.name}: use execute(), not __call__")
            if method.name == "__init__" and (
                    method.args.posonlyargs or method.args.args[1:] or method.args.vararg):
                source.report(method, "CA013", f"{node.name}.__init__: take dependencies as "
                              "keyword-only arguments (`def __init__(self, *, store: Store)`)")


def check_application_file(source: SourceFile) -> None:
    for node in source.tree.body:
        if (isinstance(node, ast.ClassDef) and is_public(node.name)
                and {m.name for m in methods(node)} & {"execute", "__call__"}):
            source.report(node, "CA014", f"{node.name} is a workflow: move it to use_cases")


def delegating_loop(node: ast.AST) -> bool:
    return isinstance(node, (ast.For, ast.AsyncFor)) and len(node.body) == 1 and isinstance(
        node.body[0], ast.Expr) and isinstance(node.body[0].value, (ast.Yield, ast.Await))


def check_facade(source: SourceFile) -> None:
    classes = [n for n in source.tree.body if isinstance(n, ast.ClassDef) and is_public(n.name)]
    if len(classes) != 1:
        source.report(1, "CA015", f"facade.py defines exactly one public class (found {len(classes)})")
    for node in source.tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and is_public(node.name):
            source.report(node, "CA015", f"{node.name}: no public functions in facade.py")
    for cls in classes:
        for method in methods(cls):
            if is_public(method.name):
                check_signature(source, method, f"facade {cls.name}")
            for inner in ast.walk(method):
                loop = isinstance(inner, (ast.For, ast.AsyncFor)) and not delegating_loop(inner)
                if isinstance(inner, ast.comprehension):
                    for condition in inner.ifs:
                        source.report(condition, "CA015", f"{cls.name}.{method.name}: move this "
                                      "comprehension filter into a use case")
                if isinstance(inner, BRANCHING) or loop:
                    source.report(inner, "CA015", f"{cls.name}.{method.name}: a facade only "
                                  "delegates; move this into a use case")


def check_root(source: SourceFile, files: dict[str, Path]) -> None:
    exported: dict[str, tuple[str, ast.ImportFrom]] = {}
    declared: list[str] | None = None
    facades = 0
    for node in source.tree.body:
        if is_docstring(node) or (isinstance(node, ast.ImportFrom) and node.module == "__future__"):
            continue
        if isinstance(node, ast.ImportFrom) and node.level == 1 and node.module:
            for alias in node.names:
                if alias.name == "*":
                    source.report(node, "CA016", "no star imports in the module root")
                else:
                    exported[alias.asname or alias.name] = (alias.name, node)
            if node.module == "facade":
                facades += len(node.names)
            if node.module.startswith("application.use_cases"):
                source.report(node, "CA016", "never export use cases; callers use the facade")
            continue
        if (isinstance(node, ast.Assign) and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name) and node.targets[0].id == "__all__"
                and isinstance(node.value, (ast.List, ast.Tuple))):
            declared = [e.value for e in node.value.elts if isinstance(e, ast.Constant)]
            continue
        source.report(node, "CA016", "the module root only re-exports (`from .x import Name`) and "
                      "declares __all__")
    if facades != 1:
        source.report(1, "CA016", f"export exactly one facade from .facade (found {facades})")
    if declared is None:
        source.report(1, "CA016", "declare __all__ listing every re-exported name")
    elif set(declared) != set(exported):
        missing, extra = sorted(set(exported) - set(declared)), sorted(set(declared) - set(exported))
        source.report(1, "CA016", f"__all__ must match the imports (missing {missing}, extra {extra})")
    port_types = names_in(files.get("ports"))
    for public_name, (name, node) in exported.items():
        definition = find_definition(files.get(node.module or ""), name)
        if isinstance(definition, (ast.FunctionDef, ast.AsyncFunctionDef)):
            source.report(node, "CA016", f"{public_name}: never export functions; expose behaviour "
                          "through the facade")
        elif isinstance(definition, ast.ClassDef) and node.module != "facade":
            behaviour = [m.name for m in methods(definition) if is_public(m.name) and not is_property(m)]
            plain = not (is_protocol(definition) or is_enum(definition) or is_exception(definition))
            if plain and behaviour and name not in port_types:
                source.report(node, "CA017", f"{public_name} has behaviour ({', '.join(behaviour)}): "
                              "return a DTO from the facade instead")


def find_definition(path: Path | None, name: str) -> ast.stmt | None:
    if path is None or not path.is_file():
        return None
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
            return node
    return None


def names_in(path: Path | None) -> set[str]:
    if path is None or not path.is_file():
        return set()
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Name):
            names.add(node.id)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            names.update(re.findall(r"[A-Za-z_]\w*", node.value))
    return names


COMPLEX = (ast.Try, ast.TryStar, ast.Match, ast.With, ast.AsyncWith, ast.While, ast.For, ast.AsyncFor)


def swallows_exception(body: list[ast.stmt], falls_through: bool = True) -> bool:
    """Follow straight-line code and both arms of an if. Leave complex exits to review."""
    for statement in reversed(body):
        if isinstance(statement, ast.Raise):
            falls_through = False
        elif isinstance(statement, (ast.Return, ast.Break, ast.Continue)):
            falls_through = True
        elif isinstance(statement, ast.If):
            if isinstance(statement.test, ast.Constant):
                branch = statement.body if statement.test.value else statement.orelse
                falls_through = swallows_exception(branch, falls_through)
            else:
                falls_through = (swallows_exception(statement.body, falls_through)
                                 or swallows_exception(statement.orelse, falls_through))
        elif isinstance(statement, COMPLEX) and any(isinstance(n, ast.Raise) for n in ast.walk(statement)):
            falls_through = False
    return falls_through


def check_broad_except(source: SourceFile) -> None:
    for node in ast.walk(source.tree):
        if not isinstance(node, ast.ExceptHandler):
            continue
        caught = node.type
        names = caught.elts if isinstance(caught, ast.Tuple) else [caught] if caught else []
        broad = caught is None or any(
            isinstance(n, ast.Name) and n.id in {"Exception", "BaseException"} for n in names)
        if broad and swallows_exception(node.body):
            source.report(node, "CA020", "a broad except must re-raise; catch the exception you expect")


def check_composition(source: SourceFile) -> None:
    for node in ast.walk(source.tree):
        if isinstance(node, COMPOSITION_WORK):
            source.report(node, "CA021", "composition only constructs; move loops, try and with into "
                          "an adapter or a use case")
    for node in source.tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and is_public(node.name) and (
                node.name != "container"):
            source.report(node, "CA023", f"{node.name}: composition exposes injector Modules and one "
                          "`container()` function; bind this with a @provider instead")
        elif isinstance(node, ast.ClassDef) and is_public(node.name):
            if "Module" not in base_names(node):
                source.report(node, "CA023", f"{node.name}: composition classes are injector Modules")
                continue
            for method in methods(node):
                providers = {getattr(d, "id", getattr(d, "attr", "")) for d in method.decorator_list}
                if providers & {"provider", "multiprovider"} and method.returns is None:
                    source.report(method, "CA023", f"{node.name}.{method.name}: annotate the provided "
                                  "type; injector binds by it")


def check_timeouts(source: SourceFile) -> None:
    for node in ast.walk(source.tree):
        if not isinstance(node, ast.Call):
            continue
        owner, name = call_name(node)
        keywords = {k.arg for k in node.keywords}
        if None in keywords:
            continue  # **kwargs: cannot tell
        missing = "timeout" not in keywords and (
            (owner == "requests" and name in REQUESTS_VERBS)
            or (name == "urlopen" and len(node.args) < 3)
            or name in SDK_CLIENTS)
        if missing:
            source.report(node, "CA022", f"{name}(): pass timeout=")


def check_shapes(source: SourceFile, module_files: dict[str, dict[str, Path]]) -> None:
    place = source.place
    if place.kind == "unplaced":
        source.report(1, "CA001", "place this file in a module or an outer package "
                      f"({', '.join(OUTER_KINDS)}), or map its package in the config")
    if place.kind == "modules-init" and any(not is_docstring(n) for n in source.tree.body):
        source.report(1, "CA016", "the modules package's __init__.py holds no code")
    if place.kind == "module":
        for node in ast.walk(source.tree):
            if isinstance(node, ast.ClassDef) and is_protocol(node) and place.role != "ports":
                source.report(node, "CA007", "declare Protocols only in application/ports.py")
        role_checks = {"ports": check_ports, "dtos": check_dtos, "errors": check_errors,
                       "use_cases": check_use_cases, "application": check_application_file,
                       "facade": check_facade}
        if place.role in role_checks:
            role_checks[place.role](source)
        elif place.role == "root":
            check_root(source, module_files.get(place.module or "", {}))
    if place.kind in {"module", "persistence", "integrations", "shared"}:
        reads = Reads()
        reads.visit(source.tree)
        if place.kind != "integrations":
            for call in reads.clocks:
                source.report(call, "CA018", f"{ast.unparse(call.func)}(): take time and ids "
                              "from a Clock or id port, or as arguments")
        for read in reads.config:
            source.report(read, "CA019", "take configuration as constructor arguments; composition "
                          "reads it")
    if place.kind in {"module", "composition"}:
        check_broad_except(source)
    if place.kind == "composition":
        check_composition(source)
    check_timeouts(source)


# --- Driver ----------------------------------------------------------------------------------


@dataclass
class Scan:
    checked: list[Path]
    excluded: list[Path]
    findings: list[Finding] = field(default_factory=list)
    suppressions: int = 0
    suppressed_findings: int = 0


def apply_suppressions(source: SourceFile, scan: Scan) -> None:
    text = "\n".join(source.lines)
    if "arch:" not in text:
        scan.findings.extend(source.findings)
        return
    statements = [n for n in ast.walk(source.tree) if isinstance(n, (ast.stmt, ast.ExceptHandler))]
    remaining = source.findings
    errors: list[Finding] = []
    tokens = list(tokenize.generate_tokens(io.StringIO(text).readline))
    separated = {t.start[0] for t in tokens if t.type == tokenize.OP and t.string == ";"}
    for token in tokens:
        if token.type != tokenize.COMMENT or not (match := SUPPRESSION.search(token.string)):
            continue
        number, column = token.start
        body = SUPPRESSION_BODY.match(match.group("body").strip())
        if not body:
            errors.append(Finding(source.path, number, "CA000",
                                  "write suppressions as `# arch: CA012 - reason`"))
            continue
        inline = bool(token.line[:column].strip())
        target = number if inline else number + 1
        starts = [(n.lineno, n.col_offset) for n in statements if n.lineno == target]
        if inline and not starts:
            starts = [(n.lineno, n.col_offset) for n in statements if n.end_lineno == target]
        anchor = (max if inline else min)(starts, default=None)
        before = len(remaining)
        for rule in re.split(r"\s*,\s*", body.group("ids")):
            if rule not in rules.rule_ids():
                errors.append(Finding(source.path, number, "CA000", f"unknown suppression {rule}"))
                continue
            kept = []
            for finding in remaining:
                # A one-line handler and its suite can share a diagnostic line.
                bound = (finding.statement is not None and finding.statement == anchor) or (
                    finding.line == target and (not finding.statement or target not in separated)
                )
                if finding.rule != rule or not bound:
                    kept.append(finding)
            if len(kept) == len(remaining):
                errors.append(Finding(source.path, number, "CA000", f"unused suppression {rule}"))
            remaining = kept
        if len(remaining) < before:
            scan.suppressions += 1
            scan.suppressed_findings += before - len(remaining)
    scan.findings.extend(remaining)
    scan.findings.extend(errors)


def is_excluded(path: Path, config: Config) -> bool:
    """A path an ``exclude`` glob matches, or a folder whose every Python file is excluded."""
    relative = path.relative_to(config.package_dir).as_posix()
    if any(fnmatch.fnmatch(relative, pattern) for pattern in config.exclude):
        return True
    if not path.is_dir():
        return False
    sources = [p for p in path.rglob("*.py") if "__pycache__" not in p.parts]
    return bool(sources) and all(is_excluded(p, config) for p in sources)


def sources(config: Config) -> Iterator[Path]:
    for path in sorted(config.package_dir.rglob("*.py")):
        if "__pycache__" not in path.parts and path.is_file():
            yield path


def collect(config: Config) -> list[Path]:
    return [path for path in sources(config) if not is_excluded(path, config)]


def scan(config: Config) -> Scan:
    if not config.package_dir.is_dir():
        raise SystemExit(f"{config.package_dir}: package not found; set `source` and `package`")
    result = Scan([], [])
    for path in sources(config):
        group = result.excluded if is_excluded(path, config) else result.checked
        group.append(path)
    paths = result.checked
    if not paths:
        return result
    parts = {path: module_parts(path, config) for path in paths}
    names = {path: ".".join((config.package, *parts[path])) for path in paths}
    known = set(names.values())
    module_files: dict[str, dict[str, Path]] = {}
    for path in paths:
        place = classify(parts[path], config)
        if place.kind == "module" and place.module:
            files = module_files.setdefault(place.module, {})
            files[".".join(parts[path][2:]) or "__init__"] = path
            if place.role == "ports":
                files["ports"] = path
    result.findings.extend(check_module_layout(config, paths))
    for path in paths:
        text = path.read_text(encoding="utf-8")
        source = SourceFile(path, names[path], classify(parts[path], config),
                            ast.parse(text, filename=str(path)), text.splitlines())
        for node, target in imported_modules(source, known):
            if target == config.package or target.startswith(config.package + "."):
                check_internal_import(source, node, classify(tuple(target.split(".")[1:]), config))
            else:
                check_external_import(source, node, target, config)
        check_shapes(source, module_files)
        apply_suppressions(source, result)
    return result


def check(config: Config) -> list[Finding]:
    result = scan(config)
    if not result.checked:
        raise SystemExit(f"{config.package_dir}: 0 checked, {len(result.excluded)} excluded")
    return result.findings


def run(config_path: Path, *, report: bool = False, json_output: bool = False,
        baseline: Path | None = None) -> int:
    from .reporting import run_check

    return run_check(config_path, report=report, json_output=json_output, baseline=baseline)
