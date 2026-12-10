"""REST API endpoints for MediSync Phase 1 data, inventory, and scenarios."""

from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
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
    FacilityOut,
    HealthOut,
    IncomingOrderOut,
    InventoryBatchOut,
    InventoryPositionOut,
    MedicineOut,
    ScenarioLoadResponse,
    ScenarioOut,
    TransportRouteOut,
)
from app.services.scenario_service import (
    ensure_scenario_catalog,
    get_active_scenario_state,
    get_current_counts,
    load_scenario,
)

router = APIRouter()

NEAR_EXPIRY_DAYS = 30


def _active_reference_date(db: Session):
    active = get_active_scenario_state(db)
    return active.reference_date if active else settings.reference_date


@router.get("/health", response_model=HealthOut, tags=["System"])
def health_check(db: Session = Depends(get_db)) -> HealthOut:
    """Return service health, active scenario, and database row counts."""
    ensure_scenario_catalog(db)
    active = get_active_scenario_state(db)
    return HealthOut(
        status="ok",
        app_name=settings.app_name,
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
        default=None, ge=0, description="Only return batches expiring within N days"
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
    seed: int | None = Query(default=None, description="Optional override seed (default 42)"),
    db: Session = Depends(get_db),
) -> ScenarioLoadResponse:
    """Deterministically generate and persist the requested scenario in SQLite."""
    if name not in SCENARIO_CATALOG:
        raise HTTPException(
            status_code=404,
            detail=f"Unknown scenario '{name}'. Available scenarios: {sorted(SCENARIO_CATALOG)}",
        )
    return load_scenario(db=db, scenario_name=name, seed=seed)
