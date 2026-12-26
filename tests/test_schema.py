"""Schema rules, checked against the real migrated database."""
from __future__ import annotations

import psycopg2
import pytest

from tests import factories as f
from tests.conftest import as_owner
from tests.helpers import db_error

# Every table must be classified. A new table fails this test until someone decides which kind it is.
TENANT = {  # carry company_id NOT NULL
    "employments", "employee_upload_batches", "applications", "application_members",
    "policies", "policy_reminders", "deduction_consents", "deduction_lines", "payroll_export_formats", "payroll_exports",
    "claims", "claim_documents", "application_documents", "securities_requests", "securities_documents",
}
GLOBAL = {  # identity, catalogue and system data, not owned by one company
    "companies", "persons", "dependents", "users", "otp_challenges", "providers", "system_settings", "sign_in_code_rules", "payroll_schedule", "payroll_sends", "user_privileges", "user_privilege_targets",
    "products", "plans", "plan_rates", "product_discounts", "product_categories", "product_icons", "idempotency_keys", "notifications_outbox",
    "audit_log", "error_reports", "job_runs", "alembic_version", "sso_requests", "sso_codes", "directory_sync_runs",
}


def rows(conn, sql, params=None):
    with conn.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchall()


def test_every_table_is_classified(conn, db_url):
    tables = {r[0] for r in rows(conn, "SELECT table_name FROM information_schema.tables WHERE table_schema='public'")}
    assert tables == TENANT | GLOBAL, f"unclassified: {tables - TENANT - GLOBAL}; missing: {(TENANT | GLOBAL) - tables}"


def test_tenant_tables_have_company_id_not_null_with_fk(conn):
    as_owner(conn)
    for table in TENANT:
        col = rows(conn, "SELECT is_nullable FROM information_schema.columns WHERE table_name=%s AND column_name='company_id'", (table,))
        assert col and col[0][0] == "NO", f"{table}.company_id missing or nullable"
        fk = rows(conn, """SELECT 1 FROM information_schema.table_constraints tc
            JOIN information_schema.key_column_usage k ON k.constraint_name=tc.constraint_name
            JOIN information_schema.constraint_column_usage c ON c.constraint_name=tc.constraint_name
            WHERE tc.constraint_type='FOREIGN KEY' AND tc.table_name=%s AND k.column_name='company_id' AND c.table_name='companies'""", (table,))
        assert fk, f"{table}.company_id has no foreign key to companies"


def test_tenant_tables_have_an_index_starting_with_company_id(conn):
    for table in TENANT:
        idx = rows(conn, """SELECT i.relname FROM pg_class t JOIN pg_index x ON t.oid=x.indrelid
            JOIN pg_class i ON i.oid=x.indexrelid JOIN pg_attribute a ON a.attrelid=t.oid AND a.attnum=x.indkey[0]
            WHERE t.relname=%s AND a.attname='company_id'""", (table,))
        assert idx, f"{table} has no index starting with company_id"


def test_no_sensitive_identifier_is_stored_as_text(conn):
    """CNIC, B-form and IBAN values may only exist encrypted (bytea), as a blind index, or as last four digits."""
    cols = rows(conn, """SELECT table_name, column_name, data_type FROM information_schema.columns
        WHERE table_schema='public' AND (column_name ILIKE '%cnic%' OR column_name ILIKE '%iban%' OR column_name ILIKE '%id_number%')""")
    assert cols
    for table, name, dtype in cols:
        if name.endswith("_last4"):
            assert dtype == "character", (table, name)
        else:
            assert name.endswith(("_enc", "_bidx")) and dtype == "bytea", f"{table}.{name} is {dtype}"


def test_money_columns_are_numeric_never_float(conn):
    bad = rows(conn, """SELECT table_name, column_name, data_type FROM information_schema.columns
        WHERE table_schema='public' AND data_type IN ('real','double precision','money')""")
    assert not bad, bad


def test_all_timestamps_are_timezone_aware(conn):
    bad = rows(conn, "SELECT table_name, column_name FROM information_schema.columns WHERE table_schema='public' AND data_type='timestamp without time zone'")
    assert not bad, bad


# ---------------------------------------------------------------- constraints
def test_cnic_is_unique_per_person(conn):
    p = f.person(conn, "Dup One", "42101-1111111-1")
    assert p
    with db_error(conn, psycopg2.errors.UniqueViolation):
        f.person(conn, "Dup Two", "4210111111111")   # same CNIC, different formatting


def test_person_can_work_in_two_companies_but_only_once_per_company(conn, world):
    pe = world.a.person_id
    f.employment(conn, world.b.company_id, pe, "X-900")           # second company: allowed
    with db_error(conn, psycopg2.errors.UniqueViolation):
        f.employment(conn, world.a.company_id, pe, "X-901")       # second ACTIVE one in company A


def test_returning_employee_keeps_history(conn, world):
    run = f.run
    run(conn, "UPDATE employments SET status='inactive', leaving_date='2024-01-01' WHERE id=%s", (world.a.employment_id,))
    new = f.employment(conn, world.a.company_id, world.a.person_id, "A-REHIRE")
    assert new != world.a.employment_id


def test_employee_numbers_are_unique_per_company_not_globally(conn, world):
    p = f.person(conn, "Same Number")
    f.employment(conn, world.b.company_id, p, "Alpha-001")        # same number as company A's, other company
    q = f.person(conn, "Same Number Again")
    with db_error(conn, psycopg2.errors.UniqueViolation):
        f.employment(conn, world.a.company_id, q, "Alpha-001")


def test_employee_role_requires_a_person(conn):
    with db_error(conn, psycopg2.errors.CheckViolation):
        f.user(conn, "orphan", "employee", None)


@pytest.mark.parametrize("kind", ["admin", "hod", "super_admin", ""])
def test_unknown_account_kinds_are_refused(conn, kind):
    with db_error(conn, psycopg2.errors.CheckViolation):
        f.run(conn, "INSERT INTO users (username, email, kind, password_hash) VALUES ('badkind','badkind@example.com',%s,'x')", (kind,))


def test_a_privilege_names_exactly_one_company_or_provider(conn, world):
    uid = f.user(conn, "one.target", "company_hr", companies=(world.a.company_id,))
    with db_error(conn, psycopg2.errors.CheckViolation):
        f.run(conn, "INSERT INTO user_privilege_targets (user_id, permission) VALUES (%s,'employment.read')", (uid,))


def test_usernames_and_emails_are_case_insensitively_unique(conn):
    f.user(conn, "Ayesha", "group_admin")
    with db_error(conn, psycopg2.errors.UniqueViolation):
        f.user(conn, "AYESHA", "group_admin")


@pytest.mark.parametrize("pct", ["-0.01", "100.01", "250"])
def test_discount_percentage_must_be_between_0_and_100(conn, world, pct):
    with db_error(conn, psycopg2.errors.CheckViolation):
        f.run(conn, "INSERT INTO product_discounts (product_id, percent, effective_from) VALUES (%s,%s,'2026-01-01')", (world.product_id, pct))


def test_one_discount_per_product_per_effective_date(conn, world):
    f.run(conn, "INSERT INTO product_discounts (product_id, percent, effective_from) VALUES (%s,15,'2026-01-01')", (world.product_id,))
    with db_error(conn, psycopg2.errors.UniqueViolation):
        f.run(conn, "INSERT INTO product_discounts (product_id, percent, effective_from) VALUES (%s,20,'2026-01-01')", (world.product_id,))


def test_net_premium_cannot_exceed_gross(conn, world):
    with db_error(conn, psycopg2.errors.CheckViolation):
        f.application(conn, world.a.company_id, world.a.employment_id, world.plan_id, gross="100", net="120")


def test_negative_premiums_are_refused(conn, world):
    with db_error(conn, psycopg2.errors.CheckViolation):
        f.application(conn, world.a.company_id, world.a.employment_id, world.plan_id, gross="-5", net="-5")


@pytest.mark.parametrize("status", ["done", "ISSUED", "", "pending"])
def test_unknown_application_statuses_are_refused(conn, world, status):
    with db_error(conn, psycopg2.errors.CheckViolation):
        f.application(conn, world.a.company_id, world.a.employment_id, world.plan_id, status=status)


def test_policy_number_is_required_once_active(conn, world):
    ap = f.application(conn, world.a.company_id, world.a.employment_id, world.plan_id)
    with db_error(conn, psycopg2.errors.CheckViolation):
        f.run(conn, "INSERT INTO policies (company_id, employment_id, application_id, plan_id, provider_id, status, premium_net)"
                    " VALUES (%s,%s,%s,%s,%s,'active',100)",
              (world.a.company_id, world.a.employment_id, ap, world.plan_id, world.provider_id))


def test_policy_number_is_unique_per_provider(conn, world):
    ap = f.application(conn, world.a.company_id, world.a.employment_id, world.plan_id)
    with db_error(conn, psycopg2.errors.UniqueViolation):
        f.policy(conn, world.a.company_id, world.a.employment_id, ap, world.plan_id, world.provider_id, number="POL-Alpha-1")


def test_a_pending_policy_may_have_no_number_yet(conn, world):
    ap = f.application(conn, world.a.company_id, world.a.employment_id, world.plan_id)
    assert f.policy(conn, world.a.company_id, world.a.employment_id, ap, world.plan_id, world.provider_id, number=None)


def test_one_policy_per_application(conn, world):
    with db_error(conn, psycopg2.errors.UniqueViolation):
        f.policy(conn, world.a.company_id, world.a.employment_id, world.a.application_id, world.plan_id, world.provider_id, "POL-X")


def test_deduction_period_must_be_the_first_of_a_month_and_unique(conn, world):
    s = world.a
    ins = ("INSERT INTO deduction_lines (company_id, employment_id, policy_id, period, amount) VALUES (%s,%s,%s,%s,500)")
    f.run(conn, ins, (s.company_id, s.employment_id, s.policy_id, "2026-12-01"))
    with db_error(conn, psycopg2.errors.UniqueViolation):
        f.run(conn, ins, (s.company_id, s.employment_id, s.policy_id, "2026-12-01"))
    with db_error(conn, psycopg2.errors.CheckViolation):
        f.run(conn, ins, (s.company_id, s.employment_id, s.policy_id, "2026-12-15"))


def test_deduction_amount_must_be_positive(conn, world):
    s = world.a
    with db_error(conn, psycopg2.errors.CheckViolation):
        f.run(conn, "INSERT INTO deduction_lines (company_id, employment_id, policy_id, period, amount) VALUES (%s,%s,%s,'2026-12-01',0)",
              (s.company_id, s.employment_id, s.policy_id))


def test_approved_deduction_needs_an_approver(conn, world):
    s = world.a
    with db_error(conn, psycopg2.errors.CheckViolation):
        f.run(conn, "INSERT INTO deduction_lines (company_id, employment_id, policy_id, period, amount, status) VALUES (%s,%s,%s,'2026-12-01',500,'approved')",
              (s.company_id, s.employment_id, s.policy_id))


def test_instalments_are_between_1_and_12(conn, world):
    s = world.a
    for n in (0, 13):
        with db_error(conn, psycopg2.errors.CheckViolation):
            f.run(conn, "INSERT INTO deduction_consents (company_id, employment_id, application_id, text_version, instalments) VALUES (%s,%s,%s,'v1',%s)",
                  (s.company_id, s.employment_id, s.application_id, n))


@pytest.mark.parametrize("mime,size", [("application/zip", 100), ("text/html", 100), ("application/pdf", 0), ("application/pdf", 10485761)])
def test_claim_documents_are_limited_by_type_and_size(conn, world, mime, size):
    s = world.a
    cl = f.one(conn, "INSERT INTO claims (company_id, employment_id, policy_id, reference, claim_type, incident_date, routed_provider_id)"
                     " VALUES (%s,%s,%s,'CLM-1','Accident','2026-11-01',%s) RETURNING id", (s.company_id, s.employment_id, s.policy_id, world.provider_id))
    with db_error(conn, psycopg2.errors.CheckViolation):
        f.run(conn, "INSERT INTO claim_documents (company_id, claim_id, filename, mime_type, size_bytes, sha256, content, uploaded_by)"
                    " VALUES (%s,%s,'a.bin',%s,%s,%s,'\\x00',%s)", (s.company_id, cl, mime, size, "0" * 64, s.employee_user))


def test_idempotency_key_is_unique_per_user(conn, world):
    q = "INSERT INTO idempotency_keys (user_id, key, request_hash) VALUES (%s,%s,%s)"
    f.run(conn, q, (world.a.employee_user, "key-12345678", "0" * 64))
    f.run(conn, q, (world.b.employee_user, "key-12345678", "0" * 64))       # same key, other user: fine
    with db_error(conn, psycopg2.errors.UniqueViolation):
        f.run(conn, q, (world.a.employee_user, "key-12345678", "1" * 64))


def test_idempotency_key_length_is_bounded(conn, world):
    for key in ("short", "k" * 129):
        with db_error(conn, psycopg2.errors.CheckViolation):
            f.run(conn, "INSERT INTO idempotency_keys (user_id, key, request_hash) VALUES (%s,%s,%s)", (world.a.employee_user, key, "0" * 64))


def test_otp_attempt_limits_are_bounded(conn, world):
    for mx in (0, 11):
        with db_error(conn, psycopg2.errors.CheckViolation):
            f.run(conn, "INSERT INTO otp_challenges (user_id, purpose, code_hash, expires_at, max_attempts) VALUES (%s,'login','h', now(), %s)",
                  (world.a.employee_user, mx))


def test_otp_purpose_is_restricted(conn, world):
    with db_error(conn, psycopg2.errors.CheckViolation):
        f.run(conn, "INSERT INTO otp_challenges (user_id, purpose, code_hash, expires_at) VALUES (%s,'anything','h', now())", (world.a.employee_user,))


def test_dependents_may_only_be_spouse_child_or_parent(conn, world):
    f.run(conn, "INSERT INTO dependents (person_id, relation, full_name, date_of_birth) VALUES (%s,'parent','Pa','1960-01-01')", (world.a.person_id,))
    with db_error(conn, psycopg2.errors.CheckViolation):
        f.run(conn, "INSERT INTO dependents (person_id, relation, full_name, date_of_birth) VALUES (%s,'friend','Fr','1990-01-01')", (world.a.person_id,))


# ---------------------------------------------------------------- revision 0003
@pytest.mark.parametrize("strategy", ["magic", "", "Vehicle_Value"])
def test_unknown_pricing_strategies_are_refused(conn, world, strategy):
    with db_error(conn, psycopg2.errors.CheckViolation):
        f.run(conn, "INSERT INTO products (provider_id, code, name, category, pricing_strategy) VALUES (%s,'x','X','vehicle',%s)", (world.provider_id, strategy))


@pytest.mark.parametrize("period", ["week", "", "Year"])
def test_unknown_premium_periods_are_refused(conn, world, period):
    with db_error(conn, psycopg2.errors.CheckViolation):
        f.run(conn, "UPDATE applications SET premium_period=%s WHERE id=%s", (period, world.a.application_id))


def test_new_columns_have_safe_defaults(conn, world):
    assert f.one(conn, "SELECT premium_period FROM applications WHERE id=%s", (world.a.application_id,)) == "year"
    assert f.one(conn, "SELECT pricing_strategy FROM products WHERE id=%s", (world.product_id,)) == "criteria_fixed"
