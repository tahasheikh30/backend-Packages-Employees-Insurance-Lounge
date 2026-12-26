"""The employee master: add, edit, offboard, and bulk upload from Excel, always inside the caller's scope."""
from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import asdict
from typing import Any
from uuid import UUID

from app.domain.access import AccessScope, CurrentUser
from app.domain.employee_master import (
    EmployeeInput,
    RowError,
    masked_id,
    validate_row,
)
from app.domain.errors import Conflict, NotFound, ValidationFailed
from app.domain.passwords import generate_temporary_password
from app.domain.ports import BlindIndexer, Clock, FieldEncryptor, PasswordHasher, SpreadsheetReader
from app.domain.privileges import AccountKind, Permission
from app.domain.records import Rows
from app.domain.row_access import unrestricted
from app.repositories.unit_of_work import UnitOfWork
from app.services import audit

CNIC_CONTEXT = "persons.cnic"
PROFILE_CONTEXT = "persons.profile"
MAX_REJECTED_SHOWN = 200
NO_PASSWORD = "!sso"  # noqa: S105      # not a valid bcrypt hash: no password can ever match it


class RowRejected(Exception):
    def __init__(self, field: str, message: str) -> None:
        super().__init__(message)
        self.field, self.message = field, message

# A person may work for two companies of the group: adding or removing one job has to see the others, or they would be added
# twice, or lose their sign-in while still employed elsewhere. Row level security is lifted for these writes only, and each one
# still checks the caller's right to the company.
_group_wide = unrestricted()


class EmployeeService:
    def __init__(self, uow: Callable[[], UnitOfWork], clock: Clock, hasher: PasswordHasher, cipher: FieldEncryptor,
                 blind: BlindIndexer, reader: SpreadsheetReader, *, sso_only: bool = False) -> None:
        self._uow, self._clock, self._hasher, self._cipher, self._blind, self._reader = uow, clock, hasher, cipher, blind, reader
        self._sso_only = sso_only          # employees sign in with SAP: they get no password and no welcome email

    # ------------------------------------------------------------------ reads
    def list(self, actor: CurrentUser, company_id: UUID, *, q: str | None, status: str | None, limit: int,
             offset: int) -> dict[str, Any]:
        actor.require(Permission.EMPLOYMENT_READ)
        with self._uow() as uow:
            scope = self._scope(actor, uow, company_id, Permission.EMPLOYMENT_READ)
            rows, total = uow.employments.list(scope, company_id=company_id, q=q, status=status, limit=limit, offset=offset)
            return {"total": total, "items": [self._view(r) for r in rows]}

    def own(self, actor: CurrentUser) -> Rows:
        if actor.person_id is None:
            return []
        with self._uow() as uow:
            rows = uow.employments.own(actor.person_id)
        for r in rows:
            r["profile"] = self._open_profile(r.pop("profile_enc", None))
        return rows

    def _seal_profile(self, profile: Mapping[str, str]) -> bytes | None:
        return self._cipher.encrypt(json.dumps(dict(profile), sort_keys=True), PROFILE_CONTEXT) if profile else None

    def _open_profile(self, sealed: Any) -> dict[str, str]:
        if not sealed:
            return {}
        return {k: str(v) for k, v in json.loads(self._cipher.decrypt(bytes(sealed), PROFILE_CONTEXT)).items()}

    def _refresh_profile(self, uow: UnitOfWork, person_id: UUID, profile: Mapping[str, str]) -> bool:
        """Bring the stored customer details in line with what SAP or the sheet says. Only what is sent is changed;
        a field the source leaves blank is kept. True when something changed."""
        if not profile:
            return False
        have = self._open_profile(uow.employments.profile_of(person_id))
        merged = {**have, **profile}
        if merged == have:
            return False
        uow.employments.set_profile(person_id, self._seal_profile(merged) or b"")
        return True

    # ------------------------------------------------------------------ single changes
    @_group_wide
    def create(self, actor: CurrentUser, company_id: UUID, raw: Mapping[str, Any]) -> dict[str, Any]:
        actor.require(Permission.EMPLOYMENT_MANAGE)
        data = self._validated(raw)
        with self._uow() as uow:
            now = self._clock.now()
            scope = self._scope(actor, uow, company_id, Permission.EMPLOYMENT_MANAGE)
            try:
                with uow.savepoint():
                    employment_id, _ = self._upsert(uow, company_id, data, now)
            except RowRejected as exc:
                raise Conflict(exc.message) from exc
            audit.record(uow, actor, "employment.created", company_id=company_id, entity_type="employment", entity_id=employment_id)
            row = uow.employments.get(scope, employment_id, company_id=company_id)
            assert row is not None
            return self._view(row)

    @_group_wide
    def update(self, actor: CurrentUser, company_id: UUID, employment_id: UUID, fields: Mapping[str, Any]) -> dict[str, Any]:
        actor.require(Permission.EMPLOYMENT_MANAGE)
        with self._uow() as uow:
            scope = self._scope(actor, uow, company_id, Permission.EMPLOYMENT_MANAGE)
            row = uow.employments.get(scope, employment_id, company_id=company_id, for_update=True)
            if row is None:
                raise NotFound("Employee not found")          # also the answer for another company's employee
            merged = {"employee_no": row["employee_no"], "full_name": row["full_name"], "cnic": "4210100000000",
                      "work_email": fields.get("work_email", row["work_email"]),
                      "department": fields.get("department", row["department"]),
                      "grade": fields.get("grade", row["grade"]),
                      "joining_date": fields.get("joining_date", row["joining_date"])}
            checked = self._validated(merged)
            changes: dict[str, Any] = {"work_email": checked.work_email, "department": checked.department,
                                       "grade": checked.grade, "joining_date": checked.joining_date}
            uow.employments.update(employment_id, company_id, changes)
            audit.record(uow, actor, "employment.updated", company_id=company_id, entity_type="employment",
                         entity_id=employment_id, fields=sorted(k for k in fields))
            fresh = uow.employments.get(scope, employment_id, company_id=company_id)
            assert fresh is not None
            return self._view(fresh)

    @_group_wide
    def deactivate(self, actor: CurrentUser, company_id: UUID, employment_id: UUID) -> dict[str, Any]:
        """Offboarding. If this was the person's last active employment, their sign-in is switched off at once."""
        actor.require(Permission.EMPLOYMENT_MANAGE)
        with self._uow() as uow:
            now = self._clock.now()
            scope = self._scope(actor, uow, company_id, Permission.EMPLOYMENT_MANAGE)
            row = uow.employments.get(scope, employment_id, company_id=company_id, for_update=True)
            if row is None:
                raise NotFound("Employee not found")
            if row["status"] == "active":
                self._offboard(uow, company_id, employment_id, row["person_id"], now)
                audit.record(uow, actor, "employment.deactivated", company_id=company_id, entity_type="employment", entity_id=employment_id)
            fresh = uow.employments.get(scope, employment_id, company_id=company_id)
            assert fresh is not None
            return self._view(fresh)

    # ------------------------------------------------------------------ bulk upload
    @_group_wide
    def upload(self, actor: CurrentUser, company_id: UUID, filename: str, content: bytes) -> dict[str, Any]:
        actor.require(Permission.EMPLOYMENT_MANAGE)
        rows = self._reader.read_rows(content)                      # raises ValidationFailed for unsafe files
        if not rows:
            raise ValidationFailed("The file has no employee rows")
        safe_name = "".join(c for c in filename if 32 <= ord(c) < 127)[:255] or "upload.xlsx"
        created = updated = 0
        rejected: list[RowError] = []
        with self._uow() as uow:
            now = self._clock.now()
            self._scope(actor, uow, company_id, Permission.EMPLOYMENT_MANAGE)
            today = now.date()
            for index, raw in enumerate(rows, start=2):               # row 1 is the heading
                data, errors = validate_row(raw, index, today)
                if data is None:
                    rejected.extend(errors)
                    continue
                try:
                    with uow.savepoint():
                        _, outcome = self._upsert(uow, company_id, data, now)
                    created, updated = (created + 1, updated) if outcome == "created" else (created, updated + 1)
                except RowRejected as exc:
                    rejected.append(RowError(index, exc.field, exc.message))
            rejected_rows = len({r.row for r in rejected})
            batch = uow.employments.batch(company_id=company_id, filename=safe_name, uploaded_by=actor.id,
                                          total=len(rows), created=created, updated=updated, rejected=rejected_rows)
            audit.record(uow, actor, "employment.upload", company_id=company_id, entity_type="upload_batch", entity_id=batch,
                         total=len(rows), created=created, updated=updated, rejected=rejected_rows)
        return {"batch_id": batch, "total": len(rows), "created": created, "updated": updated,
                "rejected_count": rejected_rows, "rejected": [asdict(r) for r in rejected[:MAX_REJECTED_SHOWN]]}

    # ------------------------------------------------------------------ internals
    def _scope(self, actor: CurrentUser, uow: UnitOfWork, company_id: UUID, permission: Permission) -> AccessScope:
        scope = actor.company_scope(permission).narrow(company_id)          # Forbidden if the company is not theirs
        if actor.company_scope(permission).is_unrestricted and uow.companies.get(company_id) is None:
            raise NotFound("Company not found")
        return scope

    def _validated(self, raw: Mapping[str, Any]) -> EmployeeInput:
        data, errors = validate_row(raw, 1, self._clock.now().date())
        if data is None:
            raise ValidationFailed("; ".join(e.message for e in errors))
        return data

    @staticmethod
    def _view(r: dict[str, Any]) -> dict[str, Any]:
        out = {k: v for k, v in r.items() if k not in ("cnic_last4", "extra")}
        out["cnic_masked"] = masked_id(r.get("cnic_last4"))
        return out

    def apply_directory_record(self, uow: UnitOfWork, company_id: UUID, d: EmployeeInput, sf_user_id: str, now: Any) -> str:
        """One active employee from the directory: 'created', 'updated' or 'unchanged'. Raises RowRejected."""
        other = uow.employments.find_by_sf_user_id(sf_user_id, for_update=True)
        if other and other["company_id"] != company_id:
            raise RowRejected("employee_no", "This SAP user ID is already attached to another company")
        return self._upsert(uow, company_id, d, now, sf_user_id=sf_user_id, touch_extra=False)[1]

    def offboard_directory_record(self, uow: UnitOfWork, sf_user_id: str, now: Any) -> bool:
        """The directory says this employee has left. True when an active employment was ended."""
        row = uow.employments.find_by_sf_user_id(sf_user_id, for_update=True)
        if row is None or row["status"] != "active":
            return False
        self._offboard(uow, row["company_id"], row["id"], row["person_id"], now)
        return True

    @staticmethod
    def _offboard(uow: UnitOfWork, company_id: UUID, employment_id: UUID, person_id: UUID, now: Any) -> None:
        uow.employments.deactivate(employment_id, company_id, now.date())
        if not uow.employments.has_other_active(person_id, employment_id):
            user = uow.users.for_person(person_id)
            if user and user.is_active and user.kind is AccountKind.EMPLOYEE:
                uow.users.set_active(user.id, False, now)

    def _upsert(self, uow: UnitOfWork, company_id: UUID, d: EmployeeInput, now: Any, *, sf_user_id: str | None = None,
                touch_extra: bool = True) -> tuple[UUID, str]:
        """Create or update one employment (and the person and account behind it): 'created', 'updated' or 'unchanged'."""
        emp = uow.employments
        person = emp.person_by_bidx(self._blind.compute(d.cnic))
        existing = emp.find_active_by_number(company_id, d.employee_no)
        if existing:
            if person is None or existing["person_id"] != person["id"]:
                raise RowRejected("employee_no", "This employee number already belongs to another person in this company")
            changes: dict[str, Any] = {"work_email": d.work_email, "department": d.department, "grade": d.grade,
                                       "joining_date": d.joining_date}
            if touch_extra:
                changes["extra"] = d.extra
            if sf_user_id is not None:
                changes["sf_user_id"] = sf_user_id
            differs = existing["status"] == "inactive" or any(existing.get(k) != v for k, v in changes.items() if k != "extra") \
                or touch_extra
            if existing["status"] == "inactive":
                emp.reactivate(existing["id"], company_id)
            if differs:
                emp.update(existing["id"], company_id, changes)
            touched = self._ensure_account(uow, person["id"], d, now) | self._refresh_profile(uow, person["id"], d.profile)
            return existing["id"], "updated" if (differs or touched) else "unchanged"
        if person is None:
            person_id = emp.create_person(
                full_name=d.full_name, email=d.work_email, mobile=d.mobile, dob=d.date_of_birth, gender=d.gender,
                cnic_enc=self._cipher.encrypt(d.cnic, CNIC_CONTEXT), cnic_bidx=self._blind.compute(d.cnic), cnic_last4=d.cnic[-4:],
                profile_enc=self._seal_profile(d.profile))
        else:
            person_id = person["id"]
            if emp.find_active_for_person(company_id, person_id):
                raise RowRejected("cnic", "This person already has an active employment in this company")
        self._ensure_account(uow, person_id, d, now)
        employment_id = emp.create(company_id=company_id, person_id=person_id, employee_no=d.employee_no,
                                   work_email=d.work_email, department=d.department, grade=d.grade,
                                   joining_date=d.joining_date, extra=d.extra, sf_user_id=sf_user_id)
        return employment_id, "created"

    def _ensure_account(self, uow: UnitOfWork, person_id: UUID, d: EmployeeInput, now: Any) -> bool:
        """Every employee gets one sign-in account (per person, not per company); a returning employee's is switched back on.
        True when an account was created or switched back on. With SAP sign-in on, nobody is sent a password."""
        user = uow.users.for_person(person_id)
        if user is None:
            if uow.users.find_by_username_or_email(d.work_email, d.work_email):
                raise RowRejected("work_email", "This email address is already used by another account")
            if self._sso_only:
                uow.users.create(username=d.work_email, email=d.work_email, kind=AccountKind.EMPLOYEE, password_hash=NO_PASSWORD,
                                 person_id=person_id, now=now, must_change=False)
                return True
            temp = generate_temporary_password()
            uow.users.create(username=d.work_email, email=d.work_email, kind=AccountKind.EMPLOYEE, password_hash=self._hasher.hash(temp),
                             person_id=person_id, now=now)
            uow.outbox.enqueue(d.work_email, "welcome", {"username": d.work_email, "password": temp}, now)
            return True
        if not user.is_active and user.kind is AccountKind.EMPLOYEE:
            uow.users.set_active(user.id, True, now)
            if self._sso_only:
                return True
            temp = generate_temporary_password()
            uow.users.set_password(user.id, self._hasher.hash(temp), now, must_change=True)
            uow.outbox.enqueue(user.email, "password_reset_temp", {"username": user.username, "password": temp}, now)
            return True
        return False
