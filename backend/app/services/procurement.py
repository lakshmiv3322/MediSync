"""Intelligent procurement planner with reorder point and transfer-netting logic."""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
import math
import threading

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.db_models import (
    Facility,
    IncomingOrder,
    Medicine,
    ProcurementRecommendation,
    TransferProposal,
)
from app.models.schemas import (
    ProcurementPlanOut,
    ProcurementRecommendationOut,
    ProcurementSummaryOut,
)
from app.services.policy import (
    PROCUREMENT_TARGET_DAYS,
    compute_statistical_safety_stock,
    get_service_level_and_z,
)
from app.services.risk_engine import (
    _load_or_compute_all_forecasts,
    compute_network_intelligence,
)
from app.services.scenario_service import get_active_scenario_state

URGENCY_ORDER = {"Critical": 0, "High": 1, "Medium": 2, "Low": 3}
_PROCUREMENT_LOCK = threading.Lock()


def compute_and_persist_procurement_plan(db: Session) -> ProcurementPlanOut:
    """Compute net reorder-point procurement recommendations without double counting.

    Formula per (facility, medicine):
        safety_stock = z(service_level_by_tier) * sigma_daily * sqrt(lead_time_days)
        reorder_point = mean_daily_demand * lead_time_days + safety_stock
        effective_inventory = on_hand + incoming_orders + planned_transfer_in - planned_transfer_out
        target_stock = mean_daily_demand * PROCUREMENT_TARGET_DAYS + safety_stock

    Note: ``Approved`` proposals have already updated physical ``InventoryBatch`` on-hand
    stock, so only ``Pending`` and ``Modified`` proposals are counted in
    ``planned_transfer_in`` / ``planned_transfer_out`` (preventing double counting).
    """
    active = get_active_scenario_state(db)
    reference_date = active.reference_date if active else settings.reference_date

    facilities = {f.id: f for f in db.scalars(select(Facility)).all()}
    medicines = {m.id: m for m in db.scalars(select(Medicine)).all()}

    _, risk_items, _ = compute_network_intelligence(db)
    forecasts = _load_or_compute_all_forecasts(db, reference_date)

    # Active incoming orders (any open order)
    incoming_by_pair: dict[tuple[str, str], int] = defaultdict(int)
    for order in db.scalars(select(IncomingOrder)).all():
        if order.status in ("in_transit", "ordered") and order.quantity > 0:
            incoming_by_pair[(order.facility_id, order.medicine_id)] += order.quantity

    # Planned (not yet executed) transfers: Pending or Modified only
    # (Approved transfers have already updated InventoryBatch quantities!)
    transfer_in_by_pair: dict[tuple[str, str], int] = defaultdict(int)
    transfer_out_by_pair: dict[tuple[str, str], int] = defaultdict(int)

    all_proposals = list(db.scalars(select(TransferProposal)).all())
    # If multi-hop, only count final destination arrival once and initial origin departure once
    for prop in all_proposals:
        if prop.status not in ("Pending", "Modified"):
            continue
        if prop.hop_group_id is None:
            transfer_in_by_pair[(prop.to_facility_id, prop.medicine_id)] += prop.quantity
            transfer_out_by_pair[(prop.from_facility_id, prop.medicine_id)] += prop.quantity
        else:
            if prop.hop_sequence == 1:
                transfer_out_by_pair[(prop.from_facility_id, prop.medicine_id)] += prop.quantity
            # Final leg of multi-hop brings stock into destination
            is_final_leg = not any(
                other.hop_group_id == prop.hop_group_id and other.hop_sequence > prop.hop_sequence
                for other in all_proposals
            )
            if is_final_leg:
                transfer_in_by_pair[(prop.to_facility_id, prop.medicine_id)] += prop.quantity

    with _PROCUREMENT_LOCK:
        db.execute(delete(ProcurementRecommendation))
        db.flush()

        now_utc = datetime.now(UTC).replace(tzinfo=None)
        recommendations: list[ProcurementRecommendationOut] = []
        rec_idx = 0
        total_offset_transfers = 0
        total_offset_incoming = 0

        for risk in risk_items:
            fid, mid = risk.facility_id, risk.medicine_id
            med = medicines[mid]
            fac = facilities[fid]
            mean_daily = risk.avg_daily_forecast
            if mean_daily <= 0.01:
                continue

            fc = forecasts.get((fid, mid))
            residual_std = fc.residual_std if fc else 0.10 * mean_daily

            service_level, _ = get_service_level_and_z(med.criticality_tier)
            safety_stock = compute_statistical_safety_stock(
                avg_daily_demand=mean_daily,
                residual_std=residual_std,
                lead_time_days=med.supplier_lead_time_days,
                criticality_tier=med.criticality_tier,
            )
            rop = round(mean_daily * med.supplier_lead_time_days + safety_stock, 2)
            target_stock = mean_daily * PROCUREMENT_TARGET_DAYS + safety_stock

            incoming_qty = incoming_by_pair.get((fid, mid), 0)
            trf_in = transfer_in_by_pair.get((fid, mid), 0)
            trf_out = transfer_out_by_pair.get((fid, mid), 0)
            effective_inv = max(0, risk.current_stock + incoming_qty + trf_in - trf_out)

            effective_cover_days = effective_inv / mean_daily
            days_until_rop = (effective_inv - rop) / mean_daily

            # Trigger recommendation if already at/below ROP OR expected to hit ROP within 14 days
            if effective_inv <= rop:
                order_date = reference_date
                qty_needed = max(1, int(math.ceil(target_stock - effective_inv)))
                if effective_cover_days < med.supplier_lead_time_days:
                    urgency = "Critical"
                elif effective_cover_days <= med.supplier_lead_time_days + 3.0:
                    urgency = "High"
                else:
                    urgency = "Medium"
                reason = (
                    f"Effective inventory ({effective_inv} = {risk.current_stock} on-hand "
                    f"+ {incoming_qty} incoming + {trf_in} planned transfer-in - {trf_out} transfer-out) "
                    f"is at/below ROP ({rop:.1f}). Order today to cover {PROCUREMENT_TARGET_DAYS}d target."
                )
            elif days_until_rop <= 14.0:
                days_ahead = max(1, int(math.ceil(days_until_rop)))
                order_date = reference_date + timedelta(days=days_ahead)
                qty_needed = max(1, int(math.ceil(target_stock - rop)))
                urgency = "Low"
                reason = (
                    f"Effective inventory ({effective_inv}) includes {trf_in} transfer-in and "
                    f"{incoming_qty} incoming units; projected to cross ROP ({rop:.1f}) in ~{days_ahead} days."
                )
            else:
                continue

            rec_idx += 1
            rec_id = f"PRC-{rec_idx:04d}"
            est_cost = round(qty_needed * med.unit_cost, 2)
            total_offset_transfers += trf_in
            total_offset_incoming += incoming_qty

            db.add(
                ProcurementRecommendation(
                    id=rec_id,
                    facility_id=fid,
                    medicine_id=mid,
                    current_stock=risk.current_stock,
                    incoming_orders_qty=incoming_qty,
                    planned_transfer_in_qty=trf_in,
                    planned_transfer_out_qty=trf_out,
                    effective_inventory=effective_inv,
                    reorder_point=rop,
                    safety_stock=safety_stock,
                    service_level=service_level,
                    recommended_order_date=order_date,
                    recommended_qty=qty_needed,
                    estimated_cost=est_cost,
                    urgency=urgency,
                    reason=reason,
                    created_at=now_utc,
                )
            )
            recommendations.append(
                ProcurementRecommendationOut(
                    id=rec_id,
                    facility_id=fid,
                    facility_name=fac.name,
                    medicine_id=mid,
                    medicine_name=med.name,
                    criticality_tier=med.criticality_tier,
                    supplier_lead_time_days=med.supplier_lead_time_days,
                    unit_cost=med.unit_cost,
                    current_stock=risk.current_stock,
                    incoming_orders_qty=incoming_qty,
                    planned_transfer_in_qty=trf_in,
                    planned_transfer_out_qty=trf_out,
                    effective_inventory=effective_inv,
                    reorder_point=rop,
                    safety_stock=safety_stock,
                    service_level=service_level,
                    recommended_order_date=order_date,
                    recommended_qty=qty_needed,
                    estimated_cost=est_cost,
                    urgency=urgency,
                    reason=reason,
                )
            )

        db.commit()

    recommendations.sort(
        key=lambda r: (
            URGENCY_ORDER.get(r.urgency, 9),
            r.criticality_tier,
            r.recommended_order_date,
            -r.estimated_cost,
        )
    )

    summary = ProcurementSummaryOut(
        total_recommendations=len(recommendations),
        critical_count=sum(1 for r in recommendations if r.urgency == "Critical"),
        high_count=sum(1 for r in recommendations if r.urgency == "High"),
        total_units_to_order=sum(r.recommended_qty for r in recommendations),
        total_estimated_cost=round(sum(r.estimated_cost for r in recommendations), 2),
        units_offset_by_transfers=total_offset_transfers,
        units_offset_by_incoming_orders=total_offset_incoming,
    )
    return ProcurementPlanOut(recommendations=recommendations, summary=summary)
