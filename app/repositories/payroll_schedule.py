"""The sending schedule, what has been sent, and who receives each company's file."""

from __future__ import annotations

from datetime import date, datetime, time
from uuid import UUID

from app.domain.payroll_schedule import Schedule
from app.domain.records import Rows
from app.repositories.base import Repository

# A company's HR: an account allowed to export THAT company's payroll. Accounts that reach every company are administrators,
# not a company's HR, and are not sent its file.
_HR = ("FROM users u JOIN user_privilege_targets t ON t.user_id=u.id AND t.permission='payroll.export' "
       "WHERE u.kind='staff'")


class PayrollScheduleRepository(Repository):
    def schedule(self, *, for_update: bool = False) -> Schedule | None:
        lock = " FOR UPDATE" if for_update else ""
        r = self._one(f"SELECT enabled, day, send_time, updated_at FROM payroll_schedule{lock}")  # nosec B608 - fixed fragments only
        return None if r is None else Schedule(r["enabled"], r["day"], r["send_time"], r["updated_at"])

    def saved_by(self) -> UUID:
        return self._value(UUID, "SELECT updated_by FROM payroll_schedule")

    def save(self, *, enabled: bool, day: int, send_time: time, user_id: UUID, now: datetime) -> None:
        self._exec(
            "INSERT INTO payroll_schedule (enabled, day, send_time, updated_by, updated_at) VALUES (%s,%s,%s,%s,%s) "
            "ON CONFLICT (id) DO UPDATE SET enabled=EXCLUDED.enabled, day=EXCLUDED.day, send_time=EXCLUDED.send_time, "
            "updated_by=EXCLUDED.updated_by, updated_at=EXCLUDED.updated_at",
            (enabled, day, send_time, user_id, now))

    def unsent_companies(self, period: date) -> Rows:
        return self._all(
            "SELECT c.id, c.name FROM companies c WHERE c.is_active AND NOT EXISTS "
            "(SELECT 1 FROM payroll_sends s WHERE s.company_id=c.id AND s.period=%s) ORDER BY c.name", (period,))

    def mark_sent(self, company_id: UUID, period: date, export_id: UUID, now: datetime) -> None:
        self._exec("INSERT INTO payroll_sends (company_id, period, export_id, sent_at) VALUES (%s,%s,%s,%s)",
                   (company_id, period, export_id, now))

    def already_sent(self, company_id: UUID, period: date) -> bool:
        return bool(self._scalar("SELECT 1 FROM payroll_sends WHERE company_id=%s AND period=%s", (company_id, period)))

    def recipients(self, company_id: UUID) -> list[str]:
        rows = self._all(f"SELECT u.email {_HR} AND u.is_active AND t.company_id=%s ORDER BY u.email", (company_id,))  # nosec B608 - fixed fragments only
        return [r["email"] for r in rows]

    def hr_accounts(self) -> Rows:
        return self._all(f"SELECT t.company_id, u.id, u.username, u.email, u.is_active {_HR} ORDER BY u.email")  # nosec B608 - fixed fragments only

    def last_sent(self) -> dict[UUID, date]:
        return {r["company_id"]: r["period"] for r in self._all("SELECT company_id, max(period) AS period FROM payroll_sends GROUP BY company_id")}
