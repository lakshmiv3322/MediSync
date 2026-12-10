"""Proposal lifecycle service: generation, constraint re-validation, approve/reject/modify, and audit."""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, datetime
import json
import math
import threading
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.db_models import (
    AuditLog,
    Facility,
    InventoryBatch,
    Medicine,
    OptimizationRun,
    TransferProposal,
    TransportRoute,
)
from app.models.schemas import (
    AuditLogOut,
    BatchAllocationOut,
    DecisionAlternativeOut,
    InfeasibleShortageOut,
    ProposalPlanOut,
    ProposalReasoningOut,
    ProposalSummaryOut,
    TransferProposalOut,
)
from app.services.optimizer import generate_and_persist_proposals
from app.services.policy import REDISTRIBUTION_HORIZON_DAYS, compute_donor_safety_stock
from app.services.risk_engine import compute_pair_intelligence
from app.services.scenario_service import get_active_scenario_state


class ProposalWorkflowError(Exception):
    """Domain validation/conflict error mapped cleanly to HTTP status codes."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


_PROPOSAL_INIT_LOCK = threading.Lock()


def ensure_proposals_generated(db: Session) -> None:
    """Auto-generate proposals on first access safely across concurrent requests."""
    has_run = (db.scalar(select(func.count()).select_from(OptimizationRun)) or 0) > 0
    has_props = (db.scalar(select(func.count()).select_from(TransferProposal)) or 0) > 0
    if has_run or has_props:
        return
    with _PROPOSAL_INIT_LOCK:
        has_run = (db.scalar(select(func.count()).select_from(OptimizationRun)) or 0) > 0
        has_props = (db.scalar(select(func.count()).select_from(TransferProposal)) or 0) > 0
        if not has_run and not has_props:
            generate_and_persist_proposals(db, reset_existing=True, actor="system_auto")


def _serialize_proposal(
    prop: TransferProposal,
    facilities: dict[str, Facility],
    medicines: dict[str, Medicine],
) -> TransferProposalOut:
    from_fac = facilities[prop.from_facility_id]
    to_fac = facilities[prop.to_facility_id]
    med = medicines[prop.medicine_id]
    raw_batches = json.loads(prop.batches_json)
    raw_reason = json.loads(prop.reasoning_json)

    batches = [
        BatchAllocationOut(
            batch_id=b["batch_id"],
            quantity=int(b["quantity"]),
            expiry_date=b["expiry_date"],
            days_to_expiry=int(b["days_to_expiry"]),
        )
        for b in raw_batches
    ]
    alts = [DecisionAlternativeOut(**a) for a in raw_reason.get("alternatives_considered", [])]
    reasoning = ProposalReasoningOut(
        selected_option=raw_reason.get("selected_option", "Option 1: Inter-Facility Transfer"),
        summary=raw_reason.get("summary", ""),
        alternatives_considered=alts,
        constraints_checked=raw_reason.get("constraints_checked", []),
        donor_safety_stock=float(raw_reason.get("donor_safety_stock", 0.0)),
        donor_stock_after_transfer=int(raw_reason.get("donor_stock_after_transfer", 0)),
        route_type=raw_reason.get("route_type", "direct"),
        notes=raw_reason.get("notes"),
    )

    return TransferProposalOut(
        id=prop.id,
        from_facility_id=prop.from_facility_id,
        from_facility_name=from_fac.name,
        to_facility_id=prop.to_facility_id,
        to_facility_name=to_fac.name,
        medicine_id=prop.medicine_id,
        medicine_name=med.name,
        criticality_tier=med.criticality_tier,
        cold_chain_required=med.cold_chain_required,
        batches=batches,
        quantity=prop.quantity,
        transit_time_hours=prop.transit_time_hours,
        cost=prop.cost,
        expected_stockout_avoided_days=prop.expected_stockout_avoided_days,
        expected_stockout_avoided_units=prop.expected_stockout_avoided_units,
        expiry_waste_avoided=prop.expiry_waste_avoided,
        expiry_value_avoided=prop.expiry_value_avoided,
        hop_group_id=prop.hop_group_id,
        hop_sequence=prop.hop_sequence,
        status=prop.status,
        created_at=prop.created_at,
        updated_at=prop.updated_at,
        reasoning=reasoning,
    )


def get_proposal_plan(
    db: Session,
    status_filter: str | None = None,
    facility_filter: str | None = None,
    medicine_filter: str | None = None,
) -> ProposalPlanOut:
    """Return persisted transfer proposals, infeasible cases, and summary KPIs."""
    ensure_proposals_generated(db)

    facilities = {f.id: f for f in db.scalars(select(Facility)).all()}
    medicines = {m.id: m for m in db.scalars(select(Medicine)).all()}

    all_props = list(db.scalars(select(TransferProposal).order_by(TransferProposal.id.asc())).all())
    latest_run = db.scalar(select(OptimizationRun).order_by(OptimizationRun.id.desc()))
    raw_infeasible = json.loads(latest_run.infeasible_cases_json) if latest_run else []

    filtered_props = [
        p
        for p in all_props
        if (status_filter is None or p.status.lower() == status_filter.strip().lower())
        and (
            facility_filter is None
            or p.from_facility_id == facility_filter
            or p.to_facility_id == facility_filter
        )
        and (medicine_filter is None or p.medicine_id == medicine_filter)
    ]

    filtered_infeasible = [
        InfeasibleShortageOut(**item)
        for item in raw_infeasible
        if (facility_filter is None or item["facility_id"] == facility_filter)
        and (medicine_filter is None or item["medicine_id"] == medicine_filter)
    ]

    serialized = [_serialize_proposal(p, facilities, medicines) for p in filtered_props]

    # Summary KPIs across the filtered proposal set (or active non-rejected transfers)
    active_props = [p for p in serialized if p.status != "Rejected"]
    summary = ProposalSummaryOut(
        total_proposals=len(serialized),
        pending_count=sum(1 for p in serialized if p.status == "Pending"),
        approved_count=sum(1 for p in serialized if p.status == "Approved"),
        rejected_count=sum(1 for p in serialized if p.status == "Rejected"),
        modified_count=sum(1 for p in serialized if p.status == "Modified"),
        total_units_proposed=sum(p.quantity for p in active_props),
        total_transport_cost=round(sum(p.cost for p in active_props), 2),
        total_expiry_waste_avoided=round(sum(p.expiry_waste_avoided for p in active_props), 2),
        total_expiry_value_avoided=round(sum(p.expiry_value_avoided for p in active_props), 2),
        infeasible_shortages_count=len(filtered_infeasible),
    )

    return ProposalPlanOut(
        proposals=serialized,
        infeasible_cases=filtered_infeasible,
        summary=summary,
    )


def _validate_and_allocate_transfer(
    db: Session,
    proposal: TransferProposal,
    target_quantity: int,
) -> tuple[list[dict[str, Any]], float, float, float, float, float, int]:
    """Re-validate all optimization constraints for ``target_quantity`` and return FEFO batches.

    Returns:
        (batch_slices, cost, stockout_avoided_days, stockout_avoided_units,
         expiry_waste_avoided, expiry_value_avoided, donor_stock_after)
    """
    if target_quantity <= 0:
        raise ProposalWorkflowError(422, "Transfer quantity must be a positive integer.")

    active = get_active_scenario_state(db)
    ref_date = active.reference_date if active else settings.reference_date

    from_fac = db.get(Facility, proposal.from_facility_id)
    to_fac = db.get(Facility, proposal.to_facility_id)
    med = db.get(Medicine, proposal.medicine_id)
    route = db.scalar(
        select(TransportRoute)
        .where(TransportRoute.from_facility_id == proposal.from_facility_id)
        .where(TransportRoute.to_facility_id == proposal.to_facility_id)
    )
    if from_fac is None or to_fac is None or med is None or route is None:
        raise ProposalWorkflowError(404, "Associated facility, medicine, or route not found.")

    # 1. Cold-chain validation
    if med.cold_chain_required and (
        not from_fac.cold_chain_capable
        or not to_fac.cold_chain_capable
        or not route.cold_chain_vehicle
    ):
        raise ProposalWorkflowError(
            422,
            f"Cold-chain violation: {med.name} requires refrigerated transport and cold-chain capable endpoints.",
        )

    donor_intel = compute_pair_intelligence(db, proposal.from_facility_id, proposal.medicine_id)
    dest_intel = compute_pair_intelligence(db, proposal.to_facility_id, proposal.medicine_id)

    # 2. Transit time < time-to-stockout (for direct rescue transfers)
    transit_days = route.transit_time_hours / 24.0
    if transit_days >= dest_intel.assessment.days_of_cover_expected and dest_intel.assessment.units_short_30d > 0:
        raise ProposalWorkflowError(
            422,
            (
                f"Transit constraint violated: route takes {transit_days:.2f}d, exceeding "
                f"destination time-to-stockout ({dest_intel.assessment.days_of_cover_expected:.1f}d)."
            ),
        )

    # Other open (Pending/Modified) proposals sharing route / donor / dest
    open_others = list(
        db.scalars(
            select(TransferProposal)
            .where(TransferProposal.id != proposal.id)
            .where(TransferProposal.status.in_(("Pending", "Modified")))
        ).all()
    )

    # 3. Vehicle capacity on leg
    other_route_qty = sum(
        p.quantity
        for p in open_others
        if p.from_facility_id == proposal.from_facility_id
        and p.to_facility_id == proposal.to_facility_id
    )
    remaining_vehicle_cap = route.vehicle_capacity_units - other_route_qty
    if target_quantity > remaining_vehicle_cap:
        raise ProposalWorkflowError(
            422,
            (
                f"Vehicle capacity exceeded: requested {target_quantity} units, "
                f"remaining lane capacity is {max(0, remaining_vehicle_cap)} units."
            ),
        )

    # 4. Destination storage capacity across all medicines
    dest_current_total = (
        db.scalar(
            select(func.coalesce(func.sum(InventoryBatch.quantity), 0)).where(
                InventoryBatch.facility_id == proposal.to_facility_id
            )
        )
        or 0
    )
    other_dest_pending = sum(
        p.quantity for p in open_others if p.to_facility_id == proposal.to_facility_id
    )
    remaining_storage = int(to_fac.storage_capacity - dest_current_total - other_dest_pending)
    if target_quantity > remaining_storage:
        raise ProposalWorkflowError(
            422,
            (
                f"Destination storage capacity exceeded: requested {target_quantity} units, "
                f"remaining storage headroom at {to_fac.name} is {max(0, remaining_storage)} units."
            ),
        )

    # 5. Donor safety stock preservation
    donor_safety_stock = compute_donor_safety_stock(
        avg_daily_demand=donor_intel.assessment.avg_daily_forecast,
        residual_std=donor_intel.forecast.residual_std,
        lead_time_days=med.supplier_lead_time_days,
        criticality_tier=med.criticality_tier,
    )
    donor_reserve = donor_intel.assessment.avg_daily_forecast * REDISTRIBUTION_HORIZON_DAYS + donor_safety_stock
    other_donor_out = sum(
        p.quantity
        for p in open_others
        if p.from_facility_id == proposal.from_facility_id
        and p.medicine_id == proposal.medicine_id
    )
    max_transferable = max(
        0, int(math.floor(donor_intel.assessment.current_stock - donor_reserve)) - other_donor_out
    )
    if target_quantity > max_transferable:
        raise ProposalWorkflowError(
            422,
            (
                f"Donor safety stock violation: requested {target_quantity} units exceeds "
                f"safe surplus ({max_transferable} units above {donor_reserve:.1f}-unit safety & horizon reserve)."
            ),
        )

    # 6. FEFO batch allocation & destination pre-expiry consumability check
    donor_batches = list(
        db.scalars(
            select(InventoryBatch)
            .where(InventoryBatch.facility_id == proposal.from_facility_id)
            .where(InventoryBatch.medicine_id == proposal.medicine_id)
            .where(InventoryBatch.quantity > 0)
            .order_by(InventoryBatch.expiry_date.asc(), InventoryBatch.batch_id.asc())
        ).all()
    )
    reserved_by_batch: dict[str, int] = defaultdict(int)
    for other in open_others:
        if other.from_facility_id == proposal.from_facility_id and other.medicine_id == proposal.medicine_id:
            for sl in json.loads(other.batches_json):
                reserved_by_batch[sl["batch_id"]] += int(sl["quantity"])

    dest_batches = list(
        db.scalars(
            select(InventoryBatch)
            .where(InventoryBatch.facility_id == proposal.to_facility_id)
            .where(InventoryBatch.medicine_id == proposal.medicine_id)
            .where(InventoryBatch.quantity > 0)
        ).all()
    )
    dest_rate = max(0.05, dest_intel.assessment.avg_daily_forecast)
    expiry_lookup = {e.batch_id: e for e in donor_intel.batch_expiries}

    remaining_to_allocate = target_quantity
    allocated_slices: list[dict[str, Any]] = []
    waste_avoided = 0.0
    already_sent_from_dest_window = 0

    for b in donor_batches:
        if remaining_to_allocate <= 0:
            break
        dte = (b.expiry_date - ref_date).days
        if dte - transit_days <= 1.0:
            continue
        avail = b.quantity - reserved_by_batch.get(b.batch_id, 0)
        if avail <= 0:
            continue

        earlier_dest_qty = sum(
            db_item.quantity for db_item in dest_batches if db_item.expiry_date <= b.expiry_date
        ) + already_sent_from_dest_window
        usable_days_at_dest = dte - max(transit_days, earlier_dest_qty / dest_rate)
        if usable_days_at_dest <= 0.5:
            continue

        consumable_cap = int(math.floor(usable_days_at_dest * dest_rate))
        take = min(remaining_to_allocate, avail, consumable_cap)
        if take <= 0:
            continue

        exp_info = expiry_lookup.get(b.batch_id)
        if exp_info and exp_info.projected_wastage_units > 0:
            waste_avoided += min(float(take), exp_info.projected_wastage_units)

        allocated_slices.append(
            {
                "batch_id": b.batch_id,
                "quantity": int(take),
                "expiry_date": b.expiry_date.isoformat(),
                "days_to_expiry": dte,
            }
        )
        remaining_to_allocate -= take
        already_sent_from_dest_window += take

    if remaining_to_allocate > 0:
        raise ProposalWorkflowError(
            422,
            (
                f"FEFO / expiry constraint violated: only {target_quantity - remaining_to_allocate} "
                f"of {target_quantity} units can be allocated from available donor batches and "
                "consumed before expiry at destination."
            ),
        )

    cost = round(target_quantity * route.transport_cost_per_unit, 2)
    stockout_days = round(target_quantity / dest_rate, 1)
    stockout_units = round(min(float(target_quantity), dest_intel.assessment.units_short_30d), 2)
    waste_avoided = round(waste_avoided, 2)
    waste_value = round(waste_avoided * med.unit_cost, 2)
    donor_after = int(donor_intel.assessment.current_stock - other_donor_out - target_quantity)

    return (
        allocated_slices,
        cost,
        stockout_days,
        stockout_units,
        waste_avoided,
        waste_value,
        donor_after,
    )


def modify_proposal(
    db: Session,
    proposal_id: str,
    new_quantity: int,
    actor: str = "authorized_ops_officer",
    reason: str | None = None,
) -> TransferProposalOut:
    """Edit proposal quantity after re-validating all safety, FEFO, and capacity constraints."""
    prop = db.get(TransferProposal, proposal_id)
    if prop is None:
        raise ProposalWorkflowError(404, f"Proposal '{proposal_id}' not found.")
    if prop.status in ("Approved", "Rejected"):
        raise ProposalWorkflowError(
            409,
            f"Proposal '{proposal_id}' is already {prop.status} and cannot be modified.",
        )

    old_qty = prop.quantity
    old_status = prop.status
    (
        slices,
        cost,
        stockout_days,
        stockout_units,
        waste_avoided,
        waste_value,
        donor_after,
    ) = _validate_and_allocate_transfer(db, prop, new_quantity)

    now_utc = datetime.now(UTC).replace(tzinfo=None)
    raw_reason = json.loads(prop.reasoning_json)
    raw_reason["donor_stock_after_transfer"] = donor_after
    raw_reason["notes"] = reason or f"Quantity adjusted from {old_qty} to {new_quantity} units."

    prop.batches_json = json.dumps(slices)
    prop.quantity = new_quantity
    prop.cost = cost
    prop.expected_stockout_avoided_days = stockout_days
    prop.expected_stockout_avoided_units = stockout_units
    prop.expiry_waste_avoided = waste_avoided
    prop.expiry_value_avoided = waste_value
    prop.status = "Modified"
    prop.updated_at = now_utc
    prop.reasoning_json = json.dumps(raw_reason)

    db.add(
        AuditLog(
            timestamp=now_utc,
            actor=actor,
            action="PROPOSAL_MODIFIED",
            entity_type="TransferProposal",
            entity_id=prop.id,
            previous_status=old_status,
            new_status="Modified",
            details_json=json.dumps(
                {
                    "old_quantity": old_qty,
                    "new_quantity": new_quantity,
                    "batches": slices,
                    "reason": reason,
                }
            ),
        )
    )
    db.commit()

    facilities = {f.id: f for f in db.scalars(select(Facility)).all()}
    medicines = {m.id: m for m in db.scalars(select(Medicine)).all()}
    return _serialize_proposal(prop, facilities, medicines)


def approve_proposal(
    db: Session,
    proposal_id: str,
    actor: str = "authorized_ops_officer",
    reason: str | None = None,
) -> TransferProposalOut:
    """Approve a proposal, re-validate constraints, and execute physical batch transfer in SQLite."""
    prop = db.get(TransferProposal, proposal_id)
    if prop is None:
        raise ProposalWorkflowError(404, f"Proposal '{proposal_id}' not found.")
    if prop.status in ("Approved", "Rejected"):
        raise ProposalWorkflowError(
            409,
            f"Proposal '{proposal_id}' is already {prop.status}.",
        )

    old_status = prop.status
    (
        slices,
        cost,
        stockout_days,
        stockout_units,
        waste_avoided,
        waste_value,
        donor_after,
    ) = _validate_and_allocate_transfer(db, prop, prop.quantity)

    # Execute physical FEFO batch transfer in SQLite
    for sl in slices:
        src_batch = db.get(InventoryBatch, sl["batch_id"])
        if src_batch is None or src_batch.quantity < sl["quantity"]:
            raise ProposalWorkflowError(
                409, f"Source batch '{sl['batch_id']}' no longer has sufficient stock."
            )
        src_exp_date = src_batch.expiry_date
        src_rec_date = src_batch.received_date
        src_batch.quantity -= int(sl["quantity"])
        if src_batch.quantity == 0:
            db.delete(src_batch)

        dest_batch_id = f"{sl['batch_id']}-TRF-{prop.id}"
        existing_dest = db.get(InventoryBatch, dest_batch_id)
        if existing_dest is not None:
            existing_dest.quantity += int(sl["quantity"])
        else:
            db.add(
                InventoryBatch(
                    batch_id=dest_batch_id,
                    facility_id=prop.to_facility_id,
                    medicine_id=prop.medicine_id,
                    quantity=int(sl["quantity"]),
                    expiry_date=src_exp_date,
                    received_date=src_rec_date,
                )
            )

    now_utc = datetime.now(UTC).replace(tzinfo=None)
    raw_reason = json.loads(prop.reasoning_json)
    raw_reason["donor_stock_after_transfer"] = donor_after
    if reason:
        raw_reason["notes"] = reason

    prop.batches_json = json.dumps(slices)
    prop.cost = cost
    prop.expected_stockout_avoided_days = stockout_days
    prop.expected_stockout_avoided_units = stockout_units
    prop.expiry_waste_avoided = waste_avoided
    prop.expiry_value_avoided = waste_value
    prop.status = "Approved"
    prop.updated_at = now_utc
    prop.reasoning_json = json.dumps(raw_reason)

    db.add(
        AuditLog(
            timestamp=now_utc,
            actor=actor,
            action="PROPOSAL_APPROVED",
            entity_type="TransferProposal",
            entity_id=prop.id,
            previous_status=old_status,
            new_status="Approved",
            details_json=json.dumps(
                {
                    "from_facility_id": prop.from_facility_id,
                    "to_facility_id": prop.to_facility_id,
                    "medicine_id": prop.medicine_id,
                    "quantity": prop.quantity,
                    "batches": slices,
                    "reason": reason,
                }
            ),
        )
    )
    db.commit()

    facilities = {f.id: f for f in db.scalars(select(Facility)).all()}
    medicines = {m.id: m for m in db.scalars(select(Medicine)).all()}
    return _serialize_proposal(prop, facilities, medicines)


def reject_proposal(
    db: Session,
    proposal_id: str,
    actor: str = "authorized_ops_officer",
    reason: str | None = None,
) -> TransferProposalOut:
    """Reject a pending or modified transfer proposal and record audit entry."""
    prop = db.get(TransferProposal, proposal_id)
    if prop is None:
        raise ProposalWorkflowError(404, f"Proposal '{proposal_id}' not found.")
    if prop.status in ("Approved", "Rejected"):
        raise ProposalWorkflowError(
            409,
            f"Proposal '{proposal_id}' is already {prop.status}.",
        )

    old_status = prop.status
    now_utc = datetime.now(UTC).replace(tzinfo=None)
    raw_reason = json.loads(prop.reasoning_json)
    raw_reason["notes"] = reason or "Rejected by authorized personnel."

    prop.status = "Rejected"
    prop.updated_at = now_utc
    prop.reasoning_json = json.dumps(raw_reason)

    db.add(
        AuditLog(
            timestamp=now_utc,
            actor=actor,
            action="PROPOSAL_REJECTED",
            entity_type="TransferProposal",
            entity_id=prop.id,
            previous_status=old_status,
            new_status="Rejected",
            details_json=json.dumps(
                {
                    "from_facility_id": prop.from_facility_id,
                    "to_facility_id": prop.to_facility_id,
                    "medicine_id": prop.medicine_id,
                    "quantity": prop.quantity,
                    "reason": reason or "Rejected by authorized personnel.",
                }
            ),
        )
    )
    db.commit()

    facilities = {f.id: f for f in db.scalars(select(Facility)).all()}
    medicines = {m.id: m for m in db.scalars(select(Medicine)).all()}
    return _serialize_proposal(prop, facilities, medicines)


def list_audit_logs(db: Session, limit: int = 100) -> list[AuditLogOut]:
    """Return audit log entries ordered newest-first."""
    rows = db.scalars(
        select(AuditLog).order_by(AuditLog.id.desc()).limit(limit)
    ).all()
    return [
        AuditLogOut(
            id=row.id,
            timestamp=row.timestamp,
            actor=row.actor,
            action=row.action,
            entity_type=row.entity_type,
            entity_id=row.entity_id,
            previous_status=row.previous_status,
            new_status=row.new_status,
            details=json.loads(row.details_json),
        )
        for row in rows
    ]
