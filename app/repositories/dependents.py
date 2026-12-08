from __future__ import annotations

from datetime import date
from typing import Any
from uuid import UUID

from app.repositories.base import Repository

_COLS = "id, person_id, relation, full_name, date_of_birth, id_number_last4, is_active"


class DependentRepository(Repository):
    def list(self, person_id: UUID, *, include_inactive: bool = False) -> list[dict[str, Any]]:
        extra = "" if include_inactive else " AND is_active"
        return self._all(f"SELECT {_COLS} FROM dependents WHERE person_id=%s{extra} ORDER BY relation, date_of_birth", (person_id,))  # nosec B608 - fixed fragments only, values bound; see tests/test_sql_safety.py

    def get(self, person_id: UUID, dependent_id: UUID, *, for_update: bool = False) -> dict[str, Any] | None:
        suffix = " FOR UPDATE" if for_update else ""
        return self._one(f"SELECT {_COLS} FROM dependents WHERE person_id=%s AND id=%s{suffix}", (person_id, dependent_id))  # nosec B608 - fixed fragments only, values bound; see tests/test_sql_safety.py

    def get_many(self, person_id: UUID, ids: list[UUID]) -> list[dict[str, Any]]:
        if not ids:
            return []
        return self._all(f"SELECT {_COLS} FROM dependents WHERE person_id=%s AND is_active AND id = ANY(%s::uuid[])", (person_id, ids))  # nosec B608 - fixed fragments only, values bound; see tests/test_sql_safety.py

    def count_active(self, person_id: UUID) -> int:
        return self._scalar("SELECT count(*) FROM dependents WHERE person_id=%s AND is_active", (person_id,))

    def create(
        self,
        *,
        person_id: UUID,
        relation: str,
        full_name: str,
        dob: date,
        id_enc: bytes | None,
        id_bidx: bytes | None,
        id_last4: str | None,
    ) -> UUID:
        return self._scalar(
            "INSERT INTO dependents (person_id, relation, full_name, date_of_birth, id_number_enc, id_number_bidx, id_number_last4) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id",
            (person_id, relation, full_name, dob, id_enc, id_bidx, id_last4),
        )

    def update(self, dependent_id: UUID, fields: dict[str, Any]) -> None:
        allowed = {"full_name", "date_of_birth", "relation", "id_number_enc", "id_number_bidx", "id_number_last4"}
        cols = [k for k in fields if k in allowed]
        if cols:
            sets = ", ".join(f"{c}=%s" for c in cols)
            self._exec(f"UPDATE dependents SET {sets} WHERE id=%s", [fields[c] for c in cols] + [dependent_id])  # nosec B608 - fixed fragments only, values bound; see tests/test_sql_safety.py

    def deactivate(self, dependent_id: UUID) -> None:
        self._exec("UPDATE dependents SET is_active=false WHERE id=%s", (dependent_id,))

    def has_open_application(self, dependent_id: UUID) -> bool:
        return bool(
            self._scalar(
                "SELECT 1 FROM application_members m JOIN applications a ON a.id=m.application_id "
                "WHERE m.dependent_id=%s AND a.status NOT IN ('rejected','withdrawn') LIMIT 1",
                (dependent_id,),
            )
        )

    def person(self, person_id: UUID) -> dict[str, Any] | None:
        return self._one("SELECT id, full_name, date_of_birth, gender FROM persons WHERE id=%s", (person_id,))
