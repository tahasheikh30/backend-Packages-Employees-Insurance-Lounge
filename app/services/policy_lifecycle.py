"""What happens to a policy as time passes: reminders before it ends, and expiry once it has. Run once a day
(python -m app.maintain_policies), from cron or a scheduler. Safe to run again: nothing is sent or changed twice."""
from __future__ import annotations

from collections.abc import Callable
from datetime import date

from app.domain.policy import REMINDER_DAYS, PolicyStatus, ensure_policy_transition, reminder_due
from app.domain.ports import Clock
from app.repositories.unit_of_work import UnitOfWork
from app.services import audit


class PolicyLifecycleService:
    def __init__(self, uow: Callable[[], UnitOfWork], clock: Clock) -> None:
        self._uow, self._clock = uow, clock

    def run_daily(self) -> dict[str, int]:
        now = self._clock.now()
        today = now.date()
        with self._uow() as uow:
            expired = self._expire(uow, today, now)
            reminded = self._remind(uow, today, now)
        return {"expired": expired, "reminded": reminded}

    @staticmethod
    def _expire(uow: UnitOfWork, today: date, now: object) -> int:
        count = 0
        for p in uow.policies.ended(today):
            ensure_policy_transition(PolicyStatus.ACTIVE.value, PolicyStatus.EXPIRED)
            if not uow.policies.expire(p["id"], p["version"]):
                continue
            uow.policies.cancel_deductions_after(p["id"], p["end_date"])
            audit.record(uow, None, "policy.expired", company_id=p["company_id"], entity_type="policy", entity_id=p["id"])
            uow.outbox.enqueue(p["work_email"], "policy_expired",
                               {"product": p["product_name"], "policy_number": p["policy_number"], "end_date": str(p["end_date"])}, now)  # type: ignore[arg-type]
            count += 1
        return count

    @staticmethod
    def _remind(uow: UnitOfWork, today: date, now: object) -> int:
        count = 0
        for p in uow.policies.ending_within(today, max(REMINDER_DAYS)):
            days_left = (p["end_date"] - today).days
            band = reminder_due(days_left, set(p["sent"]))
            if band is None or not uow.policies.mark_reminded(p["company_id"], p["id"], band, now):
                continue
            uow.outbox.enqueue(p["work_email"], "policy_renewal_due",
                               {"product": p["product_name"], "plan": p["plan_name"], "policy_number": p["policy_number"],
                                "end_date": str(p["end_date"]), "days_left": days_left}, now)  # type: ignore[arg-type]
            count += 1
        return count
