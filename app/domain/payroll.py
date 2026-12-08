"""The deduction file (monthly MIS) that goes to a company's payroll team.

Every company has its own layout: which columns, in which order, with which titles and delimiter.
The set of fields is fixed here and never includes medical details or identity numbers. Text cells
that could run as a spreadsheet formula are neutralised, because HR opens these files in Excel.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

from app.domain.errors import ValidationFailed
from app.domain.money import Money

FIELDS: dict[str, str] = {
    "employee_no": "Employee ID",
    "employee_name": "Employee name",
    "department": "Department",
    "policy_number": "Policy number",
    "product": "Product",
    "plan": "Plan",
    "period": "Period",
    "amount": "Amount",
    "company": "Company",
}
NOT_TEXT = frozenset({"period", "amount"})
REQUIRED = ("employee_no", "amount")
DELIMITERS = frozenset({",", ";", "|", "\t"})
MAX_COLUMNS = 12
_DANGEROUS_START = ("=", "+", "-", "@", "\t", "\r")

DEFAULT_CONFIG: dict[str, Any] = {
    "delimiter": ",",
    "header": True,
    "columns": [{"field": f} for f in ("employee_no", "employee_name", "policy_number", "product", "period", "amount")],
}


def neutralise(cell: str) -> str:
    """A leading = + - @ (or tab or carriage return) makes Excel read the cell as a formula; a quote defuses it."""
    return "'" + cell if cell.startswith(_DANGEROUS_START) else cell


@dataclass(frozen=True)
class ExportRow:
    employee_no: str
    employee_name: str
    department: str
    policy_number: str
    product: str
    plan: str
    period: date
    amount: Money
    company: str

    def cell(self, field: str) -> str:
        if field == "amount":
            return f"{self.amount.amount:.2f}"
        if field == "period":
            return self.period.strftime("%Y-%m")
        return neutralise(str(getattr(self, field) or ""))


@dataclass(frozen=True)
class Column:
    field: str
    title: str


def _column(item: Any) -> Column:
    if not isinstance(item, Mapping) or set(item) - {"field", "title"}:
        raise ValidationFailed("Each column needs a field and may have a title")
    field = item.get("field")
    if not isinstance(field, str) or field not in FIELDS:
        raise ValidationFailed(f"Unknown column field; choose from {', '.join(FIELDS)}")
    title = item.get("title", FIELDS[field])
    if not isinstance(title, str) or not 1 <= len(title) <= 40 or any(ord(c) < 32 or ord(c) == 127 for c in title):
        raise ValidationFailed("A column title must be 1 to 40 printable characters")
    return Column(field, title)


def _columns(raw: Any) -> tuple[Column, ...]:
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_COLUMNS:
        raise ValidationFailed(f"A format needs 1 to {MAX_COLUMNS} columns")
    columns = tuple(_column(item) for item in raw)
    names = [c.field for c in columns]
    if len(set(names)) != len(names):
        raise ValidationFailed("A field can appear only once")
    missing = [f for f in REQUIRED if f not in names]
    if missing:
        raise ValidationFailed(f"A format must include: {', '.join(missing)}")
    return columns


@dataclass(frozen=True)
class PayrollFormat:
    delimiter: str
    header: bool
    columns: tuple[Column, ...]

    @classmethod
    def from_config(cls, config: Any) -> PayrollFormat:
        if not isinstance(config, Mapping) or set(config) - {"delimiter", "header", "columns"}:
            raise ValidationFailed("The format may only contain delimiter, header and columns")
        delimiter = config.get("delimiter", ",")
        if not isinstance(delimiter, str) or delimiter not in DELIMITERS:
            raise ValidationFailed("The delimiter must be a comma, semicolon, pipe or tab")
        header = config.get("header", True)
        if not isinstance(header, bool):
            raise ValidationFailed("header must be true or false")
        return cls(delimiter, header, _columns(config.get("columns")))

    def render(self, rows: Sequence[ExportRow]) -> bytes:
        out = io.StringIO()
        writer = csv.writer(out, delimiter=self.delimiter, lineterminator="\r\n")
        if self.header:
            writer.writerow([neutralise(c.title) for c in self.columns])
        for r in rows:
            writer.writerow([r.cell(c.field) for c in self.columns])
        return out.getvalue().encode("utf-8")

    @staticmethod
    def total(rows: Sequence[ExportRow]) -> Money:
        return sum((r.amount for r in rows), Money.of(0))
