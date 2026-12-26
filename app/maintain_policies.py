"""Expire ended policies and send renewal reminders, from the command line (cron, once a day): python -m app.maintain_policies"""
from __future__ import annotations

import os
import sys

from app.config import Settings
from app.container import build_container
from app.domain.health import MAINTENANCE


def main() -> int:
    c = build_container(Settings.from_env(os.environ))
    done = c.health.run_job(MAINTENANCE, c.policy_lifecycle.run_daily)
    c.notifications.deliver_due(limit=500)
    print(f"expired={done['expired']} reminded={done['reminded']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
