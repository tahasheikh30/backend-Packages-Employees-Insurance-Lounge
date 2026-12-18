"""One-page PDF summary of a request, built in memory from the same summary the email body shows."""
from __future__ import annotations

import io
from collections.abc import Mapping
from typing import Any
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle


def request_summary_pdf(summary: Mapping[str, Any]) -> bytes:
    styles = getSampleStyleSheet()
    out = io.BytesIO()
    doc = SimpleDocTemplate(out, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=16 * mm, bottomMargin=16 * mm,
                            title="Insurance request summary", author="Insurance Lounge")
    story: list[Any] = [Paragraph("New insurance request", styles["Title"]),
                        Paragraph(escape(str(summary["title"])), styles["Heading3"]),
                        Paragraph("Reference: " + escape(str(summary["reference"])), styles["Normal"])]
    if summary.get("confidential"):
        story.append(Paragraph("<b>CONFIDENTIAL: contains the CNIC, dates of birth, contact and customer details. Do not forward.</b>",
                  styles["Normal"]))
    story.append(Spacer(1, 6 * mm))
    for title, rows in summary["sections"]:
        story.append(Paragraph(escape(str(title)), styles["Heading2"]))
        table = Table([[Paragraph(escape(str(k)), styles["Normal"]), Paragraph(escape(str(v)), styles["Normal"])] for k, v in rows],
                      colWidths=[52 * mm, 118 * mm])
        table.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.lightgrey),
                                   ("TEXTCOLOR", (0, 0), (0, -1), colors.grey)]))
        story += [table, Spacer(1, 4 * mm)]
    story.append(Paragraph("Automatic message from the Insurance Lounge.",
                           styles["Italic"]))
    doc.build(story)
    return out.getvalue()
