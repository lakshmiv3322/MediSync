"""Stockout prediction and FEFO batch expiry intelligence engine."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
import threading
from typing import Literal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.db_models import (
    DailyConsumption,
    Facility,
    IncomingOrder,
    InventoryBatch,
    Medicine,
)
from app.services.forecasting import (
    DEFAULT_HORIZON_DAYS,
    DemandForecast,
    forecast_demand_series,
)
from app.services.scenario_service import get_active_scenario_state

RiskLevel = Literal["Critical", "High", "Medium", "Low"]
ExpiryClassification = Literal["Safe", "Watch", "At-Risk", "Will-Expire"]
ExpiryAction = Literal["use-first", "redistribute", "discount/redirect", "return to supplier"]

SIMULATION_EXTENDED_DAYS = 90
RISK_LEVEL_ORDER = {"Critical": 0, "High": 1, "Medium": 2, "Low": 3}
EXPIRY_CLASS_ORDER = {"Will-Expire": 0, "At-Risk": 1, "Watch": 2, "Safe": 3}

# Cache only historical demand forecasts (immutable for a given scenario load).
# Stockout risk & FEFO expiry are always evaluated live from current batches/orders.
_FORECAST_CACHE: dict[tuple[str, str, str, int], dict[tuple[str, str], DemandForecast]] = {}
_FORECAST_LOCK = threading.Lock()


def clear_forecast_cache() -> None:
    """Invalidate cached demand forecasts (called when a scenario is reloaded)."""
    _FORECAST_CACHE.clear()


@dataclass(frozen=True)
class DepletionDayPoint:
    """Single day in the 30-day stock depletion simulation."""

    sim_date: date
    day_index: int
    opening_stock: float
    incoming_units: float
    expired_units: float
    demand_expected: float
    closing_stock_expected: float
    closing_stock_optimistic: float
    closing_stock_pessimistic: float
    shortage_units: float


@dataclass(frozen=True)
class StockoutAssessment:
    """Stockout risk output for a single (facility, medicine) pair."""

    facility_id: str
    facility_name: str
    facility_type: str
    medicine_id: str
    medicine_name: str
    category: str
    criticality_tier: int
    criticality_weight: float
    cold_chain_required: bool
    supplier_lead_time_days: int
    current_stock: int
    incoming_stock_30d: int
    forecast_method: str
    avg_daily_forecast: float
    forecast_30d_total: float
    days_of_cover_expected: float
    days_of_cover_optimistic: float
    days_of_cover_pessimistic: float
    predicted_stockout_date: date | None
    stockout_date_earliest: date | None
    stockout_date_latest: date | None
    units_short_30d: float
    risk_score: float
    risk_level: RiskLevel
    transfer_recommended_over_procure: bool


@dataclass(frozen=True)
class BatchExpiryAssessment:
    """FEFO expiry risk assessment for a single inventory batch."""

    batch_id: str
    facility_id: str
    facility_name: str
    medicine_id: str
    medicine_name: str
    category: str
    criticality_tier: int
    unit_cost: float
    quantity: int
    expiry_date: date
    days_to_expiry: int
    expected_consumed_before_expiry: float
    projected_wastage_units: float
    value_at_risk: float
    classification: ExpiryClassification
    recommended_action: ExpiryAction


@dataclass(frozen=True)
class PairIntelligence:
    """Combined forecasting, stockout depletion curve, and expiry analysis for one pair."""

    assessment: StockoutAssessment
    forecast: DemandForecast
    history_30d: list[tuple[date, float]]
    depletion_curve: list[DepletionDayPoint]
    batch_expiries: list[BatchExpiryAssessment]


def _extend_daily_demands(
    forecast: DemandForecast,
    total_days: int,
    bound: Literal["mean", "lower_80", "upper_80"],
) -> list[float]:
    """Extract daily demand list up to ``total_days`` by cycling the 7-day tail."""
    pts = forecast.points
    if not pts:
        return [0.0] * total_days
    base = [getattr(p, bound) for p in pts]
    if total_days <= len(base):
        return base[:total_days]
    tail_cycle = base[-7:] if len(base) >= 7 else base
    extended = list(base)
    while len(extended) < total_days:
        idx = (len(extended) - len(base)) % len(tail_cycle)
        extended.append(tail_cycle[idx])
    return extended


def _simulate_depletion_path(
    batches: list[InventoryBatch],
    incoming_orders: list[IncomingOrder],
    daily_demands: list[float],
    reference_date: date,
    shelf_life_days: int,
) -> tuple[float, date | None, float, list[dict[str, float]]]:
    """Simulate day-by-day FEFO stock depletion across ``daily_demands``.

    Returns:
        (days_of_cover, first_stockout_date, units_short_30d, daily_records)
    """
    # Active lots sorted earliest expiry first: [expiry_date, remaining_qty]
    lots: list[list] = [
        [b.expiry_date, float(b.quantity)]
        for b in sorted(batches, key=lambda x: (x.expiry_date, x.batch_id))
        if b.quantity > 0 and b.expiry_date > reference_date
    ]

    orders_by_day: dict[int, list[int]] = defaultdict(list)
    for order in incoming_orders:
        if order.status not in ("in_transit", "ordered") or order.quantity <= 0:
            continue
        delta_days = (order.expected_arrival_date - reference_date).days
        if 1 <= delta_days <= len(daily_demands):
            orders_by_day[delta_days].append(order.quantity)

    first_stockout_day: float | None = None
    first_stockout_date: date | None = None
    units_short_30d = 0.0
    daily_records: list[dict[str, float]] = []

    for day_idx, demand_today in enumerate(daily_demands, start=1):
        cur_date = reference_date + timedelta(days=day_idx)

        # Dispose lots expired prior to today
        expired_today = 0.0
        still_valid: list[list] = []
        for lot_exp, lot_qty in lots:
            if lot_exp < cur_date:
                expired_today += lot_qty
            elif lot_qty > 1e-9:
                still_valid.append([lot_exp, lot_qty])
        lots = still_valid

        # Receive confirmed incoming orders scheduled for today
        incoming_today = 0.0
        for arr_qty in orders_by_day.get(day_idx, ()):
            incoming_today += float(arr_qty)
            lots.append([cur_date + timedelta(days=shelf_life_days), float(arr_qty)])
        if incoming_today > 0:
            lots.sort(key=lambda x: x[0])

        opening_stock = sum(l[1] for l in lots)
        demand = max(0.0, float(demand_today))

        if opening_stock >= demand:
            to_consume = demand
            shortage_today = 0.0
            for lot in lots:
                if to_consume <= 1e-9:
                    break
                take = min(lot[1], to_consume)
                lot[1] -= take
                to_consume -= take
        else:
            shortage_today = demand - opening_stock
            if first_stockout_day is None and demand > 1e-9:
                fraction = opening_stock / demand
                first_stockout_day = (day_idx - 1) + fraction
                first_stockout_date = cur_date
            for lot in lots:
                lot[1] = 0.0

        closing_stock = sum(l[1] for l in lots)
        if (
            first_stockout_day is None
            and demand > 1e-9
            and closing_stock <= 1e-6
        ):
            first_stockout_day = float(day_idx)
            first_stockout_date = cur_date

        if day_idx <= 30:
            units_short_30d += shortage_today

        daily_records.append(
            {
                "opening_stock": round(opening_stock, 2),
                "incoming_units": round(incoming_today, 2),
                "expired_units": round(expired_today, 2),
                "demand": round(demand, 2),
                "closing_stock": round(closing_stock, 2),
                "shortage": round(shortage_today, 2),
            }
        )

    avg_rate = (
        sum(daily_demands[:30]) / min(30, len(daily_demands))
        if daily_demands
        else 0.0
    )

    if first_stockout_day is not None:
        days_of_cover = round(first_stockout_day, 1)
    elif avg_rate <= 1e-6:
        initial_stock = sum(b.quantity for b in batches if b.expiry_date > reference_date)
        days_of_cover = 365.0 if initial_stock > 0 else 0.0
    else:
        final_stock = daily_records[-1]["closing_stock"] if daily_records else 0.0
        days_of_cover = min(365.0, round(len(daily_demands) + final_stock / avg_rate, 1))

    return days_of_cover, first_stockout_date, round(units_short_30d, 2), daily_records


def _compute_risk_score_and_level(
    days_of_cover: float,
    units_short_30d: float,
    forecast_30d_total: float,
    criticality_weight: float,
    supplier_lead_time_days: int,
) -> tuple[float, RiskLevel]:
    """Compute a bounded 0-100 risk score and categorical level."""
    if forecast_30d_total <= 0.01:
        return 0.0, "Low"

    urgency = max(0.0, 1.0 - min(days_of_cover, 30.0) / 30.0) ** 1.3
    shortage_ratio = min(1.0, units_short_30d / max(forecast_30d_total, 1e-6))
    tier_norm = min(1.0, max(0.0, criticality_weight / 3.0))
    tier_multiplier = 0.70 + 0.30 * tier_norm

    base_risk = 0.60 * urgency + 0.40 * shortage_ratio
    lead_time_bump = (
        0.08
        if (units_short_30d > 0.0 and days_of_cover < supplier_lead_time_days)
        else 0.0
    )
    score = round(min(100.0, max(0.0, (base_risk * tier_multiplier + lead_time_bump) * 100.0)), 1)

    if score >= 70.0 or days_of_cover <= 5.0:
        level: RiskLevel = "Critical"
    elif score >= 45.0 or days_of_cover <= 10.0:
        level = "High"
    elif score >= 20.0 or days_of_cover <= 20.0:
        level = "Medium"
    else:
        level = "Low"

    return score, level


def analyze_batches_fefo(
    facility: Facility,
    medicine: Medicine,
    batches: list[InventoryBatch],
    forecast: DemandForecast,
    reference_date: date,
) -> list[BatchExpiryAssessment]:
    """Evaluate per-batch expected consumption and projected expiry wastage under FEFO."""
    if not batches:
        return []

    sorted_batches = sorted(batches, key=lambda b: (b.expiry_date, b.batch_id))
    max_days = max(
        1,
        max((b.expiry_date - reference_date).days for b in sorted_batches),
    )
    max_sim_days = min(max_days, 730)
    demands = _extend_daily_demands(forecast, max_sim_days, "mean")

    active_state: list[dict] = []
    assessments_by_id: dict[str, BatchExpiryAssessment] = {}

    for b in sorted_batches:
        dte = (b.expiry_date - reference_date).days
        if dte <= 0:
            wastage = float(b.quantity)
            assessments_by_id[b.batch_id] = BatchExpiryAssessment(
                batch_id=b.batch_id,
                facility_id=facility.id,
                facility_name=facility.name,
                medicine_id=medicine.id,
                medicine_name=medicine.name,
                category=medicine.category,
                criticality_tier=medicine.criticality_tier,
                unit_cost=medicine.unit_cost,
                quantity=b.quantity,
                expiry_date=b.expiry_date,
                days_to_expiry=dte,
                expected_consumed_before_expiry=0.0,
                projected_wastage_units=round(wastage, 2),
                value_at_risk=round(wastage * medicine.unit_cost, 2),
                classification="Will-Expire",
                recommended_action="return to supplier",
            )
        else:
            active_state.append(
                {
                    "batch": b,
                    "days_to_expiry": dte,
                    "remaining": float(b.quantity),
                    "consumed": 0.0,
                }
            )

    for day_idx in range(1, max_sim_days + 1):
        demand_left = demands[day_idx - 1]
        for st in active_state:
            if demand_left <= 1e-9:
                break
            if day_idx <= st["days_to_expiry"] and st["remaining"] > 1e-9:
                take = min(st["remaining"], demand_left)
                st["remaining"] -= take
                st["consumed"] += take
                demand_left -= take

    for st in active_state:
        b: InventoryBatch = st["batch"]
        dte: int = st["days_to_expiry"]
        # If batch expires beyond our 730-day sim horizon and still has remaining,
        # extrapolate steady rate beyond 730 days so ultra-long shelf life isn't marked wasted.
        if dte > max_sim_days and st["remaining"] > 1e-9 and forecast.avg_daily_forecast > 0:
            extra_capacity = (dte - max_sim_days) * forecast.avg_daily_forecast
            extra_take = min(st["remaining"], extra_capacity)
            st["consumed"] += extra_take
            st["remaining"] -= extra_take

        consumed = round(st["consumed"], 2)
        wastage = round(max(0.0, st["remaining"]), 2)
        if wastage < 0.5:
            wastage = 0.0
            consumed = float(b.quantity)

        val_at_risk = round(wastage * medicine.unit_cost, 2)
        wastage_ratio = (wastage / b.quantity) if b.quantity > 0 else 0.0

        if wastage > 0.0 and (
            dte <= 7 or (dte <= 14 and wastage_ratio >= 0.75)
        ):
            classification: ExpiryClassification = "Will-Expire"
            action: ExpiryAction = (
                "return to supplier"
                if (dte <= 3 or wastage_ratio >= 0.75)
                else "discount/redirect"
            )
        elif wastage > 0.0:
            classification = "At-Risk"
            action = "redistribute" if dte >= 10 else "discount/redirect"
        elif dte <= 45:
            classification = "Watch"
            action = "use-first"
        else:
            classification = "Safe"
            action = "use-first"

        assessments_by_id[b.batch_id] = BatchExpiryAssessment(
            batch_id=b.batch_id,
            facility_id=facility.id,
            facility_name=facility.name,
            medicine_id=medicine.id,
            medicine_name=medicine.name,
            category=medicine.category,
            criticality_tier=medicine.criticality_tier,
            unit_cost=medicine.unit_cost,
            quantity=b.quantity,
            expiry_date=b.expiry_date,
            days_to_expiry=dte,
            expected_consumed_before_expiry=consumed,
            projected_wastage_units=wastage,
            value_at_risk=val_at_risk,
            classification=classification,
            recommended_action=action,
        )

    return [assessments_by_id[b.batch_id] for b in sorted_batches]


def _get_cache_key(db: Session, ref_date: date) -> tuple[str, str, str, int]:
    active = get_active_scenario_state(db)
    bind_url = str(db.get_bind().url) if db.get_bind() is not None else "default"
    scen_name = active.name if active else "unknown"
    loaded_iso = active.loaded_at.isoformat() if (active and active.loaded_at) else ref_date.isoformat()
    cons_count = db.scalar(select(func.count()).select_from(DailyConsumption)) or 0
    return (bind_url, scen_name, loaded_iso, int(cons_count))


def _load_or_compute_all_forecasts(
    db: Session,
    reference_date: date,
) -> dict[tuple[str, str], DemandForecast]:
    """Fetch all historical demand series and cache their 30-day forecasts thread-safely."""
    cache_key = _get_cache_key(db, reference_date)
    if cache_key in _FORECAST_CACHE:
        return _FORECAST_CACHE[cache_key]

    with _FORECAST_LOCK:
        if cache_key in _FORECAST_CACHE:
            return _FORECAST_CACHE[cache_key]

        rows = db.execute(
            select(
                DailyConsumption.facility_id,
                DailyConsumption.medicine_id,
                DailyConsumption.quantity,
            ).order_by(
                DailyConsumption.facility_id,
                DailyConsumption.medicine_id,
                DailyConsumption.consumption_date.asc(),
            )
        ).all()

        grouped: dict[tuple[str, str], list[float]] = defaultdict(list)
        for fid, mid, qty in rows:
            grouped[(fid, mid)].append(float(qty))

        forecasts: dict[tuple[str, str], DemandForecast] = {}
        for (fid, mid), hist in grouped.items():
            forecasts[(fid, mid)] = forecast_demand_series(
                facility_id=fid,
                medicine_id=mid,
                historical_quantities=hist,
                reference_date=reference_date,
                horizon_days=DEFAULT_HORIZON_DAYS,
            )

        if len(_FORECAST_CACHE) >= 4:
            _FORECAST_CACHE.clear()
        _FORECAST_CACHE[cache_key] = forecasts
        return forecasts


def _evaluate_pair(
    facility: Facility,
    medicine: Medicine,
    batches: list[InventoryBatch],
    incoming_orders: list[IncomingOrder],
    forecast: DemandForecast,
    reference_date: date,
    history_30d: list[tuple[date, float]] | None = None,
) -> PairIntelligence:
    """Run stockout simulation and FEFO expiry evaluation for one (facility, medicine)."""
    exp_demands = _extend_daily_demands(forecast, SIMULATION_EXTENDED_DAYS, "mean")
    opt_demands = _extend_daily_demands(forecast, SIMULATION_EXTENDED_DAYS, "lower_80")
    pes_demands = _extend_daily_demands(forecast, SIMULATION_EXTENDED_DAYS, "upper_80")

    doc_exp, date_exp, short_30d, exp_records = _simulate_depletion_path(
        batches, incoming_orders, exp_demands, reference_date, medicine.shelf_life_days
    )
    doc_opt, date_opt, _, opt_records = _simulate_depletion_path(
        batches, incoming_orders, opt_demands, reference_date, medicine.shelf_life_days
    )
    doc_pes, date_pes, _, pes_records = _simulate_depletion_path(
        batches, incoming_orders, pes_demands, reference_date, medicine.shelf_life_days
    )

    current_stock = sum(b.quantity for b in batches if b.expiry_date > reference_date)
    horizon_end = reference_date + timedelta(days=30)
    incoming_30d = sum(
        o.quantity
        for o in incoming_orders
        if o.status in ("in_transit", "ordered")
        and reference_date < o.expected_arrival_date <= horizon_end
    )

    risk_score, risk_level = _compute_risk_score_and_level(
        days_of_cover=doc_exp,
        units_short_30d=short_30d,
        forecast_30d_total=forecast.forecast_30d_total,
        criticality_weight=medicine.criticality_weight,
        supplier_lead_time_days=medicine.supplier_lead_time_days,
    )

    # Show predicted stockout date when expected depletion occurs within 30 days
    # (or shortage occurs in the 30-day window).
    show_stockout = (date_exp is not None and doc_exp <= 30.05) or short_30d > 0.0
    pred_date = date_exp if show_stockout else None
    earliest_date = date_pes if show_stockout else (date_pes if doc_pes <= 30.05 else None)
    latest_date = date_opt if show_stockout else None

    assessment = StockoutAssessment(
        facility_id=facility.id,
        facility_name=facility.name,
        facility_type=facility.facility_type,
        medicine_id=medicine.id,
        medicine_name=medicine.name,
        category=medicine.category,
        criticality_tier=medicine.criticality_tier,
        criticality_weight=medicine.criticality_weight,
        cold_chain_required=medicine.cold_chain_required,
        supplier_lead_time_days=medicine.supplier_lead_time_days,
        current_stock=current_stock,
        incoming_stock_30d=incoming_30d,
        forecast_method=forecast.method,
        avg_daily_forecast=forecast.avg_daily_forecast,
        forecast_30d_total=forecast.forecast_30d_total,
        days_of_cover_expected=doc_exp,
        days_of_cover_optimistic=doc_opt,
        days_of_cover_pessimistic=doc_pes,
        predicted_stockout_date=pred_date,
        stockout_date_earliest=earliest_date,
        stockout_date_latest=latest_date,
        units_short_30d=short_30d,
        risk_score=risk_score,
        risk_level=risk_level,
        transfer_recommended_over_procure=bool(
            short_30d > 0.0 and doc_exp < medicine.supplier_lead_time_days
        ),
    )

    depletion_curve: list[DepletionDayPoint] = []
    for day_idx in range(DEFAULT_HORIZON_DAYS):
        rec_e = exp_records[day_idx]
        rec_o = opt_records[day_idx]
        rec_p = pes_records[day_idx]
        depletion_curve.append(
            DepletionDayPoint(
                sim_date=reference_date + timedelta(days=day_idx + 1),
                day_index=day_idx + 1,
                opening_stock=rec_e["opening_stock"],
                incoming_units=rec_e["incoming_units"],
                expired_units=rec_e["expired_units"],
                demand_expected=rec_e["demand"],
                closing_stock_expected=rec_e["closing_stock"],
                closing_stock_optimistic=rec_o["closing_stock"],
                closing_stock_pessimistic=rec_p["closing_stock"],
                shortage_units=rec_e["shortage"],
            )
        )

    batch_expiries = analyze_batches_fefo(
        facility=facility,
        medicine=medicine,
        batches=batches,
        forecast=forecast,
        reference_date=reference_date,
    )

    return PairIntelligence(
        assessment=assessment,
        forecast=forecast,
        history_30d=history_30d or [],
        depletion_curve=depletion_curve,
        batch_expiries=batch_expiries,
    )


def compute_network_intelligence(
    db: Session,
) -> tuple[date, list[StockoutAssessment], list[BatchExpiryAssessment]]:
    """Compute stockout risks and batch expiry intelligence across the active network."""
    active = get_active_scenario_state(db)
    reference_date = active.reference_date if active else settings.reference_date

    facilities = {f.id: f for f in db.scalars(select(Facility).order_by(Facility.id)).all()}
    medicines = {m.id: m for m in db.scalars(select(Medicine).order_by(Medicine.id)).all()}

    batches_by_pair: dict[tuple[str, str], list[InventoryBatch]] = defaultdict(list)
    for b in db.scalars(select(InventoryBatch)).all():
        batches_by_pair[(b.facility_id, b.medicine_id)].append(b)

    orders_by_pair: dict[tuple[str, str], list[IncomingOrder]] = defaultdict(list)
    for o in db.scalars(select(IncomingOrder)).all():
        orders_by_pair[(o.facility_id, o.medicine_id)].append(o)

    forecasts = _load_or_compute_all_forecasts(db, reference_date)

    risk_items: list[StockoutAssessment] = []
    expiry_items: list[BatchExpiryAssessment] = []

    for fid, fac in facilities.items():
        for mid, med in medicines.items():
            pair_batches = batches_by_pair.get((fid, mid), [])
            pair_orders = orders_by_pair.get((fid, mid), [])
            fc = forecasts.get((fid, mid))
            if fc is None:
                fc = forecast_demand_series(fid, mid, [], reference_date)

            # Skip non-applicable facility-medicine pairs with zero stock, orders, and demand
            if not pair_batches and not pair_orders and fc.forecast_30d_total <= 0.01:
                continue

            intel = _evaluate_pair(
                facility=fac,
                medicine=med,
                batches=pair_batches,
                incoming_orders=pair_orders,
                forecast=fc,
                reference_date=reference_date,
            )
            risk_items.append(intel.assessment)
            expiry_items.extend(intel.batch_expiries)

    risk_items.sort(
        key=lambda r: (
            RISK_LEVEL_ORDER[r.risk_level],
            -r.risk_score,
            r.days_of_cover_expected,
            r.facility_id,
            r.medicine_id,
        )
    )
    expiry_items.sort(
        key=lambda e: (
            EXPIRY_CLASS_ORDER[e.classification],
            -e.value_at_risk,
            e.days_to_expiry,
            e.facility_id,
            e.medicine_id,
            e.batch_id,
        )
    )
    return reference_date, risk_items, expiry_items


def compute_pair_intelligence(
    db: Session,
    facility_id: str,
    medicine_id: str,
) -> PairIntelligence:
    """Compute detailed forecast, depletion curve, and expiry status for one pair."""
    active = get_active_scenario_state(db)
    reference_date = active.reference_date if active else settings.reference_date

    facility = db.get(Facility, facility_id)
    medicine = db.get(Medicine, medicine_id)
    if facility is None or medicine is None:
        raise KeyError((facility_id, medicine_id))

    batches = list(
        db.scalars(
            select(InventoryBatch)
            .where(InventoryBatch.facility_id == facility_id)
            .where(InventoryBatch.medicine_id == medicine_id)
        ).all()
    )
    orders = list(
        db.scalars(
            select(IncomingOrder)
            .where(IncomingOrder.facility_id == facility_id)
            .where(IncomingOrder.medicine_id == medicine_id)
        ).all()
    )

    cons_rows = db.execute(
        select(DailyConsumption.consumption_date, DailyConsumption.quantity)
        .where(DailyConsumption.facility_id == facility_id)
        .where(DailyConsumption.medicine_id == medicine_id)
        .order_by(DailyConsumption.consumption_date.asc())
    ).all()

    history_vals = [float(qty) for _, qty in cons_rows]
    history_30d = [(c_date, float(qty)) for c_date, qty in cons_rows[-30:]]

    cache_key = _get_cache_key(db, reference_date)
    cached_map = _FORECAST_CACHE.get(cache_key)
    if cached_map and (facility_id, medicine_id) in cached_map:
        fc = cached_map[(facility_id, medicine_id)]
    else:
        fc = forecast_demand_series(
            facility_id=facility_id,
            medicine_id=medicine_id,
            historical_quantities=history_vals,
            reference_date=reference_date,
            horizon_days=DEFAULT_HORIZON_DAYS,
        )

    return _evaluate_pair(
        facility=facility,
        medicine=medicine,
        batches=batches,
        incoming_orders=orders,
        forecast=fc,
        reference_date=reference_date,
        history_30d=history_30d,
    )
