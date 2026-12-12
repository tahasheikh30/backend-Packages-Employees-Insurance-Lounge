"""Display choices a person saves on their account. They follow the person to every device.

Only these four exist. A stored value that is not one of the allowed ones (an old or damaged row) is ignored
and the default is used, so a bad row can never break sign-in."""
from __future__ import annotations

from typing import Any

CHOICES: dict[str, tuple[Any, ...]] = {
    "theme": ("system", "light", "dark"),
    "density": ("comfortable", "compact"),
    "text_size": ("normal", "large"),
    "animations": (True, False),
}
DEFAULTS: dict[str, Any] = {"theme": "system", "density": "comfortable", "text_size": "normal", "animations": True}


def _valid(key: str, value: Any) -> bool:
    # bool is checked by type so that 1 and 0 never pass for True and False.
    if key == "animations":
        return isinstance(value, bool)
    return isinstance(value, str) and value in CHOICES[key]


def merged(stored: dict[str, Any] | None, patch: dict[str, Any]) -> dict[str, Any]:
    """The stored choices with the patch applied on top of the defaults. Invalid stored values are dropped."""
    out = dict(DEFAULTS)
    for source in (stored or {}, patch):
        for key, value in source.items():
            if key in CHOICES and _valid(key, value):
                out[key] = value
    return out
