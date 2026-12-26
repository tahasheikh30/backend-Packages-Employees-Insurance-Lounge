"""Each company's HR is emailed its deduction file on one monthly day and time for all companies."""
from __future__ import annotations

from datetime import datetime, time, timedelta

import pytest

from app.core.notifier import SmtpNotifier
from app.domain.payroll_schedule import PKT, Schedule
from app.domain.privileges import Grant, Permission
from tests.env import Env
from tests.w4 import Flow

URL, HR_URL = "/api/admin/payroll-schedule", "/api/admin/hr-accounts"
START = datetime(2027, 3, 1, 10, 0, tzinfo=PKT)


@pytest.fixture
def w(conn) -> Flow:
    flow = Flow(Env(conn, now=START))
    flow.issued("amna", number="POL-A")
    flow.issued("bilal", number="POL-B")
    return flow


def schedule(w: Flow, who: str = "root", *, day: int = 5, at: str = "09:30", enabled: bool = True):
    return w.client.put(URL, headers=w.tok(who), json={"enabled": enabled, "day": day, "time": at})


def run(w: Flow, month: int, day: int, hour: int = 9, minute: int = 30) -> int:
    w.env.clock.advance(seconds=(datetime(2027, month, day, hour, minute, tzinfo=PKT) - w.env.clock.now()).total_seconds())
    sent = w.env.container.payroll_schedule.run_due()
    w.env.container.notifications.deliver_due()
    return sent


def files(w: Flow) -> dict[str, dict]:
    return {m[0]: m[2] for m in w.env.notifier.sent if m[1] == "payroll_file"}


def test_each_hr_gets_only_their_own_companys_file_with_what_is_not_yet_approved(w):
    assert schedule(w).status_code == 200
    assert run(w, 4, 5, 9, 29) == 0 and files(w) == {}                                  # a minute early
    assert run(w, 4, 5) == 2
    got = files(w)
    assert set(got) == {"hr-a@example.com", "hr-b@example.com"}                         # not the group or super admin
    assert got["hr-a@example.com"]["company"] == "Alpha Mills" and got["hr-a@example.com"]["month"] == "April 2027"
    for email, number, other in (("hr-a@example.com", b"POL-A", b"POL-B"), ("hr-b@example.com", b"POL-B", b"POL-A")):
        export = got[email]["export_id"]
        content = bytes(w.one("SELECT content FROM payroll_exports WHERE id=%s", (export,)))
        assert number in content and other not in content
    assert w.count("SELECT count(*) FROM deduction_lines WHERE status='approved'") == 0  # sending approves nothing


def test_a_company_is_sent_once_a_month_and_again_the_next_month(w):
    schedule(w)
    assert run(w, 4, 5) == 2 and run(w, 4, 5, 9, 45) == 0 and run(w, 4, 28) == 0
    assert run(w, 5, 5) == 2
    assert w.count("SELECT count(*) FROM payroll_sends") == 4


def test_a_company_without_an_hr_account_is_picked_up_once_it_has_one(w):
    schedule(w)
    w.one("UPDATE users SET is_active=false WHERE username='hr-b' RETURNING id")
    assert run(w, 4, 5) == 1
    w.one("UPDATE users SET is_active=true WHERE username='hr-b' RETURNING id")
    assert run(w, 4, 6) == 1 and set(files(w)) == {"hr-a@example.com", "hr-b@example.com"}


def test_switching_it_off_or_saving_after_the_time_has_passed_sends_nothing(w):
    schedule(w, enabled=False)
    assert run(w, 4, 10) == 0
    w._tokens.clear()                                                                  # the sessions have run out by now
    r = schedule(w, day=5)
    assert r.json()["next_send"] == "2027-05-05T09:30:00+05:00"
    assert run(w, 4, 11) == 0 and files(w) == {}


@pytest.mark.parametrize("body", [{"day": 0}, {"day": 29}, {"time": "25:00"}, {"enabled": "yes"}])
def test_a_wrong_schedule_is_refused(w, body):
    r = w.client.put(URL, headers=w.tok("root"), json={"enabled": True, "day": 5, "time": "09:30", **body})
    assert r.status_code == 422
    assert w.client.get(URL, headers=w.tok("root")).json() == {"enabled": False, "day": 25, "time": "09:00", "next_send": None}


def test_hr_cannot_see_or_set_the_schedule_or_the_list_of_accounts(w):
    assert schedule(w, "hr_a").status_code == 403
    assert w.client.get(URL, headers=w.tok("hr_a")).status_code == 403
    assert w.client.get(HR_URL, headers=w.tok("hr_a")).status_code == 403


def test_setting_it_needs_payroll_export_for_every_company(w):
    w.accounts["narrow"] = w.env.staff("narrow", None, grants=[Grant(Permission.INTEGRATION_MANAGE, True),
                                                               Grant(Permission.PAYROLL_EXPORT, targets=frozenset({w.a}))])
    assert schedule(w, "narrow").status_code == 403


def test_an_admin_adds_an_hr_account_for_a_company_who_then_signs_in_with_the_email(w):
    email = "new.hr@alpha.example"
    r = w.client.post("/api/admin/users", headers=w.tok("group"),
                      json={"username": email, "email": email, "preset": "company_hr", "company_ids": [str(w.a)]})
    assert r.status_code == 201, r.text
    listed = {c["name"]: [a["email"] for a in c["accounts"]] for c in w.client.get(HR_URL, headers=w.tok("group")).json()}
    assert listed["Alpha Mills"] == ["hr-a@example.com", email] and listed["Beta Packaging"] == ["hr-b@example.com"]
    password = w.env.notifier.last("welcome")[2]["password"]
    assert w.env.start_login(email, password).status_code == 200


def test_the_email_carries_the_file_as_an_attachment(monkeypatch):
    sent = []

    class Smtp:
        def __init__(self, *a, **k): ...
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def starttls(self, **k): ...
        def send_message(self, msg): sent.append(msg)

    monkeypatch.setattr("smtplib.SMTP", Smtp)
    SmtpNotifier("h", 25, "", "", "from@x.pk", payroll_file=lambda company, export: b"Employee ID,Amount\r\nA1,10.00\r\n").send(
        "hr@x.pk", "payroll_file", {"company_id": "c", "export_id": "e", "filename": "d.csv", "company": "Alpha", "month": "April 2027", "rows": 1})
    [attached] = list(sent[0].iter_attachments())
    assert attached.get_filename() == "d.csv" and b"A1,10.00" in attached.get_payload(decode=True)
    assert "A1" not in sent[0].get_body().get_content()                                # nobody's details in the body


def test_the_next_send_rolls_over_into_the_following_year():
    s = Schedule(True, 28, time(9), datetime(2026, 12, 1, tzinfo=PKT))
    after = datetime(2026, 12, 28, 9, tzinfo=PKT) + timedelta(seconds=1)
    assert s.next_send(after) == datetime(2027, 1, 28, 9, tzinfo=PKT)
