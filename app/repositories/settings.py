"""Settings an administrator changes in the portal. A row present means "use this" (empty means off); no row means the environment value."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from app.repositories.base import Repository


class SettingsRepository(Repository):
    def all(self) -> dict[str, str]:
        return {r["key"]: r["value"] for r in self._all("SELECT key, value FROM system_settings")}

    def set(self, key: str, value: str, user_id: UUID, now: datetime) -> None:
        self._exec(
            "INSERT INTO system_settings (key, value, updated_by, updated_at) VALUES (%s,%s,%s,%s) "
            "ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value, updated_by=EXCLUDED.updated_by, updated_at=EXCLUDED.updated_at",
            (key, value, user_id, now),
        )
