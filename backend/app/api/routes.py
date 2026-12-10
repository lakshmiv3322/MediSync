"""REST API endpoints for MediSync Phase 1 data, inventory, and scenarios."""

from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Response
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.core.rate_limit import limit_llm_requests
from app.data.generator import SCENARIO_CATALOG
from app.models.db_models import (
    DailyConsumption,
    Facility,
    IncomingOrder,
    InventoryBatch,
    Medicine,
    ScenarioState,
    TransportRoute,
)
from app.models.schemas import (
    AskRequest,
    AskResponseOut,
    AuditLogOut,
    BacktestResultOut,
    DepletionPointOut,
    ExpiryRiskOut,
    ExplanationOut,
    FacilityOut,
    ForecastPointOut,
    HealthOut,
    HistoryPointOut,
    IncomingOrderOut,
    InventoryBatchOut,
    InventoryPositionOut,
    MedicineOut,
    NetworkSummaryOut,
    ProcurementPlanOut,
    ProposalActionRequest,
    ProposalModifyRequest,
    ProposalPlanOut,
    ScenarioLoadResponse,
    ScenarioOut,
    SimulateRequest,
    SimulationResultOut,
    StockoutRiskDetailOut,
    StockoutRiskOut,
    TransferProposalOut,
    TransportRouteOut,
)
from app.services.backtest import run_backtest_90d
from app.services.explainer import explain_proposal, explain_risk
from app.services.nl_query import answer_natural_language_query
from app.services.optimizer import generate_and_persist_proposals
from app.services.pdf_generator import generate_proposal_pdf
from app.services.procurement import compute_and_persist_procurement_plan
from app.services.proposal_workflow import (
    ProposalWorkflowError,
    approve_proposal,
    get_proposal_plan,
    list_audit_logs,
    modify_proposal,
    reject_proposal,
)
from app.services.risk_engine import (
    compute_network_intelligence,
    compute_pair_intelligence,
)
from app.services.scenario_service import (
    ensure_scenario_catalog,
    get_active_scenario_state,
    get_current_counts,
    load_scenario,
)
from app.services.simulator import run_what_if_simulation

router = APIRouter()

NEAR_EXPIRY_DAYS = 30


def _active_reference_date(db: Session):
    active = get_active_scenario_state(db)
    return active.reference_date if active else settings.reference_date


VALID_PROPOSAL_STATUSES = {
    "pending": "Pending",
    "approved": "Approved",
    "rejected": "Rejected",
    "modified": "Modified",
}


def _clean_identifier(value: str, label: str) -> str:
    cleaned = value.strip()
    if not cleaned or len(cleaned) > 64:
        raise HTTPException(
            status_code=422,
            detail=f"Invalid {label}: expected 1..64 non-whitespace characters.",
        )
    return cleaned


@router.get("/health", response_model=HealthOut, tags=["System"])
def health_check(db: Session = Depends(get_db)) -> HealthOut:
    """Return service health, DB connectivity, LLM/rate-limit status, and active scenario counts."""
    try:
        db.execute(text("SELECT 1"))
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail="Database connectivity check failed.",
        ) from exc

    ensure_scenario_catalog(db)
    active = get_active_scenario_state(db)
    return HealthOut(
        status="ok",
        app_name=settings.app_name,
        version=settings.app_version,
        environment=settings.app_env,
        database_ok=True,
        gemini_configured=bool(settings.gemini_api_key and settings.gemini_api_key.strip()),
        rate_limit={
            "enabled": settings.llm_rate_limit_enabled,
            "requests": settings.llm_rate_limit_requests,
            "window_seconds": settings.llm_rate_limit_window_seconds,
        },
        active_scenario=active.name if active else None,
        reference_date=active.reference_date if active else settings.reference_date,
        counts=get_current_counts(db),
    )


@router.get("/facilities", response_model=list[FacilityOut], tags=["Network"])
def list_facilities(db: Session = Depends(get_db)) -> list[FacilityOut]:
    """List all healthcare facilities in the active scenario with stock utilization."""
    facilities = db.scalars(select(Facility).order_by(Facility.id)).all()
    stock_rows = db.execute(
        select(
            InventoryBatch.facility_id,
            func.coalesce(func.sum(InventoryBatch.quantity), 0).label("total_units"),
            func.count(InventoryBatch.batch_id).label("batch_count"),
        ).group_by(InventoryBatch.facility_id)
    ).all()
    stock_by_fac = {
        row.facility_id: (int(row.total_units), int(row.batch_count))
        for row in stock_rows
    }

    result: list[FacilityOut] = []
    for fac in facilities:
        total_units, batch_count = stock_by_fac.get(fac.id, (0, 0))
        util_pct = round(
            (total_units / fac.storage_capacity) * 100.0 if fac.storage_capacity > 0 else 0.0,
            1,
        )
        result.append(
            FacilityOut(
                id=fac.id,
                name=fac.name,
                facility_type=fac.facility_type,
                region=fac.region,
                latitude=fac.latitude,
                longitude=fac.longitude,
                storage_capacity=fac.storage_capacity,
                cold_chain_capable=fac.cold_chain_capable,
                total_stock_units=total_units,
                batch_count=batch_count,
                capacity_utilization_pct=util_pct,
            )
        )
    return result


@router.get("/medicines", response_model=list[MedicineOut], tags=["Catalog"])
def list_medicines(db: Session = Depends(get_db)) -> list[MedicineOut]:
    """List all essential medicines with criticality tiers and network stock totals."""
    ref_date = _active_reference_date(db)
    near_cutoff = ref_date + timedelta(days=NEAR_EXPIRY_DAYS)

    medicines = db.scalars(
        select(Medicine).order_by(Medicine.criticality_tier, Medicine.id)
    ).all()

    totals = db.execute(
        select(
            InventoryBatch.medicine_id,
            func.coalesce(func.sum(InventoryBatch.quantity), 0).label("total_stock"),
        ).group_by(InventoryBatch.medicine_id)
    ).all()
    total_by_med = {row.medicine_id: int(row.total_stock) for row in totals}

    near_totals = db.execute(
        select(
            InventoryBatch.medicine_id,
            func.coalesce(func.sum(InventoryBatch.quantity), 0).label("near_stock"),
        )
        .where(InventoryBatch.expiry_date <= near_cutoff)
        .group_by(InventoryBatch.medicine_id)
    ).all()
    near_by_med = {row.medicine_id: int(row.near_stock) for row in near_totals}

    return [
        MedicineOut(
            id=med.id,
            name=med.name,
            category=med.category,
            criticality_tier=med.criticality_tier,
            criticality_weight=med.criticality_weight,
            unit_cost=med.unit_cost,
            unit_volume=med.unit_volume,
            cold_chain_required=med.cold_chain_required,
            shelf_life_days=med.shelf_life_days,
            supplier_lead_time_days=med.supplier_lead_time_days,
            total_network_stock=total_by_med.get(med.id, 0),
            near_expiry_stock=near_by_med.get(med.id, 0),
        )
        for med in medicines
    ]


@router.get("/inventory", response_model=list[InventoryBatchOut], tags=["Inventory"])
def list_inventory_batches(
    facility_id: str | None = Query(default=None, description="Filter by facility ID"),
    medicine_id: str | None = Query(default=None, description="Filter by medicine ID"),
    expiring_within_days: int | None = Query(
        default=None, ge=0, le=3650, description="Only return batches expiring within N days"
    ),
    db: Session = Depends(get_db),
) -> list[InventoryBatchOut]:
    """List current batch inventory ordered by FEFO (earliest expiry first)."""
    ref_date = _active_reference_date(db)

    stmt = (
        select(InventoryBatch, Facility, Medicine)
        .join(Facility, InventoryBatch.facility_id == Facility.id)
        .join(Medicine, InventoryBatch.medicine_id == Medicine.id)
        .order_by(
            InventoryBatch.expiry_date.asc(),
            InventoryBatch.facility_id.asc(),
            InventoryBatch.medicine_id.asc(),
        )
    )
    if facility_id:
        stmt = stmt.where(InventoryBatch.facility_id == facility_id)
    if medicine_id:
        stmt = stmt.where(InventoryBatch.medicine_id == medicine_id)
    if expiring_within_days is not None:
        cutoff = ref_date + timedelta(days=expiring_within_days)
        stmt = stmt.where(InventoryBatch.expiry_date <= cutoff)

    rows = db.execute(stmt).all()
    results: list[InventoryBatchOut] = []
    for batch, fac, med in rows:
        days_left = (batch.expiry_date - ref_date).days
        results.append(
            InventoryBatchOut(
                batch_id=batch.batch_id,
                facility_id=batch.facility_id,
                facility_name=fac.name,
                medicine_id=batch.medicine_id,
                medicine_name=med.name,
                category=med.category,
                criticality_tier=med.criticality_tier,
                cold_chain_required=med.cold_chain_required,
                quantity=batch.quantity,
                expiry_date=batch.expiry_date,
                received_date=batch.received_date,
                days_to_expiry=days_left,
                is_near_expiry=days_left <= NEAR_EXPIRY_DAYS,
            )
        )
    return results


@router.get("/inventory/summary", response_model=list[InventoryPositionOut], tags=["Inventory"])
def inventory_summary(
    facility_id: str | None = Query(default=None),
    medicine_id: str | None = Query(default=None),
    db: Session = Depends(get_db),
) -> list[InventoryPositionOut]:
    """Summarize total stock and 30-day average consumption per facility and medicine."""
    ref_date = _active_reference_date(db)
    near_cutoff = ref_date + timedelta(days=NEAR_EXPIRY_DAYS)
    window_start = ref_date - timedelta(days=29)

    facs = {f.id: f for f in db.scalars(select(Facility)).all()}
    meds = {m.id: m for m in db.scalars(select(Medicine)).all()}

    batch_stmt = select(InventoryBatch)
    if facility_id:
        batch_stmt = batch_stmt.where(InventoryBatch.facility_id == facility_id)
    if medicine_id:
        batch_stmt = batch_stmt.where(InventoryBatch.medicine_id == medicine_id)
    batches = db.scalars(batch_stmt).all()

    grouped_batches: dict[tuple[str, str], list[InventoryBatch]] = {}
    for b in batches:
        grouped_batches.setdefault((b.facility_id, b.medicine_id), []).append(b)

    cons_stmt = (
        select(
            DailyConsumption.facility_id,
            DailyConsumption.medicine_id,
            func.avg(DailyConsumption.quantity).label("avg_qty"),
        )
        .where(DailyConsumption.consumption_date >= window_start)
        .where(DailyConsumption.consumption_date <= ref_date)
        .group_by(DailyConsumption.facility_id, DailyConsumption.medicine_id)
    )
    if facility_id:
        cons_stmt = cons_stmt.where(DailyConsumption.facility_id == facility_id)
    if medicine_id:
        cons_stmt = cons_stmt.where(DailyConsumption.medicine_id == medicine_id)

    avg_cons = {
        (row.facility_id, row.medicine_id): float(row.avg_qty or 0.0)
        for row in db.execute(cons_stmt).all()
    }

    keys = sorted(set(grouped_batches.keys()) | set(avg_cons.keys()))
    positions: list[InventoryPositionOut] = []
    for fid, mid in keys:
        if fid not in facs or mid not in meds:
            continue
        b_list = grouped_batches.get((fid, mid), [])
        total_qty = sum(b.quantity for b in b_list)
        near_qty = sum(b.quantity for b in b_list if b.expiry_date <= near_cutoff)
        earliest = min((b.expiry_date for b in b_list), default=None)
        days_earliest = (earliest - ref_date).days if earliest else None
        positions.append(
            InventoryPositionOut(
                facility_id=fid,
                facility_name=facs[fid].name,
                medicine_id=mid,
                medicine_name=meds[mid].name,
                total_quantity=total_qty,
                batch_count=len(b_list),
                earliest_expiry_date=earliest,
                days_to_earliest_expiry=days_earliest,
                near_expiry_quantity=near_qty,
                avg_30d_daily_consumption=round(avg_cons.get((fid, mid), 0.0), 2),
            )
        )
    return positions


@router.get("/routes", response_model=list[TransportRouteOut], tags=["Network"])
def list_routes(
    from_facility_id: str | None = Query(default=None),
    to_facility_id: str | None = Query(default=None),
    db: Session = Depends(get_db),
) -> list[TransportRouteOut]:
    """List directed transport lanes with distances, transit times, and capacities."""
    stmt = select(TransportRoute).order_by(
        TransportRoute.from_facility_id, TransportRoute.to_facility_id
    )
    if from_facility_id:
        stmt = stmt.where(TransportRoute.from_facility_id == from_facility_id)
    if to_facility_id:
        stmt = stmt.where(TransportRoute.to_facility_id == to_facility_id)
    return list(db.scalars(stmt).all())


@router.get("/incoming-orders", response_model=list[IncomingOrderOut], tags=["Supply"])
def list_incoming_orders(db: Session = Depends(get_db)) -> list[IncomingOrderOut]:
    """List pending incoming supplier orders for the active scenario."""
    stmt = select(IncomingOrder).order_by(IncomingOrder.expected_arrival_date, IncomingOrder.id)
    return list(db.scalars(stmt).all())


@router.get("/scenarios", response_model=list[ScenarioOut], tags=["Scenarios"])
def list_scenarios(db: Session = Depends(get_db)) -> list[ScenarioOut]:
    """List available simulation scenarios and show which one is currently loaded."""
    ensure_scenario_catalog(db)
    rows = db.scalars(select(ScenarioState).order_by(ScenarioState.name)).all()
    return [ScenarioOut.model_validate(row) for row in rows]


@router.post(
    "/scenarios/{name}/load",
    response_model=ScenarioLoadResponse,
    tags=["Scenarios"],
)
def load_scenario_endpoint(
    name: str,
    seed: int | None = Query(
        default=None,
        ge=0,
        le=2_147_483_647,
        description="Optional override seed (default 42)",
    ),
    db: Session = Depends(get_db),
) -> ScenarioLoadResponse:
    """Deterministically generate and persist the requested scenario in SQLite."""
    if name not in SCENARIO_CATALOG:
        raise HTTPException(
            status_code=404,
            detail=f"Unknown scenario '{name}'. Available scenarios: {sorted(SCENARIO_CATALOG)}",
        )
    return load_scenario(db=db, scenario_name=name, seed=seed)


VALID_RISK_LEVELS = {"critical": "Critical", "high": "High", "medium": "Medium", "low": "Low"}
VALID_EXPIRY_CLASSES = {
    "safe": "Safe",
    "watch": "Watch",
    "at-risk": "At-Risk",
    "will-expire": "Will-Expire",
}


@router.get("/risk", response_model=list[StockoutRiskOut], tags=["Intelligence"])
def get_stockout_risks(
    facility: str | None = Query(default=None, description="Filter by facility ID"),
    medicine: str | None = Query(default=None, description="Filter by medicine ID"),
    level: str | None = Query(
        default=None, description="Filter by risk level: Critical, High, Medium, Low"
    ),
    db: Session = Depends(get_db),
) -> list[StockoutRiskOut]:
    """Return predictive stockout risk assessments across the active network."""
    normalized_level: str | None = None
    if level is not None:
        normalized_level = VALID_RISK_LEVELS.get(level.strip().lower())
        if normalized_level is None:
            raise HTTPException(
                status_code=400,
                detail="Invalid risk level. Expected one of: Critical, High, Medium, Low",
            )

    _, risk_items, _ = compute_network_intelligence(db)
    filtered = [
        item
        for item in risk_items
        if (facility is None or item.facility_id == facility)
        and (medicine is None or item.medicine_id == medicine)
        and (normalized_level is None or item.risk_level == normalized_level)
    ]
    return [StockoutRiskOut.model_validate(item) for item in filtered]


@router.get(
    "/risk/{facility}/{medicine}",
    response_model=StockoutRiskDetailOut,
    tags=["Intelligence"],
)
def get_pair_stockout_detail(
    facility: str,
    medicine: str,
    db: Session = Depends(get_db),
) -> StockoutRiskDetailOut:
    """Return detailed 30-day demand forecast, depletion curve, and batches for a pair."""
    try:
        intel = compute_pair_intelligence(db, facility_id=facility, medicine_id=medicine)
    except KeyError:
        raise HTTPException(
            status_code=404,
            detail=f"Facility '{facility}' or medicine '{medicine}' not found in active scenario.",
        )

    return StockoutRiskDetailOut(
        risk=StockoutRiskOut.model_validate(intel.assessment),
        forecast_method=intel.forecast.method,
        residual_std=intel.forecast.residual_std,
        history_30d=[
            HistoryPointOut(date=c_date, quantity=qty)
            for c_date, qty in intel.history_30d
        ],
        forecast_series=[
            ForecastPointOut(
                date=p.forecast_date,
                day_index=p.day_index,
                mean=p.mean,
                lower_80=p.lower_80,
                upper_80=p.upper_80,
            )
            for p in intel.forecast.points
        ],
        depletion_curve=[
            DepletionPointOut(
                date=d.sim_date,
                day_index=d.day_index,
                opening_stock=d.opening_stock,
                incoming_units=d.incoming_units,
                expired_units=d.expired_units,
                demand_expected=d.demand_expected,
                closing_stock_expected=d.closing_stock_expected,
                closing_stock_optimistic=d.closing_stock_optimistic,
                closing_stock_pessimistic=d.closing_stock_pessimistic,
                shortage_units=d.shortage_units,
            )
            for d in intel.depletion_curve
        ],
        batches=[ExpiryRiskOut.model_validate(b) for b in intel.batch_expiries],
    )


@router.get("/expiry", response_model=list[ExpiryRiskOut], tags=["Intelligence"])
def get_expiry_intelligence(
    facility: str | None = Query(default=None, description="Filter by facility ID"),
    medicine: str | None = Query(default=None, description="Filter by medicine ID"),
    classification: str | None = Query(
        default=None,
        description="Filter by expiry classification: Safe, Watch, At-Risk, Will-Expire",
    ),
    db: Session = Depends(get_db),
) -> list[ExpiryRiskOut]:
    """Return FEFO expiry wastage projections and recommended actions per batch."""
    normalized_class: str | None = None
    if classification is not None:
        normalized_class = VALID_EXPIRY_CLASSES.get(classification.strip().lower())
        if normalized_class is None:
            raise HTTPException(
                status_code=400,
                detail="Invalid classification. Expected one of: Safe, Watch, At-Risk, Will-Expire",
            )

    _, _, expiry_items = compute_network_intelligence(db)
    filtered = [
        item
        for item in expiry_items
        if (facility is None or item.facility_id == facility)
        and (medicine is None or item.medicine_id == medicine)
        and (normalized_class is None or item.classification == normalized_class)
    ]
    return [ExpiryRiskOut.model_validate(item) for item in filtered]


@router.get("/summary", response_model=NetworkSummaryOut, tags=["Intelligence"])
def get_network_summary(db: Session = Depends(get_db)) -> NetworkSummaryOut:
    """Return executive KPIs across stockouts and expiring stock."""
    active = get_active_scenario_state(db)
    ref_date, risk_items, expiry_items = compute_network_intelligence(db)

    facility_count = db.scalar(select(func.count()).select_from(Facility)) or 0
    medicine_count = db.scalar(select(func.count()).select_from(Medicine)) or 0

    total_stock_units = sum(e.quantity for e in expiry_items)
    total_stock_value = round(sum(e.quantity * e.unit_cost for e in expiry_items), 2)

    critical_count = sum(1 for r in risk_items if r.risk_level == "Critical")
    high_count = sum(1 for r in risk_items if r.risk_level == "High")
    medium_count = sum(1 for r in risk_items if r.risk_level == "Medium")
    low_count = sum(1 for r in risk_items if r.risk_level == "Low")
    total_short_30d = round(sum(r.units_short_30d for r in risk_items), 2)

    expiring_classes = {"At-Risk", "Will-Expire"}
    units_at_risk = round(
        sum(e.projected_wastage_units for e in expiry_items if e.classification in expiring_classes),
        2,
    )
    value_at_risk = round(
        sum(e.value_at_risk for e in expiry_items if e.classification in expiring_classes),
        2,
    )
    will_expire_count = sum(1 for e in expiry_items if e.classification == "Will-Expire")
    at_risk_count = sum(1 for e in expiry_items if e.classification == "At-Risk")
    watch_count = sum(1 for e in expiry_items if e.classification == "Watch")

    return NetworkSummaryOut(
        active_scenario=active.name if active else None,
        reference_date=ref_date,
        total_facilities=int(facility_count),
        total_medicines=int(medicine_count),
        total_stock_units=int(total_stock_units),
        total_stock_value=total_stock_value,
        critical_stockouts=critical_count,
        high_risk_stockouts=high_count,
        medium_risk_stockouts=medium_count,
        low_risk_pairs=low_count,
        total_units_short_30d=total_short_30d,
        units_at_risk=units_at_risk,
        value_of_expiring_stock=value_at_risk,
        expiring_batches_count=will_expire_count + at_risk_count,
        will_expire_batches_count=will_expire_count,
        at_risk_batches_count=at_risk_count,
        watch_batches_count=watch_count,
        top_critical_risks=[StockoutRiskOut.model_validate(r) for r in risk_items[:5]],
        top_expiry_risks=[
            ExpiryRiskOut.model_validate(e)
            for e in expiry_items
            if e.classification in expiring_classes
        ][:5],
    )


@router.get("/proposals", response_model=ProposalPlanOut, tags=["Optimization & Workflow"])
def get_proposals(
    status: str | None = Query(default=None, description="Filter by Pending, Approved, Rejected, Modified"),
    facility: str | None = Query(default=None, description="Filter by origin or destination facility ID"),
    medicine: str | None = Query(default=None, description="Filter by medicine ID"),
    db: Session = Depends(get_db),
) -> ProposalPlanOut:
    """Return OR-Tools transfer proposals, infeasible shortage cases, and summary metrics."""
    normalized_status: str | None = None
    if status is not None:
        normalized_status = VALID_PROPOSAL_STATUSES.get(status.strip().lower())
        if normalized_status is None:
            raise HTTPException(
                status_code=400,
                detail="Invalid proposal status. Expected one of: Pending, Approved, Rejected, Modified",
            )
    return get_proposal_plan(
        db=db,
        status_filter=normalized_status,
        facility_filter=facility,
        medicine_filter=medicine,
    )


@router.post("/proposals/generate", response_model=ProposalPlanOut, tags=["Optimization & Workflow"])
def regenerate_proposals(
    db: Session = Depends(get_db),
) -> ProposalPlanOut:
    """Re-run the constrained OR-Tools redistribution optimizer on current inventory."""
    generate_and_persist_proposals(db, reset_existing=True, actor="manual_trigger")
    return get_proposal_plan(db=db)


@router.post(
    "/proposals/{proposal_id}/approve",
    response_model=TransferProposalOut,
    tags=["Optimization & Workflow"],
)
def approve_transfer_proposal(
    proposal_id: str,
    payload: ProposalActionRequest | None = Body(default=None),
    db: Session = Depends(get_db),
) -> TransferProposalOut:
    """Approve a transfer proposal, re-validate constraints, and execute inventory move."""
    actor = payload.actor if payload else "authorized_ops_officer"
    reason = payload.reason if payload else None
    try:
        return approve_proposal(db=db, proposal_id=proposal_id, actor=actor, reason=reason)
    except ProposalWorkflowError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail)


@router.post(
    "/proposals/{proposal_id}/reject",
    response_model=TransferProposalOut,
    tags=["Optimization & Workflow"],
)
def reject_transfer_proposal(
    proposal_id: str,
    payload: ProposalActionRequest | None = Body(default=None),
    db: Session = Depends(get_db),
) -> TransferProposalOut:
    """Reject a pending or modified transfer proposal and record an audit log entry."""
    actor = payload.actor if payload else "authorized_ops_officer"
    reason = payload.reason if payload else None
    try:
        return reject_proposal(db=db, proposal_id=proposal_id, actor=actor, reason=reason)
    except ProposalWorkflowError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail)


@router.post(
    "/proposals/{proposal_id}/modify",
    response_model=TransferProposalOut,
    tags=["Optimization & Workflow"],
)
def modify_transfer_proposal(
    proposal_id: str,
    payload: ProposalModifyRequest,
    db: Session = Depends(get_db),
) -> TransferProposalOut:
    """Edit proposal quantity and re-validate donor safety, FEFO expiry, and capacity constraints."""
    try:
        return modify_proposal(
            db=db,
            proposal_id=proposal_id,
            new_quantity=payload.quantity,
            actor=payload.actor,
            reason=payload.reason,
        )
    except ProposalWorkflowError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail)


@router.get("/procurement", response_model=ProcurementPlanOut, tags=["Optimization & Workflow"])
def get_procurement_plan(db: Session = Depends(get_db)) -> ProcurementPlanOut:
    """Compute reorder-point procurement recommendations net of incoming orders and transfers."""
    from app.services.proposal_workflow import ensure_proposals_generated

    ensure_proposals_generated(db)
    return compute_and_persist_procurement_plan(db)


@router.get("/audit", response_model=list[AuditLogOut], tags=["Audit"])
def get_audit_log(
    limit: int = Query(default=100, ge=1, le=500),
    db: Session = Depends(get_db),
) -> list[AuditLogOut]:
    """Return audit trail entries ordered newest-first."""
    return list_audit_logs(db=db, limit=limit)


@router.get(
    "/explain/risk/{facility}/{medicine}",
    response_model=ExplanationOut,
    dependencies=[Depends(limit_llm_requests)],
    tags=["AI Intelligence"],
)
def explain_stockout_risk(
    facility: str,
    medicine: str,
    db: Session = Depends(get_db),
) -> ExplanationOut:
    """Explain why a facility-medicine risk occurs using grounded Gemini + guardrail fallback."""
    clean_fac = _clean_identifier(facility, "facility")
    clean_med = _clean_identifier(medicine, "medicine")
    try:
        return ExplanationOut.model_validate(explain_risk(db, clean_fac, clean_med))
    except KeyError:
        raise HTTPException(
            status_code=404,
            detail=f"Facility '{clean_fac}' or medicine '{clean_med}' not found in active scenario.",
        )


@router.get(
    "/explain/proposal/{proposal_id}",
    response_model=ExplanationOut,
    dependencies=[Depends(limit_llm_requests)],
    tags=["AI Intelligence"],
)
def explain_transfer_proposal(
    proposal_id: str,
    db: Session = Depends(get_db),
) -> ExplanationOut:
    """Explain a transfer proposal, alternatives considered, and impact of inaction."""
    clean_id = _clean_identifier(proposal_id, "proposal_id")
    try:
        return ExplanationOut.model_validate(explain_proposal(db, clean_id))
    except KeyError:
        raise HTTPException(
            status_code=404,
            detail=f"Proposal '{clean_id}' not found in active scenario.",
        )


@router.post(
    "/ask",
    response_model=AskResponseOut,
    dependencies=[Depends(limit_llm_requests)],
    tags=["AI Intelligence"],
)
def ask_supply_intelligence(
    payload: AskRequest,
    db: Session = Depends(get_db),
) -> AskResponseOut:
    """Convert a natural-language question into a safe structured filter and grounded answer."""
    return AskResponseOut.model_validate(
        answer_natural_language_query(db=db, question=payload.question)
    )


@router.post("/simulate", response_model=SimulationResultOut, tags=["Differentiators"])
def simulate_what_if(
    payload: SimulateRequest,
    db: Session = Depends(get_db),
) -> SimulationResultOut:
    """Run What-If overrides on an isolated clone without altering persisted database state."""
    known_fac_ids = set(db.scalars(select(Facility.id)).all())
    known_categories = set(db.scalars(select(Medicine.category)).all())

    unknown_outages = [fid for fid in payload.outage_facility_ids if fid not in known_fac_ids]
    if unknown_outages:
        raise HTTPException(
            status_code=422,
            detail=f"Unknown facility ID(s) in outage_facility_ids: {', '.join(unknown_outages)}",
        )

    unknown_fac_mults = [fid for fid in payload.facility_multipliers if fid not in known_fac_ids]
    if unknown_fac_mults:
        raise HTTPException(
            status_code=422,
            detail=f"Unknown facility ID(s) in facility_multipliers: {', '.join(unknown_fac_mults)}",
        )

    unknown_cats = [cat for cat in payload.category_multipliers if cat not in known_categories]
    if unknown_cats:
        raise HTTPException(
            status_code=422,
            detail=f"Unknown medicine category(s) in category_multipliers: {', '.join(unknown_cats)}",
        )

    return SimulationResultOut.model_validate(
        run_what_if_simulation(
            db=db,
            demand_multiplier=payload.demand_multiplier,
            category_multipliers=payload.category_multipliers,
            facility_multipliers=payload.facility_multipliers,
            supplier_delay_days=payload.supplier_delay_days,
            outage_facility_ids=payload.outage_facility_ids,
            expiry_shift_days=payload.expiry_shift_days,
        )
    )


@router.get("/backtest", response_model=BacktestResultOut, tags=["Differentiators"])
def get_backtest_comparison(db: Session = Depends(get_db)) -> BacktestResultOut:
    """Replay the last 90 days of simulated history: Reactive Baseline vs MediSync."""
    return BacktestResultOut.model_validate(run_backtest_90d(db=db))


@router.get("/proposals/{proposal_id}/pdf", tags=["Optimization & Workflow"])
def download_proposal_pdf(
    proposal_id: str,
    db: Session = Depends(get_db),
) -> Response:
    """Generate and download a ReportLab PDF transfer order for a proposal."""
    try:
        pdf_bytes = generate_proposal_pdf(db=db, proposal_id=proposal_id)
    except KeyError:
        raise HTTPException(
            status_code=404,
            detail=f"Proposal '{proposal_id}' not found in active scenario.",
        )

    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="transfer-order-{proposal_id}.pdf"'
        },
    )
