"""Resolve explicit imports for clock and configuration checks without executing project code."""

from __future__ import annotations

import ast

CLOCKS = {
    "datetime.datetime.now", "datetime.datetime.utcnow", "datetime.datetime.today",
    "datetime.date.today", "time.time", "time.time_ns", "uuid.uuid1", "uuid.uuid4",
}

# Keep recognising conventional spellings in snippets without visible imports.
CONVENTIONAL = {
    "datetime": "datetime", "date": "datetime.date", "time": "time", "uuid": "uuid",
    "uuid1": "uuid.uuid1", "uuid4": "uuid.uuid4", "random": "random", "secrets": "secrets",
    "os": "os", "getenv": "os.getenv",
}


class Reads(ast.NodeVisitor):
    def __init__(self):
        self.names = CONVENTIONAL.copy()
        self.enclosing = self.names
        self.clocks: list[ast.Call] = []
        self.config: list[ast.expr] = []

    def resolve(self, node: ast.expr) -> str:
        if isinstance(node, ast.Name):
            return self.names.get(node.id, "")
        if isinstance(node, ast.Attribute):
            owner = self.resolve(node.value)
            if owner:
                return f"{owner}.{node.attr}"
        return ""

    def visit_Import(self, node: ast.Import):
        for alias in node.names:
            root = alias.name.split(".")[0]
            self.names[alias.asname or root] = alias.name if alias.asname else root

    def visit_ImportFrom(self, node: ast.ImportFrom):
        for alias in node.names:
            target = f"{node.module}.{alias.name}" if not node.level else ""
            self.names[alias.asname or alias.name] = target

    def visit_Name(self, node: ast.Name):
        if not isinstance(node.ctx, ast.Load):
            self.names[node.id] = ""
        elif self.resolve(node) == "os.environ":
            self.config.append(node)

    def visit_Attribute(self, node: ast.Attribute):
        if self.resolve(node) == "os.environ":
            self.config.append(node)
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call):
        name = self.resolve(node.func)
        if name == "os.getenv":
            self.config.append(node)
        elif name in CLOCKS or name in {"datetime.now", "datetime.utcnow", "datetime.today"} or (
                name.startswith(("random.", "secrets."))):
            self.clocks.append(node)
        self.generic_visit(node)

    def visit_ExceptHandler(self, node: ast.ExceptHandler):
        if node.type:
            self.visit(node.type)
        if node.name:
            self.names[node.name] = ""
        for statement in node.body:
            self.visit(statement)

    def visit_Assign(self, node: ast.Assign):
        self.visit(node.value)
        for target in node.targets:
            self.visit(target)

    def visit_ClassDef(self, node: ast.ClassDef):
        for expr in [*node.decorator_list, *node.bases, *node.keywords]:
            self.visit(expr)
        outer = self.names
        self.names = outer.copy()
        for statement in node.body:
            self.visit(statement)
        self.names = outer
        self.names[node.name] = ""

    def visit_FunctionDef(self, node: ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda):
        self.visit(node.args)
        if not isinstance(node, ast.Lambda):
            for expr in node.decorator_list:
                self.visit(expr)
            if node.returns:
                self.visit(node.returns)
            self.names[node.name] = ""
        outer, enclosing = self.names, self.enclosing
        self.names = self.enclosing = enclosing.copy()
        for arg in ast.iter_child_nodes(node.args):
            if isinstance(arg, ast.arg):
                self.names[arg.arg] = ""
        if isinstance(node, ast.Lambda):
            self.visit(node.body)
        else:
            for statement in node.body:
                self.visit(statement)
        self.names, self.enclosing = outer, enclosing

    visit_AsyncFunctionDef = visit_Lambda = visit_FunctionDef

    def visit_ListComp(self, node: ast.ListComp | ast.DictComp | ast.SetComp | ast.GeneratorExp):
        outer, enclosing = self.names, self.enclosing
        self.visit(node.generators[0].iter)  # the only part that sees the names of a class body
        self.names = self.enclosing = enclosing.copy()
        for position, generator in enumerate(node.generators):
            if position:
                self.visit(generator.iter)
            self.visit(generator.target)
            for test in generator.ifs:
                self.visit(test)
        if isinstance(node, ast.DictComp):
            self.visit(node.key)
            self.visit(node.value)
        else:
            self.visit(node.elt)
        self.names, self.enclosing = outer, enclosing

    visit_DictComp = visit_SetComp = visit_GeneratorExp = visit_ListComp
