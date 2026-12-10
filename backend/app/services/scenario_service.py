"""Service layer for loading, listing, and querying simulation scenarios in SQLite."""

from __future__ import annotations

from datetime import UTC, datetime
import json

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.data.generator import (
    SCENARIO_CATALOG,
    GeneratedDataset,
    generate_scenario_dataset,
)
from app.models.db_models import (
    AuditLog,
    DailyConsumption,
    Facility,
    IncomingOrder,
    InventoryBatch,
    Medicine,
    OptimizationRun,
    ProcurementRecommendation,
    ScenarioState,
    TransferProposal,
    TransportRoute,
)
from app.models.schemas import ScenarioCounts, ScenarioLoadResponse


def ensure_scenario_catalog(db: Session) -> None:
    """Ensure all registered scenarios exist in the scenarios metadata table."""
    existing = {
        row.name: row
        for row in db.scalars(select(ScenarioState)).all()
    }
    changed = False
    for spec in SCENARIO_CATALOG.values():
        if spec.name not in existing:
            db.add(
                ScenarioState(
                    name=spec.name,
                    display_name=spec.display_name,
                    description=spec.description,
                    seed=settings.simulation_seed,
                    reference_date=settings.reference_date,
                    vehicle_default_capacity=spec.vehicle_default_capacity,
                    expected_facilities=spec.expected_facilities,
                    expected_medicines=spec.expected_medicines,
                    is_active=False,
                    loaded_at=None,
                )
            )
            changed = True
    if changed:
        db.commit()


def get_active_scenario_state(db: Session) -> ScenarioState | None:
    """Return the currently active scenario row, or None if not yet initialized."""
    return db.scalar(select(ScenarioState).where(ScenarioState.is_active.is_(True)))


def get_current_counts(db: Session) -> ScenarioCounts:
    """Return current row counts for all supply-chain tables."""
    return ScenarioCounts(
        facilities=db.scalar(select(func.count()).select_from(Facility)) or 0,
        medicines=db.scalar(select(func.count()).select_from(Medicine)) or 0,
        inventory_batches=db.scalar(select(func.count()).select_from(InventoryBatch)) or 0,
        daily_consumption_records=db.scalar(select(func.count()).select_from(DailyConsumption)) or 0,
        incoming_orders=db.scalar(select(func.count()).select_from(IncomingOrder)) or 0,
        transport_routes=db.scalar(select(func.count()).select_from(TransportRoute)) or 0,
    )


def load_scenario(
    db: Session,
    scenario_name: str,
    seed: int | None = None,
) -> ScenarioLoadResponse:
    """Deterministically generate and persist a scenario into SQLite atomically."""
    if scenario_name not in SCENARIO_CATALOG:
        raise KeyError(scenario_name)

    ensure_scenario_catalog(db)

    effective_seed = settings.simulation_seed if seed is None else seed
    dataset: GeneratedDataset = generate_scenario_dataset(
        scenario_name=scenario_name,
        seed=effective_seed,
        reference_date=settings.reference_date,
    )

    # Clear child tables before parent tables to respect SQLite foreign keys
    db.execute(delete(AuditLog))
    db.execute(delete(OptimizationRun))
    db.execute(delete(ProcurementRecommendation))
    db.execute(delete(TransferProposal))
    db.execute(delete(DailyConsumption))
    db.execute(delete(InventoryBatch))
    db.execute(delete(IncomingOrder))
    db.execute(delete(TransportRoute))
    db.execute(delete(Facility))
    db.execute(delete(Medicine))

    conn = db.connection()
    if dataset.facilities:
        conn.execute(Facility.__table__.insert(), dataset.facilities)
    if dataset.medicines:
        conn.execute(Medicine.__table__.insert(), dataset.medicines)
    if dataset.inventory_batches:
        conn.execute(InventoryBatch.__table__.insert(), dataset.inventory_batches)
    if dataset.daily_consumption:
        if db.get_bind() is not None and db.get_bind().dialect.name == "sqlite":
            raw_cur = conn.connection.cursor()
            try:
                raw_cur.executemany(
                    "INSERT INTO daily_consumption (facility_id, medicine_id, consumption_date, quantity) VALUES (?, ?, ?, ?)",
                    [
                        (
                            r["facility_id"],
                            r["medicine_id"],
                            r["consumption_date"].isoformat(),
                            r["quantity"],
                        )
                        for r in dataset.daily_consumption
                    ],
                )
            finally:
                raw_cur.close()
        else:
            conn.execute(DailyConsumption.__table__.insert(), dataset.daily_consumption)
    if dataset.incoming_orders:
        conn.execute(IncomingOrder.__table__.insert(), dataset.incoming_orders)
    if dataset.transport_routes:
        conn.execute(TransportRoute.__table__.insert(), dataset.transport_routes)

    now_utc = datetime.now(UTC).replace(tzinfo=None)
    for state in db.scalars(select(ScenarioState)).all():
        if state.name == scenario_name:
            state.is_active = True
            state.seed = effective_seed
            state.reference_date = dataset.reference_date
            state.loaded_at = now_utc
        else:
            state.is_active = False

    db.add(
        AuditLog(
            timestamp=now_utc,
            actor="system",
            action="SCENARIO_LOADED",
            entity_type="Scenario",
            entity_id=scenario_name,
            previous_status=None,
            new_status="active",
            details_json=json.dumps({"seed": effective_seed}),
        )
    )

    db.commit()

    from app.services.backtest import clear_backtest_cache
    from app.services.explainer import clear_explanation_cache
    from app.services.risk_engine import clear_forecast_cache

    clear_forecast_cache()
    clear_explanation_cache()
    clear_backtest_cache()

    counts = ScenarioCounts(
        facilities=len(dataset.facilities),
        medicines=len(dataset.medicines),
        inventory_batches=len(dataset.inventory_batches),
        daily_consumption_records=len(dataset.daily_consumption),
        incoming_orders=len(dataset.incoming_orders),
        transport_routes=len(dataset.transport_routes),
    )

    return ScenarioLoadResponse(
        status="loaded",
        scenario=scenario_name,
        seed=effective_seed,
        reference_date=dataset.reference_date,
        counts=counts,
    )


def bootstrap_default_scenario(db: Session) -> None:
    """Seed the default scenario on startup if no scenario is active yet."""
    ensure_scenario_catalog(db)
    active = get_active_scenario_state(db)
    has_facilities = (db.scalar(select(func.count()).select_from(Facility)) or 0) > 0
    if active is None or not has_facilities:
        target = settings.default_scenario
        if target not in SCENARIO_CATALOG:
            target = "full_network"
        load_scenario(db, target, seed=settings.simulation_seed)
