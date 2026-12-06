"""Reads the employee-master workbook safely.

Defences: size cap, must really be a zip, zip-bomb checks (entries, total and per-entry expansion)
before anything is parsed, XML entity attacks blocked by defusedxml (installed, so openpyxl uses it),
row and column caps, and every parser error becomes a clean ValidationFailed instead of a 500."""
from __future__ import annotations

import io
import zipfile
from typing import Any

from openpyxl import load_workbook

from app.domain.employee_master import canonical_header
from app.domain.errors import ValidationFailed

MAX_BYTES = 10 * 1024 * 1024
MAX_ENTRIES = 200
MAX_UNCOMPRESSED = 100 * 1024 * 1024
MAX_RATIO = 200
MAX_ROWS = 5000
MAX_COLUMNS = 40


class ExcelReader:
    def read_rows(self, data: bytes) -> list[dict[str, Any]]:
        if not data:
            raise ValidationFailed("The file is empty")
        if len(data) > MAX_BYTES:
            raise ValidationFailed("The file is larger than 10 MB")
        if not data.startswith(b"PK"):
            raise ValidationFailed("Upload an Excel .xlsx file")
        self._check_zip(data)
        try:
            wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
            try:
                return self._rows(wb.worksheets[0]) if wb.worksheets else []
            finally:
                wb.close()
        except ValidationFailed:
            raise
        except Exception as exc:                                   # noqa: BLE001 - any parser failure is a bad file
            raise ValidationFailed("The file could not be read as an Excel workbook") from exc

    @staticmethod
    def _check_zip(data: bytes) -> None:
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                infos = z.infolist()
                if len(infos) > MAX_ENTRIES:
                    raise ValidationFailed("The workbook has too many parts")
                total = 0
                for i in infos:
                    total += i.file_size
                    if i.file_size > 1024 * 1024 and i.compress_size and i.file_size / i.compress_size > MAX_RATIO:
                        raise ValidationFailed("The workbook is not a normal Excel file")
                if total > MAX_UNCOMPRESSED:
                    raise ValidationFailed("The workbook is too large when unpacked")
        except zipfile.BadZipFile as exc:
            raise ValidationFailed("Upload an Excel .xlsx file") from exc

    @staticmethod
    def _rows(ws: Any) -> list[dict[str, Any]]:
        it = ws.iter_rows(values_only=True)
        header = next(it, None)
        if header is None:
            return []
        keys = [canonical_header(h) for h in header[:MAX_COLUMNS]]
        if not any(keys):
            raise ValidationFailed("The first row must contain column headings")
        out: list[dict[str, Any]] = []
        for values in it:
            if values is None or all(v is None or str(v).strip() == "" for v in values):
                continue
            if len(out) >= MAX_ROWS:
                raise ValidationFailed(f"The file has more than {MAX_ROWS} rows; split it")
            out.append({k: v for k, v in zip(keys, values, strict=False) if k})
        return out
