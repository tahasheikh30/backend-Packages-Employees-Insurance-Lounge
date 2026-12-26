"""What "healthy" means: the thresholds and the judgement, with no database in sight."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

EMAIL_OVERDUE = timedelta(minutes=15)
EMAIL_FAILURES_SHOWN = timedelta(days=7)


class State(StrEnum):
    OK = "ok"
    WARNING = "warning"       # worth a look
    FAILING = "failing"       # something people rely on is not happening


@dataclass(frozen=True)
class Check:
    key: str
    label: str
    state: State
    detail: str


@dataclass(frozen=True)
class Job:
    key: str
    label: str
    late_after: timedelta     # its cron interval plus room for a slow run


MAINTENANCE = Job("maintain_policies", "Daily policy job", timedelta(hours=26))
PAYROLL = Job("send_payroll", "Payroll file job", timedelta(minutes=45))
JOBS = (MAINTENANCE, PAYROLL)


def database_check(current: str, expected: str) -> Check:
    # A database newer than the code is normal for a moment while a new release rolls out.
    if current < expected:
        return Check("database", "Database", State.FAILING, f"An update has not been applied (at {current}, needs {expected}).")
    return Check("database", "Database", State.OK, "Connected and up to date.")


def email_check(overdue: int, failed: int) -> Check:
    if overdue:
        return Check("email", "Email", State.FAILING, f"{overdue} waiting more than 15 minutes to be sent.")
    if failed:
        return Check("email", "Email", State.WARNING, f"{failed} could not be delivered in the last 7 days.")
    return Check("email", "Email", State.OK, "Nothing is stuck.")


def job_check(job: Job, succeeded: datetime | None, failed: datetime | None, now: datetime) -> Check:
    if failed and (succeeded is None or failed > succeeded):
        return Check(job.key, job.label, State.FAILING, "The last run failed. See Errors.")
    if succeeded is None:
        return Check(job.key, job.label, State.WARNING, "Has not run yet. Check that it is scheduled.")
    if now - succeeded > job.late_after:
        return Check(job.key, job.label, State.FAILING, "Has not run when it should have. Check that it is still scheduled.")
    return Check(job.key, job.label, State.OK, "Running on time.")


def error_check(open_faults: int) -> Check:
    if open_faults:
        return Check("errors", "Errors", State.WARNING, f"{open_faults} open on the Errors page.")
    return Check("errors", "Errors", State.OK, "None open.")
