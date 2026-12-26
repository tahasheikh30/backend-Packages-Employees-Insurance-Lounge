"""Emailing each company's HR its deduction file, on one monthly schedule for all companies."""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from datetime import date, time
from typing import Any
from uuid import UUID

from app.domain.access import CurrentUser
from app.domain.errors import Forbidden
from app.domain.payroll import DEFAULT_CONFIG, PayrollFormat
from app.domain.payroll_schedule import Schedule
from app.domain.ports import Clock
from app.domain.privileges import Permission
from app.repositories.unit_of_work import UnitOfWork
from app.services import audit
from app.services.payroll import filename

NOT_SET = {"enabled": False, "day": 25, "time": "09:00", "next_send": None}


class PayrollScheduleService:
    def __init__(self, uow: Callable[[], UnitOfWork], clock: Clock) -> None:
        self._uow, self._clock = uow, clock

    # ------------------------------------------------------------------ the schedule
    def get(self, actor: CurrentUser) -> dict[str, Any]:
        actor.require(Permission.INTEGRATION_READ)
        with self._uow().reading() as uow:
            return self._view(uow.payroll_schedule.schedule())

    def save(self, actor: CurrentUser, *, enabled: bool, day: int, send_time: time) -> dict[str, Any]:
        actor.require(Permission.INTEGRATION_MANAGE)
        # This sends every company's payroll, so only someone who may already export every company's may set it.
        if not actor.company_scope(Permission.PAYROLL_EXPORT).is_unrestricted:
            raise Forbidden("Scheduling payroll files needs payroll export for every company")
        with self._uow() as uow:
            uow.payroll_schedule.save(enabled=enabled, day=day, send_time=send_time, user_id=actor.id, now=self._clock.now())
            audit.record(uow, actor, "settings.payroll_schedule_changed", entity_type="payroll_schedule",
                         enabled=enabled, day=day, time=f"{send_time:%H:%M}")
            return self._view(uow.payroll_schedule.schedule())

    def _view(self, schedule: Schedule | None) -> dict[str, Any]:
        if schedule is None:
            return dict(NOT_SET)
        upcoming = schedule.next_send(self._clock.now())
        return {"enabled": schedule.enabled, "day": schedule.day, "time": f"{schedule.send_time:%H:%M}",
                "next_send": upcoming.isoformat() if upcoming else None}

    # ------------------------------------------------------------------ the scheduled job
    def run_due(self) -> int:
        """Queues the files that are due and not yet sent; returns how many companies got one. Each company is its own
        transaction, so one that fails does not hold back the others, and a company with no HR account or nothing to
        deduct is looked at again on the next run."""
        with self._uow().reading() as uow:
            schedule = uow.payroll_schedule.schedule()
            period = schedule.due_period(self._clock.now()) if schedule else None
            companies = uow.payroll_schedule.unsent_companies(period) if period else []
        return sum(self._send(c["id"], c["name"], period) for c in companies) if period else 0

    def _send(self, company_id: UUID, company: str, period: date) -> bool:
        with self._uow() as uow:
            now = self._clock.now()
            uow.payroll_schedule.schedule(for_update=True)           # two runs at once take turns
            recipients = uow.payroll_schedule.recipients(company_id)
            if uow.payroll_schedule.already_sent(company_id, period) or not recipients:
                return False
            rows = uow.deductions.due_rows(company_id, period)
            if not rows:
                return False
            chosen = next((f for f in uow.payroll.formats(company_id) if f["is_active"]), None)
            format_id = chosen["id"] if chosen else uow.payroll.add_standard_format(company_id, DEFAULT_CONFIG)
            content = PayrollFormat.from_config(chosen["config"] if chosen else DEFAULT_CONFIG).render(rows)
            total = PayrollFormat.total(rows)
            export_id = uow.payroll.create_export(
                company_id=company_id, format_id=format_id, period=period, user_id=uow.payroll_schedule.saved_by(),
                row_count=len(rows), total=total.amount, content=content, sha256=hashlib.sha256(content).hexdigest(), now=now)
            meta = uow.payroll.meta(company_id, export_id)
            assert meta is not None
            # The file itself is not copied into the queue: it is read from the export when the email is sent.
            payload = {"company_id": str(company_id), "export_id": str(export_id), "filename": filename(meta),
                       "company": company, "month": f"{period:%B %Y}", "rows": len(rows)}
            for email in recipients:
                uow.outbox.enqueue(email, "payroll_file", payload, now)
            uow.payroll_schedule.mark_sent(company_id, period, export_id, now)
            audit.record(uow, None, "payroll_export.emailed", company_id=company_id, entity_type="payroll_export",
                         entity_id=export_id, period=f"{period:%Y-%m}", rows=len(rows), recipients=len(recipients))
            return True
