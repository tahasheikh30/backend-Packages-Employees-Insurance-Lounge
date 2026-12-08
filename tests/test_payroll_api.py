"""Payroll files: each company's own layout, and the monthly deduction export built from approved lines."""
from __future__ import annotations

import csv
import hashlib
import io
from uuid import uuid4

import pytest

from app.domain.payroll import DEFAULT_CONFIG
from tests import factories as f
from tests.env import Env
from tests.w4 import Flow


@pytest.fixture
def w(env: Env) -> Flow:
    return Flow(env)


def put_format(w: Flow, who="hr_a", company=None, fid=None, **over):
    fid = fid or uuid4()
    body = {"code": "default", "name": "Standard file", "is_active": True, "config": DEFAULT_CONFIG}
    body.update(over)
    return fid, w.client.put(f"/api/companies/{company or w.a}/payroll-formats/{fid}", headers=w.tok(who), json=body)


def export(w: Flow, fid, period=None, who="hr_a", company=None, key=None):
    return w.client.post(f"/api/companies/{company or w.a}/payroll-exports", headers=w.idem(who, key),
                         json={"period": period or w.next_period(), "format_id": str(fid)})


def ready(w: Flow, who="amna", number="A-0001"):
    """An issued policy whose first month is approved, plus a format. Returns the format id."""
    w.issued(who, number=number)
    w.client.post(f"/api/companies/{w.a}/deductions/approve", headers=w.idem("hr_a"), json={"period": w.next_period()})
    fid, r = put_format(w)
    assert r.status_code == 201
    return fid


# ================================================================ formats
def test_hr_creates_then_updates_a_format_with_a_client_chosen_id(w):
    fid, r = put_format(w)
    assert r.status_code == 201 and r.json()["id"] == str(fid) and r.json()["code"] == "default" and r.json()["config"]["columns"][0]["field"] == "employee_no"
    changed = {"delimiter": ";", "header": False, "columns": [{"field": "employee_no"}, {"field": "amount", "title": "PKR"}]}
    _, r2 = put_format(w, fid=fid, name="Semicolon file", config=changed)
    assert r2.status_code == 200 and r2.json()["name"] == "Semicolon file" and r2.json()["config"]["delimiter"] == ";"
    listed = w.client.get(f"/api/companies/{w.a}/payroll-formats", headers=w.tok("hr_a")).json()
    assert [x["id"] for x in listed] == [str(fid)] and w.count("SELECT count(*) FROM audit_log WHERE action LIKE 'payroll_format.%%'") == 2


def test_each_company_sees_and_owns_only_its_own_formats(w):
    mine, _ = put_format(w)
    theirs, _ = put_format(w, "hr_b", w.b)
    assert [x["id"] for x in w.client.get(f"/api/companies/{w.a}/payroll-formats", headers=w.tok("hr_a")).json()] == [str(mine)]
    assert [x["id"] for x in w.client.get(f"/api/companies/{w.b}/payroll-formats", headers=w.tok("hr_b")).json()] == [str(theirs)]
    _, hijack = put_format(w, "hr_a", w.a, fid=theirs, name="Hijacked")
    assert hijack.status_code == 409
    assert f.one(w.conn, "SELECT name FROM payroll_export_formats WHERE id=%s", (theirs,)) == "Standard file"
    assert put_format(w, "hr_a", w.b)[1].status_code == 403


def test_a_format_code_is_unique_within_a_company_but_not_across_companies(w):
    put_format(w, code="mis")
    assert put_format(w, code="mis")[1].status_code == 409
    assert put_format(w, "hr_b", w.b, code="mis")[1].status_code == 201


@pytest.mark.parametrize("over", [
    {"code": ""}, {"code": "x" * 121}, {"name": ""}, {"is_active": "yes"}, {"is_active": 1}, {"extra": 1},
    {"config": {}}, {"config": {"columns": [{"field": "cnic"}, {"field": "amount"}]}},
    {"config": {"delimiter": "ab", "columns": [{"field": "employee_no"}, {"field": "amount"}]}},
    {"config": {"columns": [{"field": "employee_no"}]}}, {"config": "not an object"}, {"config": None},
])
def test_a_bad_format_is_refused_and_nothing_is_stored(w, over):
    _, r = put_format(w, **over)
    assert r.status_code == 422 and w.count("SELECT count(*) FROM payroll_export_formats") == 0


def test_a_malformed_format_id_is_a_422(w):
    r = w.client.put(f"/api/companies/{w.a}/payroll-formats/not-a-uuid", headers=w.tok("hr_a"), json={"code": "x1", "name": "n", "config": DEFAULT_CONFIG})
    assert r.status_code == 422


def test_employees_and_underwriters_cannot_touch_formats(w):
    for who in ("amna", "uw_g"):
        assert put_format(w, who)[1].status_code == 403
        assert w.client.get(f"/api/companies/{w.a}/payroll-formats", headers=w.tok(who)).status_code == 403


# ================================================================ exports
def test_an_export_is_built_from_the_approved_lines_in_the_companys_format(w):
    fid = ready(w)
    r = export(w, fid)
    assert r.status_code == 201
    meta = r.json()
    assert meta["period"] == w.next_period() and meta["row_count"] == 1 and meta["total_amount"] == "4000.00" and meta["format"] == "default"
    assert meta["id"] and meta["sha256"] and meta["filename"].endswith(".csv") and meta["created_at"] and "content" not in meta
    body = w.client.get(f"/api/companies/{w.a}/payroll-exports/{meta['id']}/download", headers=w.tok("hr_a"))
    assert body.status_code == 200 and body.headers["content-type"].startswith("text/csv")
    assert "attachment" in body.headers["content-disposition"] and meta["filename"] in body.headers["content-disposition"]
    assert hashlib.sha256(body.content).hexdigest() == meta["sha256"]
    rows = list(csv.reader(io.StringIO(body.text)))
    assert rows[0] == ["Employee ID", "Employee name", "Policy number", "Product", "Period", "Amount"]
    assert rows[1] == ["A1", "Amna", "A-0001", "Motor Comprehensive (Car)", w.next_period(), "4000.00"]


def test_scheduled_lines_are_left_out_until_hr_approves_them(w):
    w.issued("amna")
    fid, _ = put_format(w)
    assert export(w, fid).status_code == 409
    assert w.count("SELECT count(*) FROM payroll_exports") == 0


def test_another_companys_lines_never_reach_the_file(w):
    w.issued("amna", number="A-0001")
    w.issued("bilal", number="B-0001")
    for who, company in (("hr_a", w.a), ("hr_b", w.b)):
        w.client.post(f"/api/companies/{company}/deductions/approve", headers=w.idem(who), json={"period": w.next_period()})
    fid, _ = put_format(w)
    meta = export(w, fid).json()
    text = w.client.get(f"/api/companies/{w.a}/payroll-exports/{meta['id']}/download", headers=w.tok("hr_a")).text
    assert "A-0001" in text and "B-0001" not in text and "Bilal" not in text and meta["row_count"] == 1


def test_export_is_idempotent_and_the_same_month_can_be_exported_again_on_purpose(w):
    fid = ready(w)
    first = export(w, fid, key="export-key-0001")
    again = export(w, fid, key="export-key-0001")
    assert first.json() == again.json() and again.headers["idempotent-replayed"] == "true" and w.count("SELECT count(*) FROM payroll_exports") == 1
    second = export(w, fid)
    assert second.status_code == 201 and second.json()["id"] != first.json()["id"] and w.count("SELECT count(*) FROM payroll_exports") == 2
    assert export(w, fid, "2031-01", key="export-key-0001").status_code == 409


def test_a_formula_in_an_employee_name_is_defused_in_the_file(w):
    fid = ready(w)
    f.run(w.conn, "UPDATE persons SET full_name='=HYPERLINK(\"http://evil\",\"x\")' WHERE id=%s", (w.person_of("amna"),))
    meta = export(w, fid).json()
    text = w.client.get(f"/api/companies/{w.a}/payroll-exports/{meta['id']}/download", headers=w.tok("hr_a")).text
    assert "'=HYPERLINK" in text and ",=HYPERLINK" not in text and '"=HYPERLINK' not in text


def test_the_file_follows_a_custom_layout(w):
    w.issued("amna", number="A-0001")
    w.client.post(f"/api/companies/{w.a}/deductions/approve", headers=w.idem("hr_a"), json={"period": w.next_period()})
    cfg = {"delimiter": "|", "header": False, "columns": [{"field": "employee_no"}, {"field": "company"}, {"field": "amount"}]}
    fid, r = put_format(w, config=cfg)
    meta = export(w, fid).json()
    assert w.client.get(f"/api/companies/{w.a}/payroll-exports/{meta['id']}/download", headers=w.tok("hr_a")).text.strip() == "A1|Alpha Mills|4000.00"


def test_an_inactive_or_foreign_or_unknown_format_cannot_be_used(w):
    fid = ready(w)
    other, _ = put_format(w, "hr_b", w.b)
    assert export(w, other).status_code == 404 and export(w, uuid4()).status_code == 404
    put_format(w, fid=fid, is_active=False)
    assert export(w, fid).status_code == 409
    assert w.count("SELECT count(*) FROM payroll_exports") == 0


@pytest.mark.parametrize("body", [{}, {"period": "2026-12"}, {"format_id": "x"}, {"period": "bad", "format_id": str(uuid4())},
                                  {"period": "2026-12", "format_id": str(uuid4()), "extra": 1}])
def test_export_input_is_validated(w, body):
    assert w.client.post(f"/api/companies/{w.a}/payroll-exports", headers=w.idem("hr_a"), json=body).status_code == 422


def test_export_needs_a_key_and_the_right_company(w):
    fid = ready(w)
    no_key = w.client.post(f"/api/companies/{w.a}/payroll-exports", headers=w.tok("hr_a"), json={"period": w.next_period(), "format_id": str(fid)})
    assert no_key.status_code == 422
    assert export(w, fid, who="hr_b", company=w.a).status_code == 403 and export(w, fid, who="hr_a", company=w.b).status_code == 403
    assert export(w, fid, who="amna").status_code == 403


def test_hr_lists_their_files_newest_first_and_nobody_elses(w):
    fid = ready(w)
    a1 = export(w, fid).json()["id"]
    w.env.clock.advance(seconds=5)
    a2 = export(w, fid).json()["id"]
    listed = w.client.get(f"/api/companies/{w.a}/payroll-exports", headers=w.tok("hr_a")).json()
    assert [x["id"] for x in listed["items"]] == [a2, a1] and listed["total"] == 2
    assert w.client.get(f"/api/companies/{w.b}/payroll-exports", headers=w.tok("hr_b")).json() == {"total": 0, "items": []}
    assert "content" not in listed["items"][0]


def test_a_file_cannot_be_downloaded_through_another_company(w):
    fid = ready(w)
    meta = export(w, fid).json()
    url = f"/api/companies/{w.b}/payroll-exports/{meta['id']}/download"
    assert w.client.get(url, headers=w.tok("hr_b")).status_code == 404            # their own company, but not their file
    assert w.client.get(f"/api/companies/{w.a}/payroll-exports/{meta['id']}/download", headers=w.tok("hr_b")).status_code == 403
    assert w.client.get(f"/api/companies/{w.a}/payroll-exports/{uuid4()}/download", headers=w.tok("hr_a")).status_code == 404
    assert w.client.get(f"/api/companies/{w.a}/payroll-exports/{meta['id']}/download", headers=w.tok("group")).status_code == 200


def test_exports_and_downloads_are_audited_without_the_content(w):
    fid = ready(w)
    meta = export(w, fid).json()
    w.client.get(f"/api/companies/{w.a}/payroll-exports/{meta['id']}/download", headers=w.tok("hr_a"))
    actions = f.one(w.conn, "SELECT array_agg(action ORDER BY id) FROM audit_log WHERE action LIKE 'payroll_export.%%' AND company_id=%s", (w.a,))
    assert actions == ["payroll_export.created", "payroll_export.downloaded"]
    assert f.one(w.conn, "SELECT count(*) FROM audit_log WHERE details::text LIKE '%%Amna%%' OR details::text LIKE '%%A-0001%%'") == 0


def test_the_stored_hash_and_row_count_match_the_stored_file(w):
    fid = ready(w)
    export(w, fid)
    ok = f.one(w.conn, "SELECT row_count=1 AND sha256 = encode(sha256(content),'hex') FROM payroll_exports")
    assert ok is True
