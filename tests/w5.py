"""Week 5 helpers on top of the week 4 world: an employee with an active policy, and claims against it."""
from __future__ import annotations

from datetime import timedelta
from typing import Any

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
                               "description": "Rear-ended at a signal"}
        out.update(over)
        return out

    def claim(self, who: str, policy_id: str, key: str | None = None, **over: Any):
        return self.client.post("/api/claims", headers=self.idem(who, key), json=self.body(policy_id, **over))

    def filed(self, who: str = "amna", policy_id: str | None = None, **over: Any) -> str:
        r = self.claim(who, policy_id or self.policy(who), **over)
        assert r.status_code == 201, r.text
        return r.json()["id"]

    def move(self, claim_id: str, status: str, uw: str = "uw_g", note: str | None = None):
        body: dict[str, Any] = {"status": status}
        if note is not None:
            body["note"] = note
        return self.client.post(f"/api/underwriting/claims/{claim_id}/status", headers=self.tok(uw), json=body)

    def upload(self, who: str, claim_id: str, name: str = "bill.pdf", content: bytes = PDF, mime: str = "application/pdf"):
        return self.client.post(f"/api/claims/{claim_id}/documents", headers=self.tok(who), files={"file": (name, content, mime)})

    def yesterday(self) -> str:
        return (self.today - timedelta(days=1)).isoformat()

    def mails(self, template: str) -> int:
        return self.count("SELECT count(*) FROM notifications_outbox WHERE template=%s", (template,))
