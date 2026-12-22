"""One way to turn a response into plain JSON values, so a replayed (stored) response is identical to the original."""
from __future__ import annotations

from collections.abc import Mapping
from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID


def json_safe(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): json_safe(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [json_safe(v) for v in value]
    if isinstance(value, datetime):
        text = value.isoformat()
        return text[:-6] + "Z" if text.endswith("+00:00") else text
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, UUID | Decimal):
        return str(value)
    return value


def json_object(value: Mapping[str, Any]) -> dict[str, Any]:
    """`json_safe` for a whole response body, which is always an object."""
    return {str(k): json_safe(v) for k, v in value.items()}
