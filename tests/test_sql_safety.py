"""SQL is composed ONLY from constant fragments chosen by our own code; every value is a bound parameter.
This test fails if anyone interpolates anything else into an f-string inside a repository."""
from __future__ import annotations

import ast
from pathlib import Path

REPOS = Path(__file__).resolve().parent.parent / "app" / "repositories"

# file -> interpolations that are allowed there, with the reason each one is safe.
ALLOWED = {
    "users.py": {"_COLS", "suffix", "where", "column"},                    # constant column list; constant FOR UPDATE suffix; constant WHERE built from literals
    "base.py": {"column"},                                       # always a literal passed by repository code to scope_clause
    "employments.py": {"_LIST_COLS", "base", "clause", "suffix", "sets", "c", "' AND '.join(where)"},   # `c` comes from a fixed allow-list
    "companies.py": {"clause"},
    "audit.py": {"' AND '.join(where)"},
    "otp.py": {"_COLS", "suffix"},
    "catalogue.py": {"_PLAN", "suffix", "where", "sets", "c", "cols", "' AND '.join(where)"},   # `c` comes from a fixed allow-list
    "dependents.py": {"_COLS", "extra", "suffix", "sets", "c"},                        # `c` comes from a fixed allow-list
    "applications.py": {"_COLS", "_FROM", "clause", "suffix", "_REVIEW_COLS", "_REVIEW_FROM", "' AND '.join(where)", "base"},
    "policies.py": {"_COLS", "_FROM", "suffix", "clause", "' AND '.join(where)"},
    "securities.py": {"_DESK", "suffix"},                          # constant column and join list; constant FOR UPDATE suffix
    "claims.py": {"_COLS", "_FROM", "clause", "suffix", "' AND '.join(where)"},
    "deductions.py": {"clause"},
    "payroll.py": {"_META", "_FROM"},
    "directory_runs.py": {"_COLS"},                              # constant column list
    "dashboard.py": {"_APPLICATIONS", "_ANNUAL", "_POLICIES", "_BY_PRODUCT", "clause", "provider", "name"},   # `name` is one of two constant column expressions
    "payroll_schedule.py": {"lock", "_HR"},                        # fixed clauses
    "policy_history.py": {"_COLS", "_DETAIL_COLS", "_FROM", "_FILTERED", "' AND '.join(where)", "order", "clause", "page"},   # `order` is one of two constants, `page` is built from these
    "unit_of_work.py": {"name", "self._sp"},                     # savepoint names built from a counter
}


def interpolations(path: Path):
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.JoinedStr):
            for part in node.values:
                if isinstance(part, ast.FormattedValue):
                    yield ast.unparse(part.value), node.lineno


def test_repositories_interpolate_only_approved_constant_fragments():
    bad = []
    for f in sorted(REPOS.glob("*.py")):
        for expr, line in interpolations(f):
            if expr not in ALLOWED.get(f.name, set()):
                bad.append(f"{f.name}:{line} interpolates {expr}")
    assert not bad, bad


def test_the_one_dynamic_column_list_is_checked_against_an_allow_list():
    src = (REPOS / "employments.py").read_text()
    assert 'allowed = {"work_email", "department", "grade", "joining_date", "extra", "sf_user_id"}' in src
    assert "cols = [k for k in fields if k in allowed]" in src


def test_dynamic_column_lists_are_checked_against_allow_lists():
    for name, needle in (("catalogue.py", 'allowed = {"name", "description", "sum_insured", "terms", "is_active", "effective_from", "effective_to"}'),
                         ("dependents.py", 'allowed = {"full_name", "date_of_birth", "relation", "id_number_enc", "id_number_bidx", "id_number_last4"}')):
        src = (REPOS / name).read_text()
        assert needle in src and "cols = [k for k in fields if k in allowed]" in src, name


def test_no_repository_builds_sql_with_percent_formatting_or_format():
    for f in REPOS.glob("*.py"):
        text = f.read_text()
        assert '" % ' not in text and "' % " not in text and ".format(" not in text, f.name
