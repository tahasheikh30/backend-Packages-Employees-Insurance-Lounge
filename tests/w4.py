"""A two-company, two-provider world for the week 4 tests, with helpers that walk an application through
review, consent and issue, so each test only spells out what it is about."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any
from uuid import UUID

from app.domain.deduction import CONSENT_TEXT_VERSION
from app.domain.privileges import Preset
from tests import factories as f
from tests.env import Account, Env

MOTOR = {"plan": ("motor", "comprehensive"), "inputs": {"vehicle_value": "3200000", "tracker": True}, "frequency": "monthly"}
NOMINEE = {"beneficiary_name": "Sana Raza", "beneficiary_relationship": "Spouse", "beneficiary_cnic": "42101-5550001-3"}
TERM = {"plan": ("term-life", "cover-250k"), "inputs": NOMINEE, "frequency": "monthly"}


class Flow:
    def __init__(self, env: Env) -> None:
        env.seed()
        self.env, self.conn, self.client = env, env.conn, env.client
        self.a, self.b = f.company(env.conn, "alpha", "Alpha Mills"), f.company(env.conn, "beta", "Beta Packaging")
        self.accounts: dict[str, Account] = {
            "amna": env.employee("amna", self.a, "A1", age=35),
            "carla": env.employee("carla", self.a, "A2", age=40),
            "bilal": env.employee("bilal", self.b, "B1", age=35),
            "hr_a": env.staff("hr-a", Preset.COMPANY_HR, companies=(self.a,)),
            "hr_b": env.staff("hr-b", Preset.COMPANY_HR, companies=(self.b,)),
            "group": env.staff("group", Preset.GROUP_ADMIN),
            "root": env.staff("root", Preset.SUPER_ADMIN),
        }
        self.general = f.one(env.conn, "SELECT id FROM providers WHERE code='igi-general'")
        self.life = f.one(env.conn, "SELECT id FROM providers WHERE code='igi-life'")
        self.accounts["uw_g"] = env.staff("uw-general", Preset.UNDERWRITER, providers=(self.general,))
        self.accounts["uw_l"] = env.staff("uw-life", Preset.UNDERWRITER, providers=(self.life,))
        self.accounts["desk"] = env.staff("sec-desk", Preset.SECURITIES_DESK)
        self._tokens: dict[str, dict[str, str]] = {}
        self._n = 0

    # ---------------------------------------------------------------- basics
    def tok(self, who: str) -> dict[str, str]:
        if who not in self._tokens:
            self._tokens[who] = self.env.sign_in(self.accounts[who])
        return self._tokens[who]

    def key(self) -> str:
        self._n += 1
        return f"w4-key-{self._n:06d}"

    def idem(self, who: str, key: str | None = None) -> dict[str, str]:
        return {**self.tok(who), "Idempotency-Key": key or self.key()}

    @property
    def today(self) -> date:
        return self.env.clock.now().date()

    def one(self, sql: str, params: tuple = ()) -> Any:
        return f.one(self.conn, sql, params)

    def person_of(self, who: str) -> UUID:
        return self.one("SELECT person_id FROM users WHERE id=%s", (self.accounts[who].id,))

    # ---------------------------------------------------------------- the journey
    def apply(self, who: str = "amna", kit: dict[str, Any] | None = None, **over: Any):
        kit = {**MOTOR, **(kit or {})}
        body = {"plan_id": str(self.env.plan_id(*kit["plan"])), "inputs": kit["inputs"], "member_ids": [], "frequency": kit["frequency"]}
        body.update(over)
        return self.client.post("/api/applications", headers=self.idem(who), json=body)

    def submitted(self, who: str = "amna", kit: dict[str, Any] | None = None, **over: Any) -> str:
        r = self.apply(who, kit, **over)
        assert r.status_code == 201, r.text
        # A vehicle request tells underwriting once its papers are sent. The tests that do not care send none.
        self.client.post(f"/api/applications/{r.json()['id']}/documents-done", headers=self.tok(who))
        return r.json()["id"]

    def step(self, app_id: str, action: str, uw: str = "uw_g", **body: Any):
        return self.client.post(f"/api/underwriting/applications/{app_id}/{action}", headers=self.tok(uw), json=body)

    def approved(self, who: str = "amna", kit: dict[str, Any] | None = None, uw: str | None = None) -> str:
        app_id = self.submitted(who, kit)
        uw = uw or ("uw_l" if (kit or {}).get("plan", ("motor",))[0] in {"term-life", "health-takaful", "health-conventional"} else "uw_g")
        assert self.step(app_id, "start-review", uw).status_code == 200
        r = self.step(app_id, "approve", uw)
        assert r.status_code == 200, r.text
        return app_id

    def consent(self, app_id: str, who: str = "amna", **over: Any):
        body = {"accept": True, "text_version": CONSENT_TEXT_VERSION}
        body.update(over)
        return self.client.post(f"/api/applications/{app_id}/consent", headers=self.idem(who), json=body)

    def issue(self, app_id: str, uw: str = "uw_g", number: str = "POL-2026-0001", key: str | None = None, **over: Any):
        body = {"policy_number": number, "start_date": self.today.isoformat(), "end_date": (self.today + timedelta(days=364)).isoformat()}
        body.update(over)
        return self.client.post(f"/api/underwriting/applications/{app_id}/issue", headers=self.idem(uw, key), json=body)

    def issued(self, who: str = "amna", kit: dict[str, Any] | None = None, number: str = "POL-2026-0001") -> tuple[str, str]:
        """Apply, review, approve, consent and issue. Returns (application id, policy id)."""
        app_id = self.approved(who, kit)
        assert self.consent(app_id, who).status_code == 201
        uw = "uw_l" if (kit or {}).get("plan", ("motor",))[0] in {"term-life", "health-takaful", "health-conventional"} else "uw_g"
        r = self.issue(app_id, uw, number)
        assert r.status_code == 201, r.text
        return app_id, r.json()["id"]

    def next_period(self) -> str:
        first = (self.today.replace(day=1) + timedelta(days=32)).replace(day=1)
        return first.strftime("%Y-%m")

    def count(self, sql: str, params: tuple = ()) -> int:
        return int(self.one(sql, params))
