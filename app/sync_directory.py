"""Run one directory sync from the command line (for cron or a scheduler): python -m app.sync_directory"""
from __future__ import annotations

import os
import sys

from app.config import Settings
from app.container import build_container


def main() -> int:
    c = build_container(Settings.from_env(os.environ))
    if c.directory_sync is None:
        print("SuccessFactors is not configured (SF_* settings)", file=sys.stderr)
        return 2
    run = c.directory_sync.run("schedule")
    print(f"{run['status']}: fetched={run['fetched']} created={run['created']} updated={run['updated']} "
          f"deactivated={run['deactivated']} rejected={run['rejected']}")
    return 0 if run["status"] == "succeeded" else 1


if __name__ == "__main__":
    sys.exit(main())
