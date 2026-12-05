"""Deployment files must agree with each other (the lesson of ATT-08 in the Attendance app)."""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_python_version_agrees_everywhere():
    docker = (ROOT / "Dockerfile").read_text()
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text()
    version = (ROOT / ".python-version").read_text().strip()
    assert re.search(rf"python:{re.escape(version)}", docker)
    assert f'"{version}"' in ci or f"'{version}'" in ci


def test_server_header_is_disabled_and_server_binds_locally():
    docker = (ROOT / "Dockerfile").read_text()
    assert "--no-server-header" in docker
    assert '"--host", "127.0.0.1"' in docker or "--host 127.0.0.1" in docker


def test_container_does_not_run_as_root():
    assert re.search(r"^USER\s+(?!root)\S+", (ROOT / "Dockerfile").read_text(), re.M)


def test_env_example_has_no_real_secrets():
    text = (ROOT / ".env.example").read_text()
    for line in text.splitlines():
        if line.startswith(("JWT_SECRET", "FIELD_ENCRYPTION_KEY", "BLIND_INDEX_KEY")):
            assert "change-me" in line


def test_ci_runs_the_security_checks_and_requires_the_database():
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text()
    for needle in ("pip-audit", "bandit", "ruff", "mypy", "lint-imports", "REQUIRE_DB"):
        assert needle in ci, f"CI is missing {needle}"
