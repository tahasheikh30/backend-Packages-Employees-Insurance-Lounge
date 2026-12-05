"""Cross-company isolation at the database level: a child row can never point at a parent that
belongs to another company, even if application code forgets to check."""
from __future__ import annotations

import psycopg2

from tests import factories as f
from tests.helpers import db_error

FK = psycopg2.errors.ForeignKeyViolation


def test_application_cannot_use_another_companys_employment(conn, world):
    with db_error(conn, FK):
        f.application(conn, world.b.company_id, world.a.employment_id, world.plan_id)


def test_policy_cannot_mix_companies(conn, world):
    ap = f.application(conn, world.a.company_id, world.a.employment_id, world.plan_id)
    with db_error(conn, FK):
        f.policy(conn, world.b.company_id, world.a.employment_id, ap, world.plan_id, world.provider_id, "X-1")
    with db_error(conn, FK):  # right employment, wrong company on the application link
        f.policy(conn, world.b.company_id, world.b.employment_id, ap, world.plan_id, world.provider_id, "X-2")


def test_deduction_line_cannot_mix_companies(conn, world):
    with db_error(conn, FK):
        f.run(conn, "INSERT INTO deduction_lines (company_id, employment_id, policy_id, period, amount) VALUES (%s,%s,%s,'2026-12-01',100)",
              (world.b.company_id, world.b.employment_id, world.a.policy_id))


def test_consent_cannot_mix_companies(conn, world):
    with db_error(conn, FK):
        f.run(conn, "INSERT INTO deduction_consents (company_id, employment_id, application_id, text_version, instalments) VALUES (%s,%s,%s,'v1',3)",
              (world.b.company_id, world.b.employment_id, world.a.application_id))


def test_claim_cannot_mix_companies(conn, world):
    with db_error(conn, FK):
        f.run(conn, "INSERT INTO claims (company_id, employment_id, policy_id, reference, claim_type, incident_date, routed_provider_id)"
                    " VALUES (%s,%s,%s,'CLM-X','Accident','2026-11-01',%s)",
              (world.b.company_id, world.b.employment_id, world.a.policy_id, world.provider_id))


def test_claim_document_cannot_attach_to_another_companys_claim(conn, world):
    cl = f.one(conn, "INSERT INTO claims (company_id, employment_id, policy_id, reference, claim_type, incident_date, routed_provider_id)"
                     " VALUES (%s,%s,%s,'CLM-A','Accident','2026-11-01',%s) RETURNING id",
               (world.a.company_id, world.a.employment_id, world.a.policy_id, world.provider_id))
    with db_error(conn, FK):
        f.run(conn, "INSERT INTO claim_documents (company_id, claim_id, filename, mime_type, size_bytes, sha256, content, uploaded_by)"
                    " VALUES (%s,%s,'a.pdf','application/pdf',10,%s,'\\x00',%s)",
              (world.b.company_id, cl, "0" * 64, world.b.employee_user))


def test_payroll_export_must_use_a_format_of_the_same_company(conn, world):
    fmt_a = f.one(conn, "INSERT INTO payroll_export_formats (company_id, code, name) VALUES (%s,'std','Standard') RETURNING id", (world.a.company_id,))
    with db_error(conn, FK):
        f.run(conn, "INSERT INTO payroll_exports (company_id, format_id, period, generated_by, row_count, total_amount, content, sha256)"
                    " VALUES (%s,%s,'2026-12-01',%s,0,0,'\\x00',%s)", (world.b.company_id, fmt_a, world.b.hr_user, "0" * 64))


def test_securities_request_cannot_mix_companies(conn, world):
    with db_error(conn, FK):
        f.run(conn, "INSERT INTO securities_requests (company_id, employment_id, iban_enc, iban_last4, nominee_name, nominee_relation, experience, risk_comfort)"
                    " VALUES (%s,%s,'\\x00','1234','N','Spouse','new','cautious')", (world.b.company_id, world.a.employment_id))


def test_application_member_cannot_mix_companies(conn, world):
    with db_error(conn, FK):
        f.run(conn, "INSERT INTO application_members (company_id, application_id) VALUES (%s,%s)", (world.b.company_id, world.a.application_id))


def test_same_company_children_are_accepted(conn, world):
    """The positive case, so the negative tests above are known to fail for the right reason."""
    s = world.a
    f.run(conn, "INSERT INTO deduction_lines (company_id, employment_id, policy_id, period, amount) VALUES (%s,%s,%s,'2026-12-01',100)",
          (s.company_id, s.employment_id, s.policy_id))
    f.run(conn, "INSERT INTO application_members (company_id, application_id) VALUES (%s,%s)", (s.company_id, s.application_id))
    f.run(conn, "INSERT INTO securities_requests (company_id, employment_id, iban_enc, iban_last4, nominee_name, nominee_relation, experience, risk_comfort)"
                " VALUES (%s,%s,'\\x00','1234','N','Spouse','new','cautious')", (s.company_id, s.employment_id))


def test_world_fixture_keeps_the_two_companies_apart(conn, world):
    def count(company):
        return f.one(conn, "SELECT count(*) FROM employments WHERE company_id=%s", (company,))
    assert count(world.a.company_id) == 1 and count(world.b.company_id) == 1
    assert f.one(conn, "SELECT count(*) FROM applications WHERE company_id=%s", (world.a.company_id,)) == 1
