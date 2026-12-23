"""Delete the whole demo/ folder before going live.

A year of sample activity, so the staff dashboard, the policy search and the payroll pages have something to show: colleagues in both
companies, the plans they bought, their payroll deductions, a few claims and account requests. Every run builds the same history,
counted back from the day it is loaded. It is added once; a database that already has it is left alone."""
from __future__ import annotations

import json
import random
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Any

from app.domain.claim import claim_forms
from app.domain.deduction import add_months, first_deduction_period, schedule
from app.domain.money import Money
from tests import factories as f

FIRST = ("Ayesha", "Hamza", "Fatima", "Usman", "Zainab", "Ali", "Maryam", "Hassan", "Khadija", "Omar", "Noor", "Saad", "Iqra", "Faisal",
         "Rabia", "Junaid", "Sadia", "Tariq", "Mehwish", "Kamran", "Aliya", "Nadeem", "Huma", "Shahid")
LAST = ("Siddiqui", "Malik", "Qureshi", "Raza", "Baig", "Chaudhry", "Mirza", "Abbasi", "Farooqi", "Javed", "Rehman")
DEPARTMENTS = ("Production", "Sales", "Finance", "Engineering", "Supply Chain", "Human Resources")
PEOPLE = {"pkg-ltd": 34, "pkg-lanka": 14}
FIRST_NUMBER = 1101
YEARLY_PRICE = {"vehicle": (42_000, 165_000), "property": (6_000, 24_000), "travel": (4_500, 21_000), "health": (18_000, 72_000),
                "life": (9_000, 38_000), "device": (3_500, 12_000)}
SHARE = {"vehicle": 4, "health": 4, "device": 5, "travel": 2, "life": 3}        # how often each kind of cover is bought
CLAIM_ENDINGS = ("settled", "settled", "settled", "rejected")
NOTES = {"rejected": "Outside the age this plan accepts.", "info_requested": "Please send a clearer copy of the registration."}
REASONS = ("Sold the car.", "Now covered by my spouse's employer.", "Bought the wrong plan.")


class DemoHistory:
    def __init__(self, conn: Any, today: date) -> None:
        self.conn, self.today = conn, today
        self.pick = random.Random(20261)  # noqa: S311 - sample data, the same on every run
        self.policies = 0

    def load(self) -> None:
        found = f.rows(self.conn, "SELECT pl.id, pr.provider_id, pr.category, pr.code FROM plans pl "
                                       "JOIN products pr ON pr.id=pl.product_id WHERE pl.is_active ORDER BY pr.code, pl.code")
        self.plans: dict[str, list[Any]] = {}
        for plan in found:
            self.plans.setdefault(plan[3], []).append(plan)
        self.products = list(self.plans)
        exists = f.one(self.conn, "SELECT count(*) FROM employments WHERE employee_no=%s", (f"E{FIRST_NUMBER}",))
        if exists or not self.plans:
            return
        self.reviewer = f.one(self.conn, "SELECT id FROM users WHERE username='root'")
        staff = [person for code, count in PEOPLE.items() for person in self._colleagues(code, count)]
        for company, employment in staff:
            for _ in range(self.pick.choice((0, 1, 1, 2, 3))):
                self._purchase(company, employment, days_ago=self.pick.randint(20, 420))
        for status in ("submitted", "submitted", "submitted", "in_review", "in_review", "info_requested", "approved", "rejected"):
            company, employment = self.pick.choice(staff)
            self._request(company, employment, self.today - timedelta(days=self.pick.randint(1, 9)), status)
        desk = ("submitted", "submitted", "in_progress", "opened", "opened", "opened", "opened", "opened", "opened")
        for i, ((company, employment), status) in enumerate(zip(self.pick.sample(staff, len(desk)), desk, strict=True)):
            self._account_request(company, employment, status, days_ago=2 + 3 * i * i)

    # ------------------------------------------------------------------ people
    def _colleagues(self, code: str, count: int) -> list[tuple[Any, Any]]:
        company = f.one(self.conn, "SELECT id FROM companies WHERE code=%s", (code,))
        base = FIRST_NUMBER if code == "pkg-ltd" else FIRST_NUMBER + 1000
        out = []
        for i in range(count):
            number = base + i
            person = f.person(self.conn, f"{FIRST[number % len(FIRST)]} {LAST[number % len(LAST)]}", cnic=f"42101-9{number:06d}-1")
            f.run(self.conn, "UPDATE persons SET date_of_birth=%s, mobile='0300-0000000' WHERE id=%s",
                  (date(1968 + number % 30, 1 + number % 12, 1 + number % 28), person))
            employment = f.employment(self.conn, company, person, f"E{number}")
            f.run(self.conn, "UPDATE employments SET department=%s, grade=%s, work_email=%s WHERE id=%s",
                  (DEPARTMENTS[self.pick.randrange(len(DEPARTMENTS))], f"M{1 + number % 5}", f"e{number}@example.com", employment))
            out.append((company, employment))
        return out

    def _at(self, day: date) -> datetime:
        return datetime.combine(day, time(self.pick.randint(5, 11), self.pick.randint(0, 59)), UTC)

    # ------------------------------------------------------------------ requests and policies
    def _request(self, company: Any, employment: Any, day: date, status: str) -> tuple[Any, Any, Decimal, str, str]:
        product = self.pick.choices(self.products, [SHARE.get(self.plans[p][0][2], 1) for p in self.products])[0]
        plan = self.pick.choice(self.plans[product])
        low, high = YEARLY_PRICE.get(plan[2], (5_000, 30_000))
        gross = Decimal(self.pick.randrange(low, high, 500))
        net = (gross * Decimal("0.85")).quantize(Decimal("0.01"))
        period = "trip" if plan[2] == "travel" else "year"
        frequency = "annual" if period == "trip" else self.pick.choice(("monthly", "monthly", "quarterly"))
        decided = status in ("approved", "issued", "rejected")
        request = f.one(
            self.conn,
            "INSERT INTO applications (company_id, employment_id, plan_id, status, details, premium_gross, discount_percent, premium_net, "
            "premium_period, frequency, submitted_at, reviewed_by, reviewed_at, review_note, created_at, updated_at) "
            "VALUES (%s,%s,%s,%s,%s,%s,15,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id",
            (company, employment, plan[0], status, json.dumps({"inputs": {}, "lines": []}), gross, net, period, frequency, self._at(day),
             self.reviewer if decided else None, self._at(day + timedelta(days=1)) if decided else None,
             NOTES.get(status),
             self._at(day), self._at(day)))
        f.run(self.conn, "INSERT INTO application_members (company_id, application_id) VALUES (%s,%s)", (company, request))
        f.run(self.conn, "INSERT INTO deduction_consents (company_id, employment_id, application_id, text_version, instalments, "
                         "consented_at) VALUES (%s,%s,%s,'2026-12-v1',1,%s)", (company, employment, request, self._at(day)))
        if status == "approved":
            f.policy(self.conn, company, employment, request, plan[0], plan[1])
            f.run(self.conn, "UPDATE policies SET premium_net=%s WHERE application_id=%s", (net, request))
        return request, plan, net, period, frequency

    def _purchase(self, company: Any, employment: Any, *, days_ago: int) -> None:
        asked = self.today - timedelta(days=days_ago)
        issued = asked + timedelta(days=self.pick.randint(1, 8))
        request, plan, net, period, frequency = self._request(company, employment, asked, "issued")
        end = issued + timedelta(days=20 if period == "trip" else 364)
        self.policies += 1
        prefix = "".join(word[0] for word in plan[3].split("-")).upper()
        policy = f.policy(self.conn, company, employment, request, plan[0], plan[1], number=f"{prefix}-{issued.year}-{self.policies:05d}")
        f.run(self.conn, "UPDATE policies SET premium_net=%s, start_date=%s, end_date=%s, issued_at=%s, issued_by=%s, created_at=%s, "
                         "status=%s WHERE id=%s",
              (net, issued, end, self._at(issued), self.reviewer, self._at(issued), "active" if end >= self.today else "expired", policy))
        self._deductions(company, employment, policy, period, frequency, net, issued)
        fate = self.pick.random()
        kinds = sorted(claim_forms(plan[3]))                   # none for term life: its only claim is made by the nominee
        if fate < 0.22 and kinds:
            self._claim(company, employment, policy, plan[1], self.pick.choice(kinds), issued)
        elif fate < 0.30 and end > self.today and days_ago > 60:
            self._cancellation(policy, issued, done=fate < 0.27)

    def _deductions(self, company: Any, employment: Any, policy: Any, period: str, frequency: str, net: Decimal, issued: date) -> None:
        this_month = self.today.replace(day=1)
        for item in schedule(period, frequency, Money(net), first_deduction_period(issued)):
            if item.period < this_month:
                status = "failed" if self.pick.random() < 0.02 else "deducted"
            elif item.period == this_month and self.pick.random() < 0.4:
                status = "approved"
            else:
                status = "scheduled"
            taken = self._at(add_months(item.period, 1) - timedelta(days=2))
            seen = status != "scheduled"
            f.run(self.conn, "INSERT INTO deduction_lines (company_id, employment_id, policy_id, period, amount, status, "
                             "approved_by, approved_at, deducted_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                  (company, employment, policy, item.period, item.amount.amount, status, self.reviewer if seen else None,
                   self._at(item.period) if seen else None, taken if status == "deducted" else None))

    def _cancellation(self, policy: Any, issued: date, *, done: bool) -> None:
        asked = self.today - timedelta(days=self.pick.randint(2, 12))
        f.run(self.conn, "UPDATE policies SET cancellation_requested_at=%s, cancellation_reason=%s WHERE id=%s",
              (self._at(asked), self.pick.choice(REASONS), policy))
        if done:
            f.run(self.conn, "UPDATE policies SET status='cancelled', cancelled_at=%s, cancelled_by=%s, cancel_effective_date=%s, "
                             "cancel_basis='pro_rata', cancel_earned=0, cancel_refund=0, cancel_shortfall=0 WHERE id=%s",
                  (self._at(asked + timedelta(days=1)), self.reviewer, max(asked, issued), policy))
            f.run(self.conn, "UPDATE deduction_lines SET status='cancelled' WHERE policy_id=%s AND status='scheduled'", (policy,))

    # ------------------------------------------------------------------ claims and the Securities desk
    def _claim(self, company: Any, employment: Any, policy: Any, provider: Any, kind: str, issued: date) -> None:
        happened = min(issued + timedelta(days=self.pick.randint(10, 200)), self.today - timedelta(days=2))
        reported = max(happened, issued) + timedelta(days=1)
        old = (self.today - reported).days > 30
        status = self.pick.choice(CLAIM_ENDINGS if old else ("intimated", "documents_requested", "under_review", "approved"))
        asked = Decimal(self.pick.randrange(8_000, 180_000, 1_000))
        agreed = asked * Decimal("0.9") if status in ("approved", "settled") else None
        closed = self._at(min(reported + timedelta(days=self.pick.randint(5, 24)), self.today - timedelta(days=1)))
        settled = status == "settled"
        f.run(self.conn,
              "INSERT INTO claims (company_id, employment_id, policy_id, reference, claim_type, incident_date, description, "
              "status, routed_provider_id, amount_claimed, approved_amount, settled_amount, decided_at, settled_at, "
              "review_note, created_at, updated_at) VALUES (%s,%s,%s,%s,%s,%s,'Sample claim',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
              (company, employment, policy, f"CLM-{reported.year}-D{self.policies:05d}", kind, happened, status, provider, asked, agreed,
               agreed if settled else None, closed if agreed or status == "rejected" else None, closed if settled else None,
               "Not covered by this plan." if status == "rejected" else None, self._at(reported), self._at(reported)))

    def _account_request(self, company: Any, employment: Any, status: str, *, days_ago: int) -> None:
        at = self._at(self.today - timedelta(days=days_ago))
        f.run(self.conn, "INSERT INTO securities_requests (company_id, employment_id, status, created_at, updated_at) "
                         "VALUES (%s,%s,%s,%s,%s)", (company, employment, status, at, at))
