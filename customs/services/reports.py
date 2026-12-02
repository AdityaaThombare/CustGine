"""Downloadable PDFs: shipment summary, assessment statement, payment receipt.
Content is built only from records the caller may already see. Sandbox
payments are stamped clearly so they cannot be mistaken for real receipts."""
import io

from django.utils import timezone
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from customs.services import duty

STYLES = getSampleStyleSheet()


def _table(rows, widths=None, header=True):
    t = Table(rows, colWidths=widths, repeatRows=1 if header else 0)
    style = [("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#b8c2cc")), ("FONTSIZE", (0, 0), (-1, -1), 8.5),
             ("VALIGN", (0, 0), (-1, -1), "TOP")]
    if header:
        style += [("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e8eef5")), ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold")]
    t.setStyle(TableStyle(style))
    return t


def _build(title, story_fn):
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=16 * mm, bottomMargin=16 * mm,
                            title=title, author="Customs Clearance Engine")
    story = [Paragraph(title, STYLES["Title"]),
             Paragraph(f"Generated {timezone.localtime():%d %b %Y %H:%M}. Demonstration system - not an official customs document.",
                       STYLES["Italic"]), Spacer(1, 6 * mm)]
    story_fn(story)
    doc.build(story)
    return buf.getvalue()


def _header_rows(s):
    return [["Reference", s.shipment_ref, "Direction", s.get_direction_display()],
            ["Status", s.get_status_display(), "Port", s.port_of_entry],
            ["Carrier", s.carrier_name, "Country", s.origin_country],
            ["Trader", s.importer_exporter.organization_name or s.importer_exporter.username, "Filed", f"{s.created_at:%d %b %Y}"]]


def summary_pdf(s, include_internal=False):
    def story(st):
        st.append(_table(_header_rows(s), header=False))
        st.append(Spacer(1, 5 * mm))
        st.append(Paragraph("Commodity lines", STYLES["Heading3"]))
        rows = [["HS code", "Description", "Qty", "Declared (INR)"]]
        for d in s.declarations.all():
            rows.append([d.hs_code_id, Paragraph(d.product_description, STYLES["BodyText"]), f"{d.quantity:g} {d.unit}", f"{d.declared_value_inr:,.2f}"])
        st.append(_table(rows, [25 * mm, 80 * mm, 30 * mm, 35 * mm]))
        st.append(Spacer(1, 5 * mm))
        st.append(Paragraph("Timeline", STYLES["Heading3"]))
        ev = [["When", "Event"]] + [[f"{e.created_at:%d %b %H:%M}", Paragraph(e.message or e.get_kind_display(), STYLES["BodyText"])]
                                      for e in s.events.all() if include_internal or not e.is_internal]
        st.append(_table(ev, [32 * mm, 138 * mm]))
        if s.predicted_clearance_days is not None:
            st.append(Spacer(1, 4 * mm))
            st.append(Paragraph(f"Estimated clearance: about {s.predicted_clearance_days:.1f} days "
                                f"(typical range {s.predicted_clearance_low:.1f}-{s.predicted_clearance_high:.1f}). An estimate, not a guarantee.",
                                STYLES["BodyText"]))
    return _build(f"Shipment summary {s.shipment_ref}", story)


def assessment_pdf(s):
    lines, total = duty.shipment_duty_lines(s)

    def story(st):
        st.append(_table(_header_rows(s), header=False))
        st.append(Spacer(1, 5 * mm))
        rows = [["HS code", "Assessed value", "Duty", "IGST", "Total"]]
        for r in lines:
            rows.append([r["declaration"].hs_code_id, f"{r['assessed_value']:,.2f}", f"{r['duty']:,.2f}", f"{r['igst']:,.2f}", f"{r['total']:,.2f}"])
        rows.append(["", "", "", "Total payable", f"{total:,.2f}"])
        st.append(_table(rows, [30 * mm, 38 * mm, 34 * mm, 34 * mm, 34 * mm]))
        st.append(Spacer(1, 4 * mm))
        st.append(Paragraph("Duty and IGST are calculated by the system from the tariff table: duty = value x duty rate; IGST = (value + duty) x IGST rate.", STYLES["BodyText"]))
    return _build(f"Duty assessment statement {s.shipment_ref}", story)


def receipt_pdf(s, payment):
    def story(st):
        st.append(Paragraph("SANDBOX TRANSACTION - NO REAL FUNDS WERE MOVED" if payment.is_sandbox else "Payment receipt", STYLES["Heading2"]))
        st.append(_table(_header_rows(s), header=False))
        st.append(Spacer(1, 5 * mm))
        st.append(_table([["Receipt no.", payment.receipt_number], ["Gateway reference", payment.gateway_reference],
                          ["Amount (INR)", f"{payment.amount_inr:,.2f}"], ["Paid at", f"{payment.paid_at:%d %b %Y %H:%M}" if payment.paid_at else ""],
                          ["Mode", "Sandbox simulation" if payment.is_sandbox else "Live"]], header=False))
    return _build(f"Payment receipt {payment.receipt_number}", story)
