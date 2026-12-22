"""Week 5 helpers on top of the week 4 world: an employee with an active policy, and claims against it."""
from __future__ import annotations

from datetime import timedelta
from typing import Any

from tests import factories as f
from tests.env import Env
from tests.w4 import TERM, Flow

PDF = b"%PDF-1.7\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF"
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 64
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


class Claims(Flow):
    def __init__(self, env: Env) -> None:
        super().__init__(env)
        self._numbers = 0

    def policy(self, who: str = "amna", kit: dict[str, Any] | None = None) -> str:
        """An active policy for `who`. Returns the policy id."""
        self._numbers += 1
        return self.issued(who, kit, number=f"POL-W5-{self._numbers:04d}")[1]

    def life_policy(self, who: str = "amna") -> str:
        return self.policy(who, TERM)

    def body(self, policy_id: str, **over: Any) -> dict[str, Any]:
        out: dict[str, Any] = {"policy_id": policy_id, "claim_type": "Accident damage", "incident_date": self.today.isoformat(),
                               "description": "Rear-ended at a signal", "amount_claimed": "45000.00"}
        out.update(over)
        return out

    def claim(self, who: str, policy_id: str, key: str | None = None, **over: Any):
        return self.client.post("/api/claims", headers=self.idem(who, key), json=self.body(policy_id, **over))

    def filed(self, who: str = "amna", policy_id: str | None = None, **over: Any) -> str:
        r = self.claim(who, policy_id or self.policy(who), **over)
        assert r.status_code == 201, r.text
        return r.json()["id"]

    def move(self, claim_id: str, status: str, uw: str = "uw_g", note: str | None = None, amount: str | None = None):
        body: dict[str, Any] = {"status": status}
        if status == "approved" and amount is None:
            amount = "40000.00"          # the claims team always names what it approves
        if amount is not None:
            body["amount"] = amount
        if note is not None:
            body["note"] = note
        return self.client.post(f"/api/underwriting/claims/{claim_id}/status", headers=self.tok(uw), json=body)

    def upload(self, who: str, claim_id: str, name: str = "bill.pdf", content: bytes = PDF, mime: str = "application/pdf", kind: str | None = None):
        return self.client.post(f"/api/claims/{claim_id}/documents", headers=self.tok(who), files={"file": (name, content, mime)},
                                data={"kind": kind} if kind else None)

    def complete(self, who: str, claim_id: str) -> None:
        """Every required line of the claim's checklist answered, as a claim needs before it can be approved."""
        for line in self.client.get(f"/api/claims/{claim_id}", headers=self.tok(who)).json()["checklist"]:
            if line["required"] and not line["received"]:
                assert self.upload(who, claim_id, kind=line["kind"]).status_code == 201

    def death(self, policy_id: str, uw: str = "uw_l", **over: Any):
        """The claims team registering a nominee's death claim (a nominee cannot sign in)."""
        body = {"policy_number": f.one(self.conn, "SELECT policy_number FROM policies WHERE id=%s", (policy_id,)), "date_of_death": self.today.isoformat(), "details": {
            "claimant_name": "Sana Raza", "claimant_relation": "Spouse", "claimant_mobile": "0300-1112223"}}
        body.update(over)
        return self.client.post("/api/underwriting/claims/death", headers=self.tok(uw), json=body)

    def yesterday(self) -> str:
        return (self.today - timedelta(days=1)).isoformat()

    def mails(self, template: str) -> int:
        return self.count("SELECT count(*) FROM notifications_outbox WHERE template=%s", (template,))
