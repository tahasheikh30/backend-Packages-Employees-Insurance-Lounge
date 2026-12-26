"""Files in and out: an upload read no further than its limit, and a stored document sent as a download."""
from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from fastapi import Response, UploadFile

from app.domain.files import MAX_FILE_BYTES, check_size


async def read_upload(file: UploadFile, what: str = "The file") -> bytes:
    """One byte past the limit is enough to refuse a file, so a huge one is never held in memory."""
    content = await file.read(MAX_FILE_BYTES + 1)
    check_size(content, what)
    return content


def document_response(meta: Mapping[str, Any], content: bytes) -> Response:
    """Always an attachment under a harmless name, never cached and never guessed at by the browser."""
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", str(meta["filename"]))[:100] or "document"
    return Response(
        content,
        media_type=str(meta["mime_type"]),
        headers={"Content-Disposition": f'attachment; filename="{safe}"', "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )
