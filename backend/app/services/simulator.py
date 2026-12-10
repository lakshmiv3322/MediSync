"""Non-mutating What-If supply-chain stress-test simulator."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import timedelta
import math
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.db_models import (
    DailyConsumption,
    Facility,
    IncomingOrder,
    InventoryBatch,
    Medicine,
    TransportRoute,
)
from app.services.forecasting import (
    DEFAULT_HORIZON_DAYS,
    DemandForecast,
    ForecastPoint,
    forecast_demand_series,
)
from app.services.optimizer import solve_medicine_redistribution
from app.services.policy import (
    PROCUREMENT_TARGET_DAYS,
    compute_statistical_safety_stock,
    get_service_level_and_z,
)
from app.services.proposal_workflow import get_proposal_plan
from app.services.risk_engine import (
    BatchExpiryAssessment,
    StockoutAssessment,
    _evaluate_pair,
    _load_or_compute_all_forecasts,
    compute_network_intelligence,
)
from app.services.scenario_service import get_active_scenario_state


@dataclass
class _SimFacility:
    id: str
    name: str
    facility_type: str
    region: str
    latitude: float
    longitude: float
    storage_capacity: int
    cold_chain_capable: bool


@dataclass
class _SimMedicine:
    id: str
    name: str
    category: str
    criticality_tier: int
    criticality_weight: float
    unit_cost: float
    unit_volume: float
    cold_chain_required: bool
    shelf_life_days: int
    supplier_lead_time_days: int


@dataclass
class _SimBatch:
    batch_id: str
    facility_id: str
    medicine_id: str
    quantity: int
    expiry_date: Any
    received_date: Any


@dataclass
class _SimOrder:
    id: str
    facility_id: str
    medicine_id: str
    quantity: int
    order_date: Any
    expected_arrival_date: Any
    status: str


@dataclass
class _SimRoute:
    id: str
    from_facility_id: str
    to_facility_id: str
    distance_km: float
    transit_time_hours: float
    vehicle_capacity_units: int
    cold_chain_vehicle: bool
    transport_cost_per_unit: float


def _scale_forecast(base_fc: DemandForecast, multiplier: float) -> DemandForecast:
    """Scale an additive Holt-Winters / moving-average forecast by a demand multiplier.

    Additive exponential smoothing is homogeneous of degree 1 under scalar demand
    scaling, so scaling the baseline points and residual std preserves exact seasonal
    profile and 80% bounds without re-running 114 nonlinear SciPy fits per slider move.
    """
    if abs(multiplier - 1.0) <= 1e-6:
        return base_fc
    scaled_points = [
        ForecastPoint(
            forecast_date=pt.forecast_date,
            day_index=pt.day_index,
            mean=round(max(0.0, pt.mean * multiplier), 3),
            lower_80=round(max(0.0, pt.lower_80 * multiplier), 3),
            upper_80=round(max(0.0, pt.upper_80 * multiplier), 3),
        )
        for pt in base_fc.points
    ]
    total = round(sum(p.mean for p in scaled_points), 2)
    horizon = max(1, len(scaled_points))
    return DemandForecast(
        facility_id=base_fc.facility_id,
        medicine_id=base_fc.medicine_id,
        method=base_fc.method,
        residual_std=round(base_fc.residual_std * multiplier, 4),
        avg_daily_forecast=round(total / horizon, 3),
        forecast_30d_total=total,
        points=scaled_points,
    )


def _compute_in_memory_procurement(
    risk_items: list[StockoutAssessment],
    medicines: dict[str, _SimMedicine],
    forecasts: dict[tuple[str, str], DemandForecast],
    orders_by_pair: dict[tuple[str, str], list[_SimOrder]],
    proposals: list[dict[str, Any]],
) -> tuple[int, int, float]:
    """Compute in-memory procurement summary without writing to SQLite."""
    incoming_by_pair: dict[tuple[str, str], int] = defaultdict(int)
    for key, ord_list in orders_by_pair.items():
        incoming_by_pair[key] = sum(
            o.quantity for o in ord_list if o.status in ("in_transit", "ordered") and o.quantity > 0
        )

    trf_in: dict[tuple[str, str], int] = defaultdict(int)
    trf_out: dict[tuple[str, str], int] = defaultdict(int)
    for prop in proposals:
        if prop.get("hop_group_id") is None:
            trf_in[(prop["to_facility_id"], prop["medicine_id"])] += prop["quantity"]
            trf_out[(prop["from_facility_id"], prop["medicine_id"])] += prop["quantity"]
        else:
            if prop.get("hop_sequence", 1) == 1:
                trf_out[(prop["from_facility_id"], prop["medicine_id"])] += prop["quantity"]
            else:
                trf_in[(prop["to_facility_id"], prop["medicine_id"])] += prop["quantity"]

    orders_count = 0
    total_qty = 0
    total_cost = 0.0

    for risk in risk_items:
        fid, mid = risk.facility_id, risk.medicine_id
        med = medicines[mid]
        mean_daily = risk.avg_daily_forecast
        if mean_daily <= 0.01:
            continue

        fc = forecasts.get((fid, mid))
        residual_std = fc.residual_std if fc else 0.10 * mean_daily
        _, _ = get_service_level_and_z(med.criticality_tier)
        ss = compute_statistical_safety_stock(
            mean_daily, residual_std, med.supplier_lead_time_days, med.criticality_tier
        )
        rop = mean_daily * med.supplier_lead_time_days + ss
        target_stock = mean_daily * PROCUREMENT_TARGET_DAYS + ss

        eff_inv = max(
            0,
            risk.current_stock
            + incoming_by_pair.get((fid, mid), 0)
            + trf_in.get((fid, mid), 0)
            - trf_out.get((fid, mid), 0),
        )
        days_until_rop = (eff_inv - rop) / mean_daily
        if eff_inv <= rop:
            qty = max(1, int(math.ceil(target_stock - eff_inv)))
        elif days_until_rop <= 14.0:
            qty = max(1, int(math.ceil(target_stock - rop)))
        else:
            continue

        orders_count += 1
        total_qty += qty
        total_cost += qty * med.unit_cost

    return orders_count, total_qty, round(total_cost, 2)


def run_what_if_simulation(
    db: Session,
    demand_multiplier: float = 1.0,
    category_multipliers: dict[str, float] | None = None,
    facility_multipliers: dict[str, float] | None = None,
    supplier_delay_days: int = 0,
    outage_facility_ids: list[str] | None = None,
    expiry_shift_days: int = 0,
) -> dict[str, Any]:
    """Run forecast, risk, OR-Tools optimization, and procurement on an isolated in-memory clone.

    Strictly read-only with respect to SQLite: base tables are never altered.
    """
    cat_mults = {k.lower(): float(v) for k, v in (category_multipliers or {}).items()}
    fac_mults = {k: float(v) for k, v in (facility_multipliers or {}).items()}
    outage_set = set(outage_facility_ids or [])

    active = get_active_scenario_state(db)
    ref_date = active.reference_date if active else settings.reference_date

    # 1. Baseline snapshot (read-only; procurement computed in-memory to avoid any DB write)
    _, base_risks, base_expiries = compute_network_intelligence(db)
    base_plan = get_proposal_plan(db)
    base_forecasts = _load_or_compute_all_forecasts(db, ref_date)

    fac_rows = db.scalars(select(Facility).order_by(Facility.id)).all()
    med_rows = db.scalars(select(Medicine).order_by(Medicine.criticality_tier, Medicine.id)).all()
    batch_rows = db.scalars(select(InventoryBatch)).all()
    order_rows = db.scalars(select(IncomingOrder)).all()
    route_rows = db.scalars(select(TransportRoute)).all()

    base_meds_map: dict[str, _SimMedicine] = {
        m.id: _SimMedicine(
            id=m.id,
            name=m.name,
            category=m.category,
            criticality_tier=m.criticality_tier,
            criticality_weight=m.criticality_weight,
            unit_cost=m.unit_cost,
            unit_volume=m.unit_volume,
            cold_chain_required=m.cold_chain_required,
            shelf_life_days=m.shelf_life_days,
            supplier_lead_time_days=m.supplier_lead_time_days,
        )
        for m in med_rows
    }
    base_orders_by_pair: dict[tuple[str, str], list[_SimOrder]] = defaultdict(list)
    for o in order_rows:
        base_orders_by_pair[(o.facility_id, o.medicine_id)].append(
            _SimOrder(
                id=o.id,
                facility_id=o.facility_id,
                medicine_id=o.medicine_id,
                quantity=o.quantity,
                order_date=o.order_date,
                expected_arrival_date=o.expected_arrival_date,
                status=o.status,
            )
        )
    base_open_props = [
        {
            "from_facility_id": p.from_facility_id,
            "to_facility_id": p.to_facility_id,
            "medicine_id": p.medicine_id,
            "quantity": p.quantity,
            "hop_group_id": p.hop_group_id,
            "hop_sequence": p.hop_sequence,
        }
        for p in base_plan.proposals
        if p.status in ("Pending", "Modified")
    ]
    base_proc_count, base_proc_units, base_proc_cost = _compute_in_memory_procurement(
        base_risks, base_meds_map, base_forecasts, base_orders_by_pair, base_open_props
    )

    expiring_classes = {"At-Risk", "Will-Expire"}
    baseline_summary = {
        "critical_stockouts": sum(1 for r in base_risks if r.risk_level == "Critical"),
        "high_risk_stockouts": sum(1 for r in base_risks if r.risk_level == "High"),
        "total_units_short_30d": round(sum(r.units_short_30d for r in base_risks), 2),
        "units_at_risk": round(
            sum(e.projected_wastage_units for e in base_expiries if e.classification in expiring_classes),
            2,
        ),
        "value_of_expiring_stock": round(
            sum(e.value_at_risk for e in base_expiries if e.classification in expiring_classes),
            2,
        ),
        "proposals_count": base_plan.summary.total_proposals,
        "total_transfer_units": base_plan.summary.total_units_proposed,
        "transfer_cost": base_plan.summary.total_transport_cost,
        "expiry_waste_avoided": base_plan.summary.total_expiry_waste_avoided,
        "infeasible_shortages_count": base_plan.summary.infeasible_shortages_count,
        "procurement_orders_count": base_proc_count,
        "procurement_units": base_proc_units,
        "procurement_cost": base_proc_cost,
    }

    # 2. Build detached in-memory clones of network data with overrides applied

    sim_facilities: dict[str, _SimFacility] = {
        f.id: _SimFacility(
            id=f.id,
            name=f.name,
            facility_type=f.facility_type,
            region=f.region,
            latitude=f.latitude,
            longitude=f.longitude,
            storage_capacity=0 if f.id in outage_set else f.storage_capacity,
            cold_chain_capable=False if f.id in outage_set else f.cold_chain_capable,
        )
        for f in fac_rows
    }

    sim_medicines: dict[str, _SimMedicine] = {
        m.id: _SimMedicine(
            id=m.id,
            name=m.name,
            category=m.category,
            criticality_tier=m.criticality_tier,
            criticality_weight=m.criticality_weight,
            unit_cost=m.unit_cost,
            unit_volume=m.unit_volume,
            cold_chain_required=m.cold_chain_required,
            shelf_life_days=m.shelf_life_days,
            supplier_lead_time_days=m.supplier_lead_time_days + supplier_delay_days,
        )
        for m in med_rows
    }

    sim_batches_by_pair: dict[tuple[str, str], list[_SimBatch]] = defaultdict(list)
    sim_batches_by_med_fac: dict[str, dict[str, list[_SimBatch]]] = defaultdict(lambda: defaultdict(list))
    stock_by_fac: dict[str, int] = defaultdict(int)

    for b in batch_rows:
        shifted_exp = b.expiry_date + timedelta(days=expiry_shift_days)
        sb = _SimBatch(
            batch_id=b.batch_id,
            facility_id=b.facility_id,
            medicine_id=b.medicine_id,
            quantity=b.quantity,
            expiry_date=shifted_exp,
            received_date=b.received_date,
        )
        sim_batches_by_pair[(b.facility_id, b.medicine_id)].append(sb)
        if shifted_exp > ref_date and b.quantity > 0:
            sim_batches_by_med_fac[b.medicine_id][b.facility_id].append(sb)
            stock_by_fac[b.facility_id] += b.quantity

    sim_orders_by_pair: dict[tuple[str, str], list[_SimOrder]] = defaultdict(list)
    sim_orders_by_med_fac: dict[str, dict[str, list[_SimOrder]]] = defaultdict(lambda: defaultdict(list))
    for o in order_rows:
        so = _SimOrder(
            id=o.id,
            facility_id=o.facility_id,
            medicine_id=o.medicine_id,
            quantity=o.quantity,
            order_date=o.order_date,
            expected_arrival_date=o.expected_arrival_date + timedelta(days=supplier_delay_days),
            status=o.status,
        )
        sim_orders_by_pair[(o.facility_id, o.medicine_id)].append(so)
        sim_orders_by_med_fac[o.medicine_id][o.facility_id].append(so)

    sim_routes: dict[tuple[str, str], _SimRoute] = {
        (r.from_facility_id, r.to_facility_id): _SimRoute(
            id=r.id,
            from_facility_id=r.from_facility_id,
            to_facility_id=r.to_facility_id,
            distance_km=r.distance_km,
            transit_time_hours=r.transit_time_hours,
            vehicle_capacity_units=r.vehicle_capacity_units,
            cold_chain_vehicle=r.cold_chain_vehicle,
            transport_cost_per_unit=r.transport_cost_per_unit,
        )
        for r in route_rows
        if r.from_facility_id not in outage_set and r.to_facility_id not in outage_set
    }

    # 3. Scale forecasts for affected pairs (additive Holt-Winters is linear in scale;
    # fall back to direct fit if no baseline forecast exists).
    sim_forecasts: dict[tuple[str, str], DemandForecast] = {}
    sim_risks: list[StockoutAssessment] = []
    sim_expiries: list[BatchExpiryAssessment] = []
    risks_by_med_fac: dict[str, dict[str, StockoutAssessment]] = defaultdict(dict)
    residual_by_med_fac: dict[str, dict[str, float]] = defaultdict(dict)
    expiry_by_batch: dict[str, BatchExpiryAssessment] = {}
    hist_by_pair: dict[tuple[str, str], list[float]] | None = None

    for fid, sfac in sim_facilities.items():
        f_mult = fac_mults.get(fid, 1.0)
        for mid, smed in sim_medicines.items():
            # Match category multiplier by exact or substring lowercase
            c_mult = 1.0
            cat_l = smed.category.lower()
            for ck, cv in cat_mults.items():
                if ck == cat_l or ck in cat_l:
                    c_mult *= cv

            pair_mult = demand_multiplier * f_mult * c_mult
            base_fc = base_forecasts.get((fid, mid))

            if base_fc is not None:
                fc = _scale_forecast(base_fc, pair_mult)
            else:
                if hist_by_pair is None:
                    hist_by_pair = defaultdict(list)
                    cons_rows = db.execute(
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
                    for cfid, cmid, qty in cons_rows:
                        hist_by_pair[(cfid, cmid)].append(float(qty))
                scaled_hist = [round(q * pair_mult, 4) for q in hist_by_pair.get((fid, mid), [])]
                fc = forecast_demand_series(
                    facility_id=fid,
                    medicine_id=mid,
                    historical_quantities=scaled_hist,
                    reference_date=ref_date,
                    horizon_days=DEFAULT_HORIZON_DAYS,
                )

            sim_forecasts[(fid, mid)] = fc
            residual_by_med_fac[mid][fid] = fc.residual_std

            p_batches = sim_batches_by_pair.get((fid, mid), [])
            p_orders = sim_orders_by_pair.get((fid, mid), [])
            if not p_batches and not p_orders and fc.forecast_30d_total <= 0.01:
                continue

            intel = _evaluate_pair(
                facility=sfac,  # type: ignore[arg-type]
                medicine=smed,  # type: ignore[arg-type]
                batches=p_batches,  # type: ignore[arg-type]
                incoming_orders=p_orders,  # type: ignore[arg-type]
                forecast=fc,
                reference_date=ref_date,
            )
            sim_risks.append(intel.assessment)
            risks_by_med_fac[mid][fid] = intel.assessment
            for be in intel.batch_expiries:
                sim_expiries.append(be)
                expiry_by_batch[be.batch_id] = be

    # 4. Re-run OR-Tools optimizer across medicines on modified clones
    vehicle_headroom: dict[tuple[str, str], int] = {
        key: r.vehicle_capacity_units for key, r in sim_routes.items()
    }
    storage_headroom: dict[str, int] = {
        fid: 0 if fid in outage_set else max(0, fac.storage_capacity - stock_by_fac.get(fid, 0))
        for fid, fac in sim_facilities.items()
    }

    sim_proposals_raw: list[dict[str, Any]] = []
    sim_infeasible_raw: list[dict[str, Any]] = []

    for smed in sim_medicines.values():
        # Remove batches at outage facilities from donor eligibility
        med_batches = {
            fid: blist
            for fid, blist in sim_batches_by_med_fac[smed.id].items()
            if fid not in outage_set
        }
        res = solve_medicine_redistribution(
            medicine=smed,  # type: ignore[arg-type]
            facilities=sim_facilities,  # type: ignore[arg-type]
            routes=sim_routes,  # type: ignore[arg-type]
            batches_by_facility=med_batches,  # type: ignore[arg-type]
            orders_by_facility=sim_orders_by_med_fac[smed.id],  # type: ignore[arg-type]
            risks_by_facility=risks_by_med_fac[smed.id],
            expiry_by_batch=expiry_by_batch,
            residual_std_by_facility=residual_by_med_fac[smed.id],
            vehicle_headroom=vehicle_headroom,
            storage_headroom=storage_headroom,
            reference_date=ref_date,
        )
        sim_proposals_raw.extend(res.proposals)
        sim_infeasible_raw.extend(res.infeasible_cases)

    # 5. Re-run procurement summary on modified copy
    proc_count, proc_units, proc_cost = _compute_in_memory_procurement(
        sim_risks, sim_medicines, sim_forecasts, sim_orders_by_pair, sim_proposals_raw
    )

    simulated_summary = {
        "critical_stockouts": sum(1 for r in sim_risks if r.risk_level == "Critical"),
        "high_risk_stockouts": sum(1 for r in sim_risks if r.risk_level == "High"),
        "total_units_short_30d": round(sum(r.units_short_30d for r in sim_risks), 2),
        "units_at_risk": round(
            sum(e.projected_wastage_units for e in sim_expiries if e.classification in expiring_classes),
            2,
        ),
        "value_of_expiring_stock": round(
            sum(e.value_at_risk for e in sim_expiries if e.classification in expiring_classes),
            2,
        ),
        "proposals_count": len(sim_proposals_raw),
        "total_transfer_units": sum(p["quantity"] for p in sim_proposals_raw),
        "transfer_cost": round(sum(p["cost"] for p in sim_proposals_raw), 2),
        "expiry_waste_avoided": round(sum(p["expiry_waste_avoided"] for p in sim_proposals_raw), 2),
        "infeasible_shortages_count": len(sim_infeasible_raw),
        "procurement_orders_count": proc_count,
        "procurement_units": proc_units,
        "procurement_cost": proc_cost,
    }

    deltas = {
        key: round(float(simulated_summary[key]) - float(baseline_summary[key]), 2)
        for key in baseline_summary
    }

    # Build top before/after risk diffs sorted by absolute score/cover impact
    base_risk_map = {(r.facility_id, r.medicine_id): r for r in base_risks}
    risk_changes: list[dict[str, Any]] = []
    for sr in sim_risks:
        br = base_risk_map.get((sr.facility_id, sr.medicine_id))
        if br is None:
            continue
        score_delta = round(sr.risk_score - br.risk_score, 1)
        doc_delta = round(sr.days_of_cover_expected - br.days_of_cover_expected, 1)
        if abs(score_delta) >= 0.5 or abs(doc_delta) >= 0.2 or br.risk_level != sr.risk_level:
            risk_changes.append(
                {
                    "facility_id": sr.facility_id,
                    "facility_name": sr.facility_name,
                    "medicine_id": sr.medicine_id,
                    "medicine_name": sr.medicine_name,
                    "before_days_of_cover": br.days_of_cover_expected,
                    "after_days_of_cover": sr.days_of_cover_expected,
                    "before_risk_level": br.risk_level,
                    "after_risk_level": sr.risk_level,
                    "before_score": br.risk_score,
                    "after_score": sr.risk_score,
                    "score_delta": score_delta,
                }
            )
    risk_changes.sort(key=lambda x: (-abs(x["score_delta"]), -x["after_score"]))

    formatted_proposals = [
        {
            "from_facility_id": p["from_facility_id"],
            "from_facility_name": sim_facilities[p["from_facility_id"]].name,
            "to_facility_id": p["to_facility_id"],
            "to_facility_name": sim_facilities[p["to_facility_id"]].name,
            "medicine_id": p["medicine_id"],
            "medicine_name": sim_medicines[p["medicine_id"]].name,
            "quantity": p["quantity"],
            "transit_time_hours": p["transit_time_hours"],
            "cost": p["cost"],
            "expiry_waste_avoided": p["expiry_waste_avoided"],
            "expected_stockout_avoided_days": p["expected_stockout_avoided_days"],
        }
        for p in sim_proposals_raw[:25]
    ]

    return {
        "scenario_name": active.name if active else "unknown",
        "overrides_applied": {
            "demand_multiplier": demand_multiplier,
            "category_multipliers": category_multipliers or {},
            "facility_multipliers": facility_multipliers or {},
            "supplier_delay_days": supplier_delay_days,
            "outage_facility_ids": sorted(outage_set),
            "expiry_shift_days": expiry_shift_days,
        },
        "baseline_summary": baseline_summary,
        "simulated_summary": simulated_summary,
        "deltas": deltas,
        "risk_changes": risk_changes[:20],
        "simulated_proposals": formatted_proposals,
        "simulated_infeasible_cases": sim_infeasible_raw[:15],
    }
