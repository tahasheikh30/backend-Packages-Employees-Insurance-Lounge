"""When the deduction files go out: one day and time each month, in Pakistan time (which has no daylight saving)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone

PKT = timezone(timedelta(hours=5), "PKT")


@dataclass(frozen=True)
class Schedule:
    enabled: bool
    day: int                    # 1 to 28, so that every month has it
    send_time: time
    saved_at: datetime

    def _in_month(self, month: date) -> datetime:
        return datetime.combine(month.replace(day=self.day), self.send_time, PKT)

    def due_period(self, now: datetime) -> date | None:
        """The month whose files should be out by now. A time that had already passed when the schedule was saved does not count,
        so saving a schedule never sends anything on the spot."""
        month = now.astimezone(PKT).date().replace(day=1)
        moment = self._in_month(month)
        return month if self.enabled and self.saved_at <= moment <= now else None

    def next_send(self, now: datetime) -> datetime | None:
        if not self.enabled:
            return None
        month = now.astimezone(PKT).date().replace(day=1)
        moment = self._in_month(month)
        return moment if now < moment else self._in_month((month + timedelta(days=32)).replace(day=1))
