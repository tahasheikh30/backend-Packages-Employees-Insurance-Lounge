"""Choices a person saves on their account: how the portal looks and which emails they want. They follow the person to every device.

Only these exist. A stored value that is not one of the allowed ones (an old or damaged row) is ignored
and the default is used, so a bad row can never break sign-in."""
from __future__ import annotations

from typing import Any

from app.domain.notifications import CHOICE_KEYS

CHOICES: dict[str, tuple[Any, ...]] = {
    "theme": ("system", "light", "dark"),
    "density": ("comfortable", "compact"),
    "text_size": ("normal", "large"),
    "animations": (True, False),
    **{key: (True, False) for key in CHOICE_KEYS},
}
DEFAULTS: dict[str, Any] = {"theme": "system", "density": "comfortable", "text_size": "normal", "animations": True,
                            **dict.fromkeys(CHOICE_KEYS, True)}


def _valid(key: str, value: Any) -> bool:
    # bool is checked by type so that 1 and 0 never pass for True and False.
    if isinstance(DEFAULTS[key], bool):
        return isinstance(value, bool)
    return isinstance(value, str) and value in CHOICES[key]


def merged(stored: dict[str, Any] | None, patch: dict[str, Any]) -> dict[str, Any]:
    """The stored choices with the patch applied on top of the defaults. Invalid stored values are dropped."""
    out = dict(DEFAULTS)
    for source in (stored or {}, patch):
        out.update({key: value for key, value in source.items() if key in CHOICES and _valid(key, value)})
    return out
