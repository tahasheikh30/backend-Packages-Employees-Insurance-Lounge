"""Employees. Every read and write of tenant rows takes an AccessScope."""
from __future__ import annotations

import json
from datetime import date
from typing import Any
from uuid import UUID

import psycopg2

from app.domain.access import AccessScope
from app.domain.records import Rows
from app.repositories.base import Repository, scope_clause

_LIST_COLS = ("e.id, e.company_id, e.person_id, e.employee_no, e.work_email, e.department, e.grade, e.joining_date, "
              "e.leaving_date, e.status, p.full_name, p.mobile, p.cnic_last4")


class EmploymentRepository(Repository):
    def list(self, scope: AccessScope, *, company_id: UUID, q: str | None, status: str | None,
             limit: int, offset: int) -> tuple[Rows, int]:
        clause, params = scope_clause(scope, "e.company_id")
        where, args = [clause, "e.company_id = %s"], params + [company_id]
        if status:
            where.append("e.status = %s")
            args.append(status)
        if q:
            where.append("(p.full_name ILIKE %s OR e.employee_no ILIKE %s OR e.work_email ILIKE %s)")
            like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            args += [like, like, like]
        base = f"FROM employments e JOIN persons p ON p.id=e.person_id WHERE {' AND '.join(where)}"
        total = self._value(int, f"SELECT count(*) {base}", args)
        rows = self._all(f"SELECT {_LIST_COLS} {base} ORDER BY p.full_name, e.id LIMIT %s OFFSET %s", args + [limit, offset])
        return rows, total

    def get(self, scope: AccessScope, employment_id: UUID, *, company_id: UUID, for_update: bool = False) -> dict[str, Any] | None:
        clause, params = scope_clause(scope, "e.company_id")
        suffix = " FOR UPDATE OF e" if for_update else ""
        return self._one(f"SELECT {_LIST_COLS}, e.extra FROM employments e JOIN persons p ON p.id=e.person_id "  # nosec B608 - fixed fragments only, values bound; see tests/test_sql_safety.py
                         f"WHERE {clause} AND e.company_id=%s AND e.id=%s{suffix}", params + [company_id, employment_id])

    def own(self, person_id: UUID) -> Rows:
        """A person's own employments (the employee views these, so no scope: it is keyed by person). Carries what the purchase form shows read-only; the CNIC is only ever the last four digits."""
        return self._all("SELECT e.id, e.company_id, c.name AS company_name, e.employee_no, e.department, e.grade, e.status, "
                         "p.full_name, e.work_email, p.mobile, p.cnic_last4, p.date_of_birth, p.gender, p.profile_enc "
                         "FROM employments e JOIN companies c ON c.id=e.company_id JOIN persons p ON p.id=e.person_id "
                         "WHERE e.person_id=%s ORDER BY e.status, c.name", (person_id,))

    def find_by_sf_user_id(self, sf_user_id: str, *, for_update: bool = False) -> dict[str, Any] | None:
        suffix = " FOR UPDATE" if for_update else ""
        return self._one("SELECT id, company_id, person_id, employee_no, status, sf_user_id FROM employments "  # nosec B608 - fixed suffix
                         f"WHERE sf_user_id=%s{suffix}", (sf_user_id,))

    def find_active_by_number(self, company_id: UUID, employee_no: str) -> dict[str, Any] | None:
        return self._one("SELECT id, person_id, status, sf_user_id, work_email, department, grade, joining_date "
                         "FROM employments WHERE company_id=%s AND employee_no=%s FOR UPDATE",
                         (company_id, employee_no))

    def find_active_for_person(self, company_id: UUID, person_id: UUID) -> dict[str, Any] | None:
        return self._one("SELECT id, employee_no FROM employments WHERE company_id=%s AND person_id=%s AND status='active'",
                         (company_id, person_id))

    def has_other_active(self, person_id: UUID, exclude_id: UUID) -> bool:
        return bool(self._scalar("SELECT 1 FROM employments WHERE person_id=%s AND status='active' AND id<>%s", (person_id, exclude_id)))

    def create(self, *, company_id: UUID, person_id: UUID, employee_no: str, work_email: str, department: str | None,
               grade: str | None, joining_date: date | None, extra: dict[str, str], sf_user_id: str | None = None) -> UUID:
        return self._value(
            UUID,
            "INSERT INTO employments (company_id, person_id, employee_no, work_email, department, grade, joining_date, extra, sf_user_id) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id",
            (company_id, person_id, employee_no, work_email, department, grade, joining_date, json.dumps(extra), sf_user_id))

    def update(self, employment_id: UUID, company_id: UUID, fields: dict[str, Any]) -> None:
        allowed = {"work_email", "department", "grade", "joining_date", "extra", "sf_user_id"}
        cols = [k for k in fields if k in allowed]
        if not cols:
            return
        sets = ", ".join(f"{c}=%s" for c in cols) + ", updated_at=now()"
        vals = [json.dumps(fields[c]) if c == "extra" else fields[c] for c in cols]
        self._exec(f"UPDATE employments SET {sets} WHERE id=%s AND company_id=%s", vals + [employment_id, company_id])  # nosec B608 - fixed fragments only, values bound; see tests/test_sql_safety.py

    def deactivate(self, employment_id: UUID, company_id: UUID, leaving: date) -> None:
        self._exec("UPDATE employments SET status='inactive', leaving_date=%s, updated_at=now() WHERE id=%s AND company_id=%s",
                   (leaving, employment_id, company_id))

    def reactivate(self, employment_id: UUID, company_id: UUID) -> None:
        self._exec("UPDATE employments SET status='active', leaving_date=NULL, updated_at=now() WHERE id=%s AND company_id=%s",
                   (employment_id, company_id))

    def batch(self, *, company_id: UUID, filename: str, uploaded_by: UUID, total: int, created: int, updated: int,
              rejected: int) -> UUID:
        return self._value(
            UUID,
            "INSERT INTO employee_upload_batches "
            "(company_id, filename, uploaded_by, rows_total, rows_created, rows_updated, rows_rejected) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id", (company_id, filename, uploaded_by, total, created, updated, rejected))

    # ---- persons (global identity, found by blind index)
    def person_by_bidx(self, bidx: bytes) -> dict[str, Any] | None:
        return self._one("SELECT id, full_name, email FROM persons WHERE cnic_bidx=%s FOR UPDATE", (bidx,))

    def create_person(self, *, full_name: str, email: str, mobile: str | None, dob: date | None, gender: str | None,
                      cnic_enc: bytes, cnic_bidx: bytes, cnic_last4: str, profile_enc: bytes | None = None) -> UUID:
        return self._value(
            UUID,
            "INSERT INTO persons (full_name, email, mobile, date_of_birth, gender, cnic_enc, cnic_bidx, cnic_last4, profile_enc) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id",
            (full_name, email, mobile, dob, gender, cnic_enc, cnic_bidx, cnic_last4,
             psycopg2.Binary(profile_enc) if profile_enc is not None else None))

    def profile_of(self, person_id: UUID) -> bytes | None:
        raw = self._scalar("SELECT profile_enc FROM persons WHERE id=%s", (person_id,))
        return bytes(raw) if raw is not None else None

    def set_profile(self, person_id: UUID, profile_enc: bytes) -> None:
        self._exec("UPDATE persons SET profile_enc=%s WHERE id=%s", (psycopg2.Binary(profile_enc), person_id))
