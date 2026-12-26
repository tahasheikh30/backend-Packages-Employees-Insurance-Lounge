"""Layering rules, enforced. The same rules are also declared for import-linter in pyproject.toml."""
from __future__ import annotations

import ast
import shutil
import subprocess
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parent.parent / "app"
FRAMEWORKS = {"fastapi", "starlette", "psycopg2", "sqlalchemy", "alembic", "httpx", "requests"}


def imports(path: Path) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            found.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            found.add(node.module)
    return found


def modules(layer: str):
    return sorted((APP / layer).rglob("*.py"))


def test_domain_is_pure():
    """Domain code imports no framework, driver, or outer layer."""
    banned = ("app.api", "app.services", "app.repositories", "app.core", "app.middleware", "app.factory")
    for f in modules("domain"):
        for name in imports(f):
            assert name.split(".")[0] not in FRAMEWORKS, f"{f.name} imports {name}"
            assert not name.startswith(banned), f"{f.name} imports {name}"


def test_repositories_do_not_depend_on_services_or_api():
    for f in modules("repositories"):
        for name in imports(f):
            assert not name.startswith(("app.services", "app.api", "app.factory")), f"{f.name} imports {name}"


def test_services_do_not_depend_on_api_or_know_http():
    for f in modules("services"):
        for name in imports(f):
            assert not name.startswith(("app.api", "app.factory", "app.middleware")), f"{f.name} imports {name}"
            assert name.split(".")[0] not in {"fastapi", "starlette"}, f"{f.name} imports {name}"


def test_sql_lives_only_in_repositories_core_and_migrations():
    for layer in ("api", "services", "domain", "middleware"):
        for f in modules(layer):
            assert "psycopg2" not in imports(f) and "sqlalchemy" not in imports(f), f"{f} touches the database driver"


def test_nobody_but_config_reads_the_environment():
    for f in APP.rglob("*.py"):
        if f.name in {"config.py", "main.py", "seed.py", "sync_directory.py", "maintain_policies.py", "send_payroll.py", "bootstrap.py"}:   # the entry points that may read the environment
            continue
        text = f.read_text()
        assert "os.environ" not in text and "os.getenv" not in text, f"{f} reads the environment"


def test_no_float_arithmetic_for_money_in_domain():
    for f in modules("domain"):
        tree = ast.parse(f.read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "float":
                raise AssertionError(f"{f.name} uses float()")


@pytest.mark.skipif(shutil.which("lint-imports") is None, reason="import-linter not installed")
def test_import_linter_contracts_pass():
    root = APP.parent
    r = subprocess.run(["lint-imports"], cwd=root, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
