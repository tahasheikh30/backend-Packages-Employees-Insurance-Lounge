"""The PDF that goes to the underwriter with a new request, built in memory from the request summary.

Sections are placed by title: "Requested plan" becomes the plan panel, "Employee", "Identity" and "Contact and customer
profile" share one Employee details box, the details entered get their own box and the people covered a table. A section
or row the layout does not know is still printed (in a box of its own or after the plan panel), so no field is ever
dropped. Layout only; what goes in is decided by app.domain.request_summary."""

from __future__ import annotations

import io
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas as cv
from reportlab.platypus import BaseDocTemplate, Flowable, Frame, KeepTogether, PageTemplate, Paragraph, Spacer, Table, TableStyle

from app.domain.request_summary import NOT_ON_RECORD

_ASSETS = Path(__file__).parent / "assets"
_PACKAGES, _IGI = str(_ASSETS / "packages-logo.png"), str(_ASSETS / "igi-logo.png")

NAVY, NAVY2, SKY = colors.HexColor("#0E2038"), colors.HexColor("#1B4673"), colors.HexColor("#2FA4E7")
INK, MUTED, FAINT, LINE = colors.HexColor("#14263D"), colors.HexColor("#6B7C93"), colors.HexColor("#9AA8BA"), colors.HexColor("#DCE4EE")
CARD, PALE = colors.HexColor("#F5F8FC"), colors.HexColor("#9DB4CF")
W, H = A4
MX = 18 * mm
CW = W - 2 * MX

PLAN, EMPLOYEE, IDENTITY, CONTACT, DETAILS, COVERED = (
    "Requested plan",
    "Employee",
    "Identity",
    "Contact and customer profile",
    "Details entered",
    "Also covered",
)
_PLAN_LABELS = {"Product", "Plan", "Provider", "Submitted", "Premium", "Contribution", "Takaful model", "Employee discount",
                "Payroll deduction", "Payroll consent given"}
_STRIP_LABELS = {"Name", "Employee number", "Work email"}


def _style(name: str, **kw: Any) -> ParagraphStyle:
    base: dict[str, Any] = {"fontName": "Helvetica", "fontSize": 9.5, "leading": 13, "textColor": INK}
    base.update(kw)
    return ParagraphStyle(name, **base)


LBL = _style("lbl", fontSize=6.8, leading=9, textColor=MUTED, fontName="Helvetica-Bold")
VAL = _style("val", fontSize=9.6, leading=12.5, fontName="Helvetica-Bold")
VAL_GAP = _style("valgap", fontSize=9.6, leading=12.5, textColor=FAINT)
H2 = _style("h2", fontName="Helvetica-Bold", fontSize=13.5, leading=17)
SUB = _style("sub", fontSize=8.2, leading=11, textColor=MUTED)
GROUP = _style("grp", fontName="Helvetica-Bold", fontSize=7.2, leading=10, textColor=SKY)


def _t(value: Any) -> str:
    return escape(str(value))


def _heading(title: str, sub: str, n: int) -> Table:
    tile = Paragraph(f"{n:02d}", _style("n", fontName="Helvetica-Bold", fontSize=9, leading=11, textColor=colors.white, alignment=1))
    t = Table([[tile, [Paragraph(_t(title), H2), Paragraph(_t(sub), SUB)]]], colWidths=[9 * mm, CW - 9 * mm])
    t.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (0, 0), SKY),
                ("ROUNDEDCORNERS", [5, 5, 5, 5]),
                ("LEFTPADDING", (1, 0), (1, 0), 9),
                ("TOPPADDING", (0, 0), (0, 0), 7),
                ("BOTTOMPADDING", (0, 0), (0, 0), 7),
                ("TOPPADDING", (1, 0), (1, 0), 0),
                ("BOTTOMPADDING", (1, 0), (1, 0), 0),
                ("LEFTPADDING", (0, 0), (0, 0), 0),
                ("RIGHTPADDING", (0, 0), (0, 0), 0),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ]
        )
    )
    return t


def _cell(label: str, value: Any) -> list[Paragraph]:
    gap = value in (None, "") or value == NOT_ON_RECORD
    return [Paragraph(_t(label).upper(), LBL), Paragraph(_t(NOT_ON_RECORD if gap else value), VAL_GAP if gap else VAL)]


def _grid(pairs: Sequence[Sequence[Any]], cols: int = 3) -> Table:
    rows = []
    for i in range(0, len(pairs), cols):
        chunk = pairs[i : i + cols]
        rows.append([_cell(*p) for p in chunk] + [""] * (cols - len(chunk)))
    t = Table(rows, colWidths=[(CW - 12 * mm) / cols] * cols)
    t.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("TOPPADDING", (0, 0), (-1, -1), 3),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 8),
            ]
        )
    )
    return t


def _group(title: str, pairs: Sequence[Sequence[Any]]) -> Table:
    t = Table([[Paragraph(_t(title).upper(), GROUP)], [_grid(pairs)]], colWidths=[CW - 12 * mm])
    t.setStyle(
        TableStyle(
            [
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                ("TOPPADDING", (0, 0), (-1, -1), 1),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 1),
                ("LINEBELOW", (0, 0), (0, 0), 0.6, LINE),
            ]
        )
    )
    return t


def _box(rows: Sequence[Any]) -> Table:
    """One bordered box holding every row; it splits between rows if it ever has to."""
    t = Table([[r] for r in rows], colWidths=[CW], splitByRow=1)
    t.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), colors.white),
                ("BOX", (0, 0), (-1, -1), 0.8, LINE),
                ("ROUNDEDCORNERS", [8, 8, 8, 8]),
                ("LEFTPADDING", (0, 0), (-1, -1), 6 * mm),
                ("RIGHTPADDING", (0, 0), (-1, -1), 6 * mm),
                ("TOPPADDING", (0, 0), (-1, -1), 2.5 * mm),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 1.5 * mm),
                ("TOPPADDING", (0, 0), (-1, 0), 4 * mm),
                ("BOTTOMPADDING", (0, -1), (-1, -1), 3 * mm),
            ]
        )
    )
    return t


def _gradient(c: cv.Canvas, x: float, y: float, w: float, h: float, c1: Any, c2: Any, radius: float = 0) -> None:
    c.saveState()
    p = c.beginPath()
    if radius:
        p.roundRect(x, y, w, h, radius)
    else:
        p.rect(x, y, w, h)
    c.clipPath(p, stroke=0, fill=0)
    c.linearGradient(x, y + h, x + w, y, (c1, c2))
    c.restoreState()


class _Hero(Flowable):  # type: ignore[misc]
    """The plan panel: a gradient rounded rectangle with soft arcs behind a transparent table."""

    def __init__(self, inner: Table) -> None:
        super().__init__()
        self.inner = inner
        self.w = self.h = 0.0

    def wrap(self, availWidth: float, availHeight: float) -> tuple[float, float]:  # noqa: N803 - reportlab's names
        self.w, self.h = self.inner.wrap(availWidth, availHeight)
        return self.w, self.h

    def draw(self) -> None:
        c = self.canv
        _gradient(c, 0, 0, self.w, self.h, NAVY, colors.HexColor("#1D4672"), 10)
        c.saveState()
        p = c.beginPath()
        p.roundRect(0, 0, self.w, self.h, 10)
        c.clipPath(p, stroke=0, fill=0)
        c.setStrokeColor(colors.Color(1, 1, 1, alpha=0.07))
        c.setLineWidth(1)
        for r in (22, 34, 46):
            c.circle(self.w - 6 * mm, self.h - 4 * mm, r * mm, stroke=1, fill=0)
        c.setFillColor(SKY)
        c.rect(0, 0, 2.2 * mm, self.h, stroke=0, fill=1)
        c.restoreState()
        self.inner.drawOn(c, 0, 0)


def _plan_panel(rows: Mapping[str, str]) -> _Hero:
    small = _style("sw", fontSize=7.2, leading=10, textColor=PALE, fontName="Helvetica-Bold")
    soft = _style("soft", fontSize=8.5, textColor=colors.HexColor("#B9CBE0"))
    big = _style("big", fontName="Helvetica-Bold", fontSize=22, leading=26, textColor=colors.white)
    name = _style("nw", fontName="Helvetica-Bold", fontSize=14, leading=18, textColor=colors.white)
    val = _style("vw", fontName="Helvetica-Bold", fontSize=11.5, leading=15, textColor=colors.white)
    word = "Contribution" if "Contribution" in rows else "Premium"
    amount, _, rest = rows.get(word, NOT_ON_RECORD).partition(" per ")
    left: list[Any] = [Paragraph(_t(rows.get("Product", "")).upper(), small), Paragraph(_t(rows.get("Plan", "")), name)]
    if rows.get("Provider"):
        left += [Spacer(1, 3), Paragraph(_t(rows["Provider"]), soft)]
    premium = [Paragraph(word.upper(), small), Paragraph(_t(amount), big)]
    if rest:
        premium.append(Paragraph(_t(f"per {rest}, deducted from payroll"), soft))
    consent = "Given" if rows.get("Payroll consent given") == "Yes" else "Not given"
    stats = [
        ("EMPLOYEE DISCOUNT", rows.get("Employee discount", "")),
        ("PAYROLL DEDUCTION", rows.get("Payroll deduction", "").capitalize()),
        ("PAYROLL CONSENT", consent),
    ]
    right = Table([[[Paragraph(label, small), Paragraph(_t(value), val)] for label, value in stats]], colWidths=[30 * mm, 33 * mm, 30 * mm])
    right.setStyle(TableStyle([("LEFTPADDING", (0, 0), (-1, -1), 0), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    t = Table([[left, premium], [right, ""]], colWidths=[CW * 0.5, CW * 0.5])
    t.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 8 * mm),
                ("RIGHTPADDING", (0, 0), (-1, -1), 7 * mm),
                ("TOPPADDING", (0, 0), (-1, 0), 5 * mm),
                ("TOPPADDING", (0, 1), (-1, 1), 3 * mm),
                ("BOTTOMPADDING", (0, 1), (-1, 1), 4.5 * mm),
                ("SPAN", (0, 1), (1, 1)),
                ("LINEABOVE", (0, 1), (-1, 1), 0.5, colors.Color(1, 1, 1, alpha=0.18)),
            ]
        )
    )
    return _Hero(t)


def _person_strip(name: str, number: str, email: str) -> Table:
    initials = "".join(w[0] for w in name.split()[:2]).upper() or "?"
    avatar = Table(
        [[Paragraph(_t(initials), _style("av", fontName="Helvetica-Bold", fontSize=13, leading=15, textColor=colors.white, alignment=1))]],
        colWidths=[13 * mm],
        rowHeights=[13 * mm],
    )
    avatar.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), SKY),
                ("ROUNDEDCORNERS", [20, 20, 20, 20]),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 0),
            ]
        )
    )
    line = "  |  ".join(x for x in ((f"Employee {number}" if number else ""), email) if x)
    who = [Paragraph(_t(name), _style("pn", fontName="Helvetica-Bold", fontSize=13, leading=16)), Paragraph(_t(line), SUB)]
    t = Table([[avatar, who]], colWidths=[17 * mm, CW - 17 * mm - 12 * mm])
    t.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("TOPPADDING", (0, 0), (-1, -1), 0),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
            ]
        )
    )
    return t


def _covered_table(people: Sequence[Mapping[str, str]]) -> Table:
    head = _style("hd", fontName="Helvetica-Bold", fontSize=7, leading=9, textColor=colors.white)
    data: list[list[Paragraph]] = [[Paragraph(h, head) for h in ("RELATIONSHIP", "NAME", "AGE", "DATE OF BIRTH")]]
    for p in people:
        data.append(
            [
                Paragraph(_t(p.get("relation", "")), _style("r0")),
                Paragraph(_t(p.get("name") or NOT_ON_RECORD), _style("r1", fontName="Helvetica-Bold")),
                Paragraph(_t(p.get("age", "")), _style("r2")),
                Paragraph(_t(p.get("dob", "")), _style("r3")),
            ]
        )
    t = Table(data, colWidths=[CW * 0.25, CW * 0.37, CW * 0.14, CW * 0.24], repeatRows=1)
    t.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), NAVY),
                ("ROUNDEDCORNERS", [6, 6, 6, 6]),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, CARD]),
                ("BOX", (0, 0), (-1, -1), 0.6, LINE),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                ("LEFTPADDING", (0, 0), (-1, -1), 10),
            ]
        )
    )
    return t


class _Numbered(cv.Canvas):  # type: ignore[misc]
    def __init__(self, *a: Any, **k: Any) -> None:
        super().__init__(*a, **k)
        self._pages: list[dict[str, Any]] = []

    def showPage(self) -> None:  # noqa: N802
        self._pages.append(dict(self.__dict__))
        self._startPage()

    def save(self) -> None:
        total = len(self._pages)
        for state in self._pages:
            self.__dict__.update(state)
            self.setStrokeColor(LINE)
            self.setLineWidth(0.5)
            self.line(MX, 15 * mm, W - MX, 15 * mm)
            self.setFont("Helvetica", 7.5)
            self.setFillColor(MUTED)
            self.drawString(MX, 9.5 * mm, "Employees Insurance Lounge  |  Automatic message  |  Confidential")
            self.drawRightString(W - MX, 9.5 * mm, f"Page {self._pageNumber} of {total}")
            super().showPage()
        super().save()


def _first_page(c: cv.Canvas, title: str, product: str, plan: str, reference: str, submitted: str) -> None:
    band = 62 * mm
    c.saveState()
    _gradient(c, 0, H - band, W, band, NAVY, NAVY2)
    c.setStrokeColor(colors.Color(1, 1, 1, alpha=0.07))
    c.setLineWidth(1.2)
    for r in (34, 50, 66, 82, 98):
        c.circle(W - 4 * mm, H + 6 * mm, r * mm, stroke=1, fill=0)
    c.setFillColor(SKY)
    c.rect(0, H - band - 1.4 * mm, W * 0.62, 1.4 * mm, stroke=0, fill=1)
    c.setFillColor(colors.HexColor("#7FD0F7"))
    c.rect(W * 0.62, H - band - 1.4 * mm, W * 0.38, 1.4 * mm, stroke=0, fill=1)
    bx, by = MX, H - 25 * mm  # white badge holding both logos
    c.setFillColor(colors.white)
    c.roundRect(bx, by, 44 * mm, 15 * mm, 3 * mm, stroke=0, fill=1)
    c.drawImage(_PACKAGES, bx + 3.5 * mm, by + 1.6 * mm, width=11.4 * mm, height=11.4 * mm * 108 / 124)
    c.setStrokeColor(LINE)
    c.setLineWidth(0.6)
    c.line(bx + 19.5 * mm, by + 3 * mm, bx + 19.5 * mm, by + 12 * mm)
    c.drawImage(_IGI, bx + 23.5 * mm, by + 1.8 * mm, width=17.5 * mm, height=17.5 * mm * 108 / 176)
    c.setFillColor(PALE)
    c.setFont("Helvetica-Bold", 7)
    c.drawRightString(W - MX, H - 14 * mm, "EMPLOYEES INSURANCE LOUNGE")
    c.setFont("Helvetica", 7.5)
    c.drawRightString(W - MX, H - 18.5 * mm, "Underwriting request")
    c.setFillColor(colors.white)
    c.setFont("Helvetica-Bold", 27)
    c.drawString(MX, H - 35 * mm, "New insurance request")
    label = f"{product}  |  {plan}".upper() if product and plan else title.upper()
    c.setFont("Helvetica-Bold", 7.6)
    pill = min(c.stringWidth(label, "Helvetica-Bold", 7.6) + 8 * mm, CW)
    c.setFillColor(SKY)
    c.roundRect(MX, H - 43.5 * mm, pill, 6.2 * mm, 3.1 * mm, stroke=0, fill=1)
    c.setFillColor(NAVY)
    c.drawString(MX + 4 * mm, H - 41.5 * mm, label[:90])

    def chip(x: float, width: float, caption: str, value: str, size: float) -> None:
        c.setFillColor(colors.Color(1, 1, 1, alpha=0.10))
        c.roundRect(x, H - 58 * mm, width, 11 * mm, 2.4 * mm, stroke=0, fill=1)
        c.setFillColor(PALE)
        c.setFont("Helvetica-Bold", 6.5)
        c.drawString(x + 3.5 * mm, H - 58 * mm + 7 * mm, caption)
        c.setFillColor(colors.white)
        c.setFont("Helvetica-Bold", size)
        c.drawString(x + 3.5 * mm, H - 58 * mm + 2.8 * mm, value)

    chip(MX, 92 * mm, "REFERENCE", reference, 8.6)
    chip(MX + 96 * mm, 56 * mm, "SUBMITTED", submitted, 9.5)
    c.restoreState()


def _later_page(c: cv.Canvas, reference: str) -> None:
    c.saveState()
    c.drawImage(_PACKAGES, MX, H - 15 * mm, width=5.6 * mm, height=4.9 * mm)
    c.drawImage(_IGI, MX + 8 * mm, H - 15 * mm, width=7.9 * mm, height=4.85 * mm)
    c.setFont("Helvetica-Bold", 8.5)
    c.setFillColor(NAVY)
    c.drawString(MX + 19 * mm, H - 12.5 * mm, "Employees Insurance Lounge")
    c.setFont("Helvetica", 8)
    c.setFillColor(MUTED)
    c.drawRightString(W - MX, H - 12 * mm, f"New insurance request  |  {reference}"[:80])
    c.setStrokeColor(LINE)
    c.line(MX, H - 17.5 * mm, W - MX, H - 17.5 * mm)
    c.restoreState()


def _rows(sections: Sequence[Sequence[Any]], title: str) -> list[tuple[str, str]]:
    return [(str(k), str(v)) for t, rows in sections if t == title for k, v in rows if (k, v) != ("None", "-")]


def _employee_rows(sections: Sequence[Sequence[Any]]) -> list[Any]:
    by_label = dict(_rows(sections, EMPLOYEE))
    rows: list[Any] = [_person_strip(by_label.get("Name", ""), by_label.get("Employee number", ""), by_label.get("Work email", ""))]
    for title, label in ((EMPLOYEE, "Work"), (IDENTITY, "Identity"), (CONTACT, "Contact and customer profile")):
        pairs = [(k, v) for k, v in _rows(sections, title) if not (title == EMPLOYEE and k in _STRIP_LABELS)]
        if pairs:
            rows.append(_group(label, pairs))
    return rows


def request_summary_pdf(summary: Mapping[str, Any]) -> bytes:
    sections = summary["sections"]
    known = {PLAN, EMPLOYEE, IDENTITY, CONTACT, DETAILS, COVERED}
    plan = dict(_rows(sections, PLAN))
    reference, submitted = str(summary["reference"]), plan.get("Submitted", "")
    out = io.BytesIO()
    doc = BaseDocTemplate(
        out,
        pagesize=A4,
        leftMargin=MX,
        rightMargin=MX,
        topMargin=22 * mm,
        bottomMargin=22 * mm,
        title="New insurance request",
        author="Employees Insurance Lounge",
    )
    first = Frame(MX, 22 * mm, CW, H - 22 * mm - 70 * mm, leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0, id="first")
    later = Frame(MX, 22 * mm, CW, H - 22 * mm - 24 * mm, leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0, id="later")
    doc.addPageTemplates(
        [
            PageTemplate(
                id="first",
                frames=[first],
                autoNextPageTemplate="later",
                onPage=lambda c, d: _first_page(
                    c, str(summary["title"]), plan.get("Product", ""), plan.get("Plan", ""), reference, submitted
                ),
            ),
            PageTemplate(id="later", frames=[later], onPage=lambda c, d: _later_page(c, reference)),
        ]
    )
    story: list[Any] = []
    n = 0

    def section(title: str, sub: str, body: Any) -> None:
        nonlocal n
        n += 1
        items = body if isinstance(body, list) else [body]
        story.extend([KeepTogether([_heading(title, sub, n), Spacer(1, 3 * mm), *items]), Spacer(1, 7 * mm)])

    if plan:
        story_plan: list[Any] = [_plan_panel(plan)]
        extra = [(k, v) for k, v in plan.items() if k not in _PLAN_LABELS]
        if extra:
            story_plan += [Spacer(1, 2 * mm), _box([_grid(extra)])]
        section("Requested plan", "What the employee has asked for", story_plan)
    section("Employee details", "Work details, identity and the customer details held in SAP", _box(_employee_rows(sections)))
    details = _rows(sections, DETAILS)
    if details:
        section(str(summary.get("details_title") or DETAILS), "Entered by the employee", _box([_grid(details)]))
    people = summary.get("covered")
    if not people:
        people = [{"relation": k, "name": "", "age": v, "dob": ""} for k, v in _rows(sections, COVERED) if k != "None"]
    if people:
        section("Also covered", "Family members on this request", _covered_table(people))
    for title, pairs in sections:  # anything the layout has no place for
        if title not in known and pairs:
            section(str(title), "Further details", _box([_grid(pairs)]))
    doc.build(story, canvasmaker=_Numbered)
    return out.getvalue()
