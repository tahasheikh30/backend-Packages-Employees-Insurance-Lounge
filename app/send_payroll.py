"""Email each company's HR its deduction file when the schedule says so, from the command line (cron, every few minutes):
python -m app.send_payroll"""
from __future__ import annotations

import os
import sys

from app.config import Settings
from app.container import build_container
from app.domain.health import PAYROLL


def main() -> int:
    c = build_container(Settings.from_env(os.environ))
    companies = c.health.run_job(PAYROLL, c.payroll_schedule.run_due)
    c.notifications.deliver_due(limit=500)
    print(f"companies={companies}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
