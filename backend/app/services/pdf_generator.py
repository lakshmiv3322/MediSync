"""ReportLab PDF generator for authorized inter-facility transfer orders."""

from __future__ import annotations

from datetime import UTC, datetime
from io import BytesIO
import json
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.db_models import AuditLog, Facility, Medicine, TransferProposal
from app.services.scenario_service import get_active_scenario_state


def generate_proposal_pdf(db: Session, proposal_id: str) -> bytes:
    """Render an official MediSync transfer order PDF document for ``proposal_id``."""
    proposal = db.get(TransferProposal, proposal_id)
    if proposal is None:
        raise KeyError(proposal_id)

    from_fac = db.get(Facility, proposal.from_facility_id)
    to_fac = db.get(Facility, proposal.to_facility_id)
    med = db.get(Medicine, proposal.medicine_id)
    if from_fac is None or to_fac is None or med is None:
        raise KeyError(proposal_id)

    active = get_active_scenario_state(db)
    latest_audit = db.scalar(
        select(AuditLog)
        .where(AuditLog.entity_id == proposal_id)
        .order_by(AuditLog.id.desc())
    )
    approver_name = latest_audit.actor if latest_audit else "Pending Authorization"
    action_time = (
        latest_audit.timestamp.strftime("%Y-%m-%d %H:%M:%S UTC")
        if latest_audit
        else proposal.updated_at.strftime("%Y-%m-%d %H:%M:%S UTC")
    )

    batches = json.loads(proposal.batches_json)
    reasoning = json.loads(proposal.reasoning_json)

    buffer = BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=16 * mm,
        bottomMargin=16 * mm,
        title=f"MediSync Transfer Order {proposal.id}",
    )

    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "MediSyncTitle",
        parent=styles["Heading1"],
        fontSize=15,
        textColor=colors.HexColor("#0c4a6e"),
        spaceAfter=4,
    )
    sub_style = ParagraphStyle(
        "MediSyncSub",
        parent=styles["Normal"],
        fontSize=9,
        textColor=colors.HexColor("#475569"),
        spaceAfter=10,
    )
    h2_style = ParagraphStyle(
        "MediSyncH2",
        parent=styles["Heading2"],
        fontSize=11,
        textColor=colors.HexColor("#0f172a"),
        spaceBefore=8,
        spaceAfter=4,
    )
    body_style = ParagraphStyle(
        "MediSyncBody",
        parent=styles["Normal"],
        fontSize=9,
        leading=13,
        textColor=colors.HexColor("#1e293b"),
    )

    elements = []

    # Header
    elements.append(Paragraph(escape(f"MEDISYNC — MEDICINE TRANSFER ORDER ({proposal.id})"), title_style))
    generated_at = datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S UTC")
    elements.append(
        Paragraph(
            f"Scenario: {escape(active.name if active else 'active')} | Status: <b>{escape(proposal.status)}</b> | Generated: {escape(generated_at)}",
            sub_style,
        )
    )

    # Transfer summary table
    summary_rows = [
        ["Order Parameter", "Details"],
        ["Transfer Order ID", proposal.id],
        ["Origin (Donor) Facility", f"{from_fac.name} ({from_fac.id}) — Cold chain: {'Yes' if from_fac.cold_chain_capable else 'No'}"],
        ["Destination Facility", f"{to_fac.name} ({to_fac.id}) — Cold chain: {'Yes' if to_fac.cold_chain_capable else 'No'}"],
        ["Medicine", f"{med.name} ({med.id}) — {med.category} | Tier {med.criticality_tier}"],
        ["Cold-Chain Requirement", "Required (Refrigerated Vehicle)" if med.cold_chain_required else "Standard Ambient"],
        ["Approved / Proposed Quantity", f"{proposal.quantity} units"],
        ["Estimated Transit & Cost", f"{proposal.transit_time_hours:.2f} hours | INR {proposal.cost:.2f}"],
        ["Stockout & Waste Impact", f"+{proposal.expected_stockout_avoided_days}d cover ({proposal.expected_stockout_avoided_units}u short avoided) | {proposal.expiry_waste_avoided}u expiry waste avoided (INR {proposal.expiry_value_avoided:.2f})"],
    ]
    summary_table = Table(summary_rows, colWidths=[52 * mm, 122 * mm])
    summary_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0369a1")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 8.5),
                ("BACKGROUND", (0, 1), (0, -1), colors.HexColor("#f1f5f9")),
                ("FONTNAME", (0, 1), (0, -1), "Helvetica-Bold"),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#cbd5e1")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("PADDING", (0, 0), (-1, -1), 5),
            ]
        )
    )
    elements.append(summary_table)
    elements.append(Spacer(1, 6))

    # FEFO Batch allocation table
    elements.append(Paragraph("FEFO Batch Allocation", h2_style))
    batch_rows = [["Batch ID", "Quantity (Units)", "Expiry Date", "Days Remaining"]]
    for b in batches:
        batch_rows.append(
            [
                str(b["batch_id"]),
                str(b["quantity"]),
                str(b["expiry_date"]),
                f"{b['days_to_expiry']} days",
            ]
        )
    batch_table = Table(batch_rows, colWidths=[55 * mm, 38 * mm, 42 * mm, 39 * mm])
    batch_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0f172a")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 8.5),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#cbd5e1")),
                ("PADDING", (0, 0), (-1, -1), 5),
            ]
        )
    )
    elements.append(batch_table)
    elements.append(Spacer(1, 6))

    # Constraint checks passed
    elements.append(Paragraph("Constraint Verification Checklist", h2_style))
    for chk in reasoning.get("constraints_checked", []):
        elements.append(Paragraph(f"• [PASS] {escape(str(chk))}", body_style))

    elements.append(Spacer(1, 6))
    elements.append(Paragraph("Decision Rationale &amp; Alternatives Considered", h2_style))
    elements.append(Paragraph(f"<b>Selected Option:</b> {escape(str(reasoning.get('selected_option', '')))}", body_style))
    elements.append(Paragraph(escape(str(reasoning.get("summary", ""))), body_style))
    if reasoning.get("notes"):
        elements.append(Paragraph(f"<b>Officer Notes:</b> {escape(str(reasoning['notes']))}", body_style))
    for alt in reasoning.get("alternatives_considered", []):
        tag = "SELECTED" if alt.get("selected") else "REJECTED"
        elements.append(
            Paragraph(
                f"• [{tag}] {escape(str(alt.get('option')))}: {escape(str(alt.get('reason')))}",
                body_style,
            )
        )

    elements.append(Spacer(1, 10))

    # Signature & Dispatch Block
    elements.append(Paragraph("Authorization &amp; Dispatch Sign-Off", h2_style))
    sig_rows = [
        ["Authorization Field", "Recorded Value / Sign-Off"],
        ["Status", proposal.status],
        ["Authorized Officer", approver_name],
        ["Decision Timestamp", action_time],
        ["Authorizing Signature", "________________________________________   Date: ____________"],
        ["Origin Dispatch Seal", "________________________________________   Time: ____________"],
        ["Destination Receipt", "________________________________________   Time: ____________"],
    ]
    sig_table = Table(sig_rows, colWidths=[52 * mm, 122 * mm])
    sig_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#334155")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 8.5),
                ("BACKGROUND", (0, 1), (0, -1), colors.HexColor("#f8fafc")),
                ("FONTNAME", (0, 1), (0, -1), "Helvetica-Bold"),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#cbd5e1")),
                ("PADDING", (0, 0), (-1, -1), 6),
            ]
        )
    )
    elements.append(sig_table)

    doc.build(elements)
    return buffer.getvalue()
