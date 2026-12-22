"""Routes hold no logic (spec rule 13, ADR 0009): the pages, the API and later MCP are thin fronts over services.

A route parses its input, calls a service function and renders the answer. This test reads every module in
``routes/`` and fails on what a route must not do: reach the database itself, or grow into a place where logic
lives. The rules are blunt on purpose; they are a tripwire, and the review catches the rest. If a route legitimately
needs more, the logic belongs in a service function (a module of its component, such as ``health.py``).
"""
from __future__ import annotations

import ast
from pathlib import Path

import libraryassembler
import pytest

ROUTES = Path(libraryassembler.__file__).resolve().parent / "routes"

#: A route function may be this long. A service call, a redirect and a flash fit with room to spare.
MAX_STATEMENTS = 12
#: Method names that mean "this code is talking to the database".
DATABASE_CALLS = {"execute", "executemany", "scalar", "scalars", "query", "flush", "commit", "rollback",
                  "begin", "begin_nested", "add_all", "bulk_insert_mappings", "bulk_save_objects"}
#: What a route may take from the database layer: the request's session, to hand to a service.
ALLOWED_DATABASE_NAMES = {"get_session"}


def route_problems(source: str, name: str = "routes/example.py") -> list[str]:
    """What a route module does that routes must not."""
    tree = ast.parse(source)
    problems = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split(".")[0] == "sqlalchemy":
                    problems.append(f"{name}:{node.lineno}: imports {alias.name}; queries belong in a service")
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if module.split(".")[0] == "sqlalchemy":
                problems.append(f"{name}:{node.lineno}: imports from {module}; queries belong in a service")
            if module.endswith("database"):
                for alias in node.names:
                    if alias.name not in ALLOWED_DATABASE_NAMES:
                        problems.append(f"{name}:{node.lineno}: imports {alias.name} from the database layer")
            if module.split(".")[-1] == "models":
                problems.append(f"{name}:{node.lineno}: imports models; a route works with what a service returns")
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr in DATABASE_CALLS:
                problems.append(f"{name}:{node.lineno}: calls .{node.func.attr}(); that is the database's job, "
                                "so it belongs in a service")
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and _is_route(node):
            size = _statements(node)
            if size > MAX_STATEMENTS:
                problems.append(f"{name}:{node.lineno}: route {node.name}() has {size} statements (at most "
                                f"{MAX_STATEMENTS}); move the logic into a service function")
    return problems


def _is_route(function: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    """A function decorated with a ``.get``, ``.post``, ``.route`` and so on, as ``@bp.get(...)``."""
    for decorator in function.decorator_list:
        target = decorator.func if isinstance(decorator, ast.Call) else decorator
        if isinstance(target, ast.Attribute) and target.attr in {"get", "post", "put", "patch", "delete", "route"}:
            return True
    return False


def _statements(function: ast.FunctionDef | ast.AsyncFunctionDef) -> int:
    body = function.body
    if body and isinstance(body[0], ast.Expr) and isinstance(getattr(body[0], "value", None), ast.Constant):
        body = body[1:]  # the docstring
    return sum(1 for statement in body for node in ast.walk(statement) if isinstance(node, ast.stmt))


# --- the rule, applied ---------------------------------------------------------------------------------------------


def _route_files() -> list[Path]:
    return sorted(path for path in ROUTES.glob("*.py") if path.name != "__init__.py")


def test_the_check_has_routes_to_look_at():
    assert {"home.py", "api_v1.py"} <= {path.name for path in _route_files()}


@pytest.mark.parametrize("path", _route_files(), ids=lambda path: path.name)
def test_a_route_module_only_parses_calls_a_service_and_renders(path):
    assert route_problems(path.read_text(encoding="utf-8"), f"routes/{path.name}") == []


def test_the_health_check_is_a_service_the_route_calls():
    from libraryassembler import health

    source = (ROUTES / "api_v1.py").read_text(encoding="utf-8")

    assert "health.check(" in source
    assert callable(health.check)


# --- the check itself ----------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "source, expected",
    [
        ("import sqlalchemy", "imports sqlalchemy"),
        ("from sqlalchemy import text", "imports from sqlalchemy"),
        ("from sqlalchemy.orm import Session", "imports from sqlalchemy.orm"),
        ("from ..database import session_scope", "imports session_scope from the database layer"),
        ("from ..database import get_engine", "imports get_engine from the database layer"),
        ("from ..provenance.models import Activity", "imports models"),
        ("def f(session):\n    session.execute('x')", "calls .execute()"),
        ("def f(session):\n    session.commit()", "calls .commit()"),
        ("def f(db):\n    return db.query(1)", "calls .query()"),
    ],
)
def test_the_check_catches_a_route_that_reaches_the_database(source, expected):
    problems = route_problems(source)

    assert len(problems) == 1
    assert expected in problems[0]


def test_the_check_catches_a_route_that_has_grown_logic():
    body = "\n".join(f"    value_{i} = {i}" for i in range(MAX_STATEMENTS + 1))
    source = f"@bp.get('/x')\ndef x():\n{body}\n    return value_0\n"

    problems = route_problems(source)

    assert len(problems) == 1
    assert "route x() has" in problems[0]


def test_the_check_counts_nested_statements():
    source = (
        "@bp.post('/x')\ndef x():\n"
        "    for i in range(3):\n"
        + "".join(f"        if i == {n}:\n            continue\n" for n in range(MAX_STATEMENTS))
        + "    return 1\n"
    )

    assert route_problems(source)


def test_the_check_lets_a_thin_route_through():
    source = (
        "from flask import Blueprint, redirect\n"
        "from ..database import get_session\n"
        "from .. import health\n"
        "bp = Blueprint('x', __name__)\n"
        "@bp.get('/x')\n"
        "def x():\n"
        "    '''A docstring is free.'''\n"
        "    status = health.check(get_session())\n"
        "    return {'status': status.status}\n"
    )

    assert route_problems(source) == []


def test_a_helper_that_is_not_a_route_may_be_longer_than_a_route_but_not_touch_the_database():
    body = "\n".join(f"    value_{i} = {i}" for i in range(MAX_STATEMENTS + 5))
    long_helper = f"def helper():\n{body}\n    return value_0\n"

    assert route_problems(long_helper) == []
    assert route_problems("def helper(s):\n    s.execute('x')")
