from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _gen():
    spec = importlib.util.spec_from_file_location("gen_docs", ROOT / "scripts" / "gen_docs.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_scope_matrix_doc_matches_code():
    assert (ROOT / "docs" / "SCOPE_MATRIX.md").read_text() == _gen().scope_matrix(), \
        "docs/SCOPE_MATRIX.md is stale: run python scripts/gen_docs.py"


def test_api_contract_doc_matches_code():
    assert (ROOT / "docs" / "API_CONTRACT.md").read_text() == _gen().api_contract(), \
        "docs/API_CONTRACT.md is stale: run python scripts/gen_docs.py"
