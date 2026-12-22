"""Each company's deduction file layouts, and generating and downloading the monthly file."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable
from decimal import Decimal
from typing import Any
from uuid import UUID

from app.domain.access import CurrentUser
from app.domain.deduction import parse_period
from app.domain.errors import Conflict, NotFound
from app.domain.payroll import PayrollFormat
from app.domain.ports import Clock
from app.domain.privileges import Permission
from app.domain.serialization import json_object
from app.repositories.unit_of_work import UnitOfWork
from app.services import audit
from app.services.idempotency import CreateResult, fingerprint, run_once


def _format_view(f: dict[str, Any]) -> dict[str, Any]:
    return json_object({"id": f["id"], "code": f["code"], "name": f["name"], "is_active": f["is_active"], "config": f["config"]})


def filename(meta: dict[str, Any]) -> str:
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", str(meta["company_code"]))[:40]
    return f"deductions-{safe}-{meta['period'].strftime('%Y-%m')}-{str(meta['id'])[:8]}.csv"


def _export_view(m: dict[str, Any]) -> dict[str, Any]:
    return json_object(
        {
            "id": m["id"],
            "period": m["period"].strftime("%Y-%m"),
            "row_count": m["row_count"],
            "total_amount": f"{Decimal(m['total_amount']):.2f}",
            "sha256": m["sha256"],
            "format": m["format_code"],
            "filename": filename(m),
            "created_at": m["created_at"],
        }
    )


class PayrollService:
    def __init__(self, uow: Callable[[], UnitOfWork], clock: Clock) -> None:
        self._uow, self._clock = uow, clock

    # ------------------------------------------------------------------ formats
    def formats(self, actor: CurrentUser, company_id: UUID) -> list[dict[str, Any]]:
        actor.require(Permission.PAYROLL_FORMAT_READ)
        with self._uow() as uow:
            self._scope(actor, uow, company_id, Permission.PAYROLL_FORMAT_READ)
            return [_format_view(f) for f in uow.payroll.formats(company_id)]

    def save_format(
        self, actor: CurrentUser, company_id: UUID, format_id: UUID, *, code: str, name: str, is_active: bool, config: Any
    ) -> tuple[dict[str, Any], bool]:
        """Create or replace. Returns the format and whether it was created."""
        actor.require(Permission.PAYROLL_FORMAT_MANAGE)
        PayrollFormat.from_config(config)  # refuse a bad layout before touching the database
        with self._uow() as uow:
            self._scope(actor, uow, company_id, Permission.PAYROLL_FORMAT_MANAGE)
            owner = uow.payroll.owner_of(format_id)
            if owner is not None and owner != company_id:
                raise Conflict("That format id is not available")
            created = owner is None
            uow.payroll.save_format(company_id, format_id, code=code, name=name, config=config, is_active=is_active, create=created)
            audit.record(
                uow,
                actor,
                "payroll_format.created" if created else "payroll_format.updated",
                company_id=company_id,
                entity_type="payroll_format",
                entity_id=format_id,
                code=code,
                is_active=is_active,
            )
            saved = uow.payroll.format(company_id, format_id)
            assert saved is not None
            return _format_view(saved), created

    # ------------------------------------------------------------------ exports
    def exports(self, actor: CurrentUser, company_id: UUID, *, limit: int, offset: int) -> dict[str, Any]:
        actor.require(Permission.PAYROLL_EXPORT)
        with self._uow() as uow:
            self._scope(actor, uow, company_id, Permission.PAYROLL_EXPORT)
            rows, total = uow.payroll.exports(company_id, limit=limit, offset=offset)
            return {"total": total, "items": [_export_view(r) for r in rows]}

    def create_export(self, actor: CurrentUser, company_id: UUID, *, key: str, period_text: str, format_id: UUID) -> CreateResult:
        actor.require(Permission.PAYROLL_EXPORT)
        period = parse_period(period_text)
        request_hash = fingerprint("payroll.export", company=str(company_id), period=period_text, format=str(format_id))
        with self._uow() as uow:

            def work() -> dict[str, Any]:
                scope = self._scope(actor, uow, company_id, Permission.PAYROLL_EXPORT)
                fmt = uow.payroll.format(company_id, format_id)
                if fmt is None:
                    raise NotFound("Format not found")
                if not fmt["is_active"]:
                    raise Conflict("That format is switched off")
                rows = uow.deductions.approved_rows(scope, company_id, period)
                if not rows:
                    raise Conflict("There are no approved deductions for that month; approve them first")
                layout = PayrollFormat.from_config(fmt["config"])
                content = layout.render(rows)
                total = PayrollFormat.total(rows)
                export_id = uow.payroll.create_export(
                    company_id=company_id,
                    format_id=format_id,
                    period=period,
                    user_id=actor.id,
                    row_count=len(rows),
                    total=total.amount,
                    content=content,
                    sha256=hashlib.sha256(content).hexdigest(),
                    now=self._clock.now(),
                )
                audit.record(
                    uow,
                    actor,
                    "payroll_export.created",
                    company_id=company_id,
                    entity_type="payroll_export",
                    entity_id=export_id,
                    period=period_text,
                    rows=len(rows),
                    amount_total=f"{total.amount:.2f}",
                )
                meta = uow.payroll.meta(company_id, export_id)
                assert meta is not None
                return _export_view(meta)

            return run_once(uow, actor, key, request_hash, work)

    def download(self, actor: CurrentUser, company_id: UUID, export_id: UUID) -> tuple[str, bytes]:
        actor.require(Permission.PAYROLL_EXPORT)
        with self._uow() as uow:
            self._scope(actor, uow, company_id, Permission.PAYROLL_EXPORT)
            meta = uow.payroll.meta(company_id, export_id)
            content = uow.payroll.content(company_id, export_id)
            if meta is None or content is None:
                raise NotFound("File not found")  # also the answer for another company's file
            audit.record(uow, actor, "payroll_export.downloaded", company_id=company_id, entity_type="payroll_export", entity_id=export_id)
            return filename(meta), content

    @staticmethod
    def _scope(actor: CurrentUser, uow: UnitOfWork, company_id: UUID, permission: Permission) -> Any:
        scope = actor.company_scope(permission).narrow(company_id)
        if actor.company_scope(permission).is_unrestricted and uow.companies.get(company_id) is None:
            raise NotFound("Company not found")
        return scope
