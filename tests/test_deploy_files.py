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


def test_production_image_leaves_out_demo_and_test_files():
    ignored = {line.strip() for line in (ROOT / ".dockerignore").read_text().splitlines() if line.strip() and not line.startswith("#")}
    for needed in (".env", ".env.*", "tests", "scripts", ".git"):
        assert needed in ignored, f".dockerignore must exclude {needed}"
    assert "!.env.example" in ignored          # the template is harmless and useful; the demo settings are not
    assert not any(line.startswith("!") and "demo" in line for line in ignored)


def test_demo_settings_are_labelled_and_the_template_has_no_demo_keys():
    demo = (ROOT / "demo" / "demo.env").read_text()
    assert "Never use for real data" in demo
    template = (ROOT / ".env.example").read_text()
    for key in ("FIELD_ENCRYPTION_KEY", "BLIND_INDEX_KEY"):
        demo_value = next(line.split("=", 1)[1] for line in demo.splitlines() if line.startswith(key + "="))
        assert demo_value not in template


def test_demo_keys_and_password_exist_only_inside_the_demo_folder():
    """So that deleting demo/ removes every trace of the public keys and the shared sample password."""
    import base64
    needles = [base64.b64encode(b"k" * 32).decode(), base64.b64encode(b"b" * 32).decode(), "Sup3r-Secret-pw"]
    # scripts/, tests/ and .github/ are developer tooling (CI runs the tests with these public keys). None of it is in the image.
    skip = {"demo", "tests", "scripts", ".github", ".git", ".venv", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".import_linter_cache", "docs"}
    for path in ROOT.rglob("*"):
        if not path.is_file() or skip & set(path.relative_to(ROOT).parts) or path.suffix in {".pyc"}:
            continue
        text = path.read_text(errors="ignore")
        for n in needles:
            assert n not in text, f"{path.relative_to(ROOT)} contains a demo secret; it belongs in demo/ only"
    assert (ROOT / "demo" / "demo_data.py").exists() and (ROOT / "demo" / "demo.env").exists()
    assert not (ROOT / ".env.demo").exists() and not (ROOT / "scripts" / "demo_data.py").exists()


def test_image_runs_several_workers_and_the_pool_fits_the_database():
    """One process collapsed to a third of its single-user speed under ten users; uvicorn reads WEB_CONCURRENCY for its worker count."""
    dockerfile = (ROOT / "Dockerfile").read_text()
    assert "WEB_CONCURRENCY=" in dockerfile
    workers = int(dockerfile.split("WEB_CONCURRENCY=")[1].split()[0])
    assert workers >= 2
    from app.config import Settings
    from tests.conftest import valid_env
    assert workers * Settings.from_env(valid_env()).db_pool_max <= 100, "workers x DB_POOL_MAX must stay under Postgres max_connections (100 by default)"
