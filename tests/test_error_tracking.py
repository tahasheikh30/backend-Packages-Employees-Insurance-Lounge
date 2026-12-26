import pytest

from app.domain.error_tracking import from_browser, from_exception, page_of, scrub
from app.domain.privileges import Preset
from tests import factories as f


def test_personal_data_is_cleaned_from_a_message():
    said = scrub('Bad "Ahmed Sheikh" for taha@example.com CNIC 42101-1234567-1 phone 0300 1234567 key eyJhbGciOiJIUzI1NiJ9abcdefgh')
    for private in ("Ahmed", "taha@", "42101", "1234567", "eyJ"):
        assert private not in said


def test_a_page_address_keeps_no_ids_or_search_text():
    assert page_of("/applications/3f2b8c1e-0000-4000-8000-000000000000?q=amna#x") == "/applications/{id}"


def test_a_server_error_never_keeps_its_message():
    try:
        raise ValueError("secret value 42101-1234567-1")
    except ValueError as exc:
        event = from_exception(exc, "GET /api/me")
    assert event.message == "" and "secret" not in event.stack and event.kind == "ValueError"


def test_a_browser_stack_keeps_only_files_and_lines_and_survives_a_new_build():
    stack = "Error: hello Ahmed\n    at Ahmed (https://x.pk/assets/Claims-Ab12Cd34.js:3:14)"
    event = from_browser("TypeError", "x is undefined", stack, "/claims")
    assert event.stack == "Claims.js:3:14"
    assert from_browser("TypeError", "x is undefined", "", "/claims").fingerprint == event.fingerprint
    assert from_browser("<script>", "x", "", "/").kind == "Error"


def _boom() -> None:
    raise KeyError("42101-1234567-1")


@pytest.fixture
def root(env):
    env.app.add_api_route("/api/boom/{n}", lambda n: _boom())
    who = env.sign_in(env.staff("root", Preset.SUPER_ADMIN))
    assert env.client.patch("/api/admin/mailboxes", headers=who, json={"errors_email": "it@example.com"}).status_code == 200
    return who


def _alerts(env) -> int:
    return f.one(env.conn, "SELECT count(*) FROM notifications_outbox WHERE template='staff_error'")


def test_a_repeated_server_error_is_counted_once_emailed_once_and_reopens_after_being_fixed(env, root):
    assert env.client.get("/api/boom/1").status_code == 500
    assert env.client.get("/api/boom/2").status_code == 500
    [row] = env.client.get("/api/admin/errors", headers=root).json()
    assert (row["kind"], row["location"], row["occurrences"], row["message"]) == ("KeyError", "GET /api/boom/{n}", 2, "")
    assert "42101" not in str(row) and _alerts(env) == 1
    assert env.client.post(f"/api/admin/errors/{row['id']}/resolve", headers=root).status_code == 204
    assert env.client.get("/api/admin/errors", headers=root).json() == []
    assert len(env.client.get("/api/admin/errors?fixed=true", headers=root).json()) == 1
    env.client.get("/api/boom/3")
    assert len(env.client.get("/api/admin/errors", headers=root).json()) == 1 and _alerts(env) == 2


def test_only_signed_in_people_report_and_only_super_admins_read(env, root):
    body = {"kind": "TypeError", "message": "x is undefined for amna@example.com", "page": "/claims"}
    assert env.client.post("/api/errors", json=body).status_code == 401
    employee = env.sign_in(env.employee("amna", f.company(env.conn, "acme"), "E1"))
    assert env.client.post("/api/errors", headers=employee, json=body).status_code == 204
    group = env.sign_in(env.staff("group", Preset.GROUP_ADMIN))
    for who in (employee, group):
        assert env.client.get("/api/admin/errors", headers=who).status_code == 403
    [row] = env.client.get("/api/admin/errors", headers=root).json()
    assert row["source"] == "browser" and row["message"] == "x is undefined for [email]"


def test_one_person_cannot_fill_the_list(env, root):
    employee = env.sign_in(env.employee("amna", f.company(env.conn, "acme"), "E1"))
    for i in range(30):
        env.client.post("/api/errors", headers=employee, json={"kind": "Error", "message": "x", "page": f"/p-{'a' * i}"})
    assert f.one(env.conn, "SELECT count(*) FROM error_reports") == 20
    assert _alerts(env) == 10
