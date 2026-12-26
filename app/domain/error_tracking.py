"""What is kept about a failure. An error message can carry whatever a person typed, so nothing is kept as received:
a server error keeps its type and the lines of our own code, never its text; what a browser sends is cleaned first."""
from __future__ import annotations

import hashlib
import re
import traceback
from dataclasses import dataclass
from enum import StrEnum

MESSAGE_LIMIT = 300
FRAMES_KEPT = 12


class Source(StrEnum):
    SERVER = "server"
    BROWSER = "browser"


@dataclass(frozen=True)
class ErrorEvent:
    source: Source
    kind: str          # the error's type
    message: str       # already cleaned
    location: str      # the request or page it happened on
    stack: str         # file and line only
    fingerprint: str   # the same fault always gives the same one, so repeats are counted rather than listed


_CLEAN: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\"[^\"]*\"?"), '"…"'),                                  # quoted text is usually somebody's data
    (re.compile(r"[^\s@\"'<>]+@[^\s@\"'<>]+"), "[email]"),
    (re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"), "{id}"),
    (re.compile(r"[A-Za-z0-9_\-+/=]{24,}"), "[token]"),
    (re.compile(r"\d[\d\- ]{2,}\d"), "#"),                                # CNIC, phone, account and policy numbers
)
_KIND = re.compile(r"[A-Za-z][A-Za-z0-9_.]{0,79}")
_BROWSER_FRAME = re.compile(r"([A-Za-z0-9_.\-]{1,80}\.(?:m?js|tsx?)):(\d{1,7}):(\d{1,7})")
_BUILD_HASH = re.compile(r"-[A-Za-z0-9_\-]{8}(?=\.m?js$)")
_WORD = re.compile(r"[a-z][a-z\-_]{0,40}")


def scrub(text: str) -> str:
    for pattern, replacement in _CLEAN:
        text = pattern.sub(replacement, text)
    return " ".join(text.split())[:MESSAGE_LIMIT]


def page_of(path: str) -> str:
    """The page's address with anything that is not a plain word (an id, a number, a name in capitals) left out."""
    parts = path.split("?", 1)[0].split("#", 1)[0].split("/")[:8]
    return "/".join(p if not p or _WORD.fullmatch(p) else "{id}" for p in parts) or "/"


def _fingerprint(*parts: str) -> str:
    return hashlib.sha256("|".join(parts).encode()).hexdigest()


def from_exception(exc: BaseException, location: str, message: str = "") -> ErrorEvent:
    frames = traceback.extract_tb(exc.__traceback__)
    ours = [f for f in frames if "/app/" in f.filename and "site-packages" not in f.filename] or frames[-3:]
    short = [(f.filename.rsplit("/app/", 1)[-1], f.lineno, f.name) for f in ours[-FRAMES_KEPT:]]
    kind = type(exc).__name__
    top = f"{short[-1][0]}:{short[-1][2]}" if short else ""
    return ErrorEvent(Source.SERVER, kind, message, location[:200],
                      "\n".join(f"{file}:{line} in {name}" for file, line, name in short),
                      _fingerprint(Source.SERVER, kind, location, top))


def from_browser(kind: str, message: str, stack: str, page: str) -> ErrorEvent:
    kind = kind if _KIND.fullmatch(kind) else "Error"
    message, location = scrub(message), page_of(page)
    frames = [f"{_BUILD_HASH.sub('', file)}:{line}:{column}" for file, line, column in _BROWSER_FRAME.findall(stack)[:FRAMES_KEPT]]
    return ErrorEvent(Source.BROWSER, kind, message, location, "\n".join(frames),
                      _fingerprint(Source.BROWSER, kind, message, location))
