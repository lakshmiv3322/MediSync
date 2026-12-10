"""Constrained inter-facility stock redistribution optimizer powered by OR-Tools."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
import json
import math
from typing import Any

from ortools.linear_solver import pywraplp
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.db_models import (
    AuditLog,
    Facility,
    IncomingOrder,
    InventoryBatch,
    Medicine,
    OptimizationRun,
    TransferProposal,
    TransportRoute,
)
from app.services.policy import (
    REDISTRIBUTION_HORIZON_DAYS,
    compute_donor_safety_stock,
)
from app.services.risk_engine import (
    BatchExpiryAssessment,
    StockoutAssessment,
    compute_network_intelligence,
)
from app.services.scenario_service import get_active_scenario_state


@dataclass(frozen=True)
class CandidatePath:
    """Feasible 1-hop or 2-hop transfer route from donor to destination."""

    path_id: str
    donor_id: str
    dest_id: str
    legs: tuple[tuple[str, str], ...]
    transit_hours: float
    transit_days: float
    cost_per_unit: float
    route_type: str  # "direct" | "multi_hop"


@dataclass(frozen=True)
class MedicineOptimizationResult:
    """In-memory optimization output for one medicine before persistence."""

    proposals: list[dict[str, Any]]
    infeasible_cases: list[dict[str, Any]]


def _evaluate_decision_alternatives(
    shortage_units: float,
    days_of_cover: float,
    medicine: Medicine,
    transfer_qty: int,
    transfer_cost: float,
    max_transfer_transit_hours: float,
    expiry_value_saved: float,
    blocking_reasons: list[str],
) -> tuple[str, list[dict[str, Any]]]:
    """Compare Option 1 (Transfer), Option 2 (Emergency Procurement), Option 3 (Combination)."""
    lead_days = float(medicine.supplier_lead_time_days)
    emergency_proc_cost = round(shortage_units * medicine.unit_cost * 1.15, 2)
    proc_can_beat_stockout = lead_days < days_of_cover

    transfer_feasible = transfer_qty > 0
    full_transfer_covers = transfer_qty >= max(1, int(math.floor(0.95 * shortage_units)))
    transfer_transit_days = round(max_transfer_transit_hours / 24.0, 2)

    if transfer_feasible and full_transfer_covers:
        selected = "Option 1: Inter-Facility Transfer"
        opt1_selected, opt2_selected, opt3_selected = True, False, False
        opt1_reason = (
            f"Selected: delivers {transfer_qty} units in {max_transfer_transit_hours:.1f}h "
            f"(< {days_of_cover:.1f}d time-to-stockout), avoiding "
            f"INR {expiry_value_saved:.2f} in expiry waste."
        )
        opt2_reason = (
            f"Rejected: supplier lead time ({lead_days:.0f}d) exceeds time-to-stockout ({days_of_cover:.1f}d) "
            f"and costs INR {emergency_proc_cost:.2f} without rescuing expiring stock."
            if not proc_can_beat_stockout
            else f"Rejected: emergency procurement (INR {emergency_proc_cost:.2f}, {lead_days:.0f}d) is slower and costlier than transfer (INR {transfer_cost:.2f})."
        )
        opt3_reason = (
            "Rejected: inter-facility surplus already satisfies horizon demand without extra supplier order."
        )
    elif transfer_feasible and not full_transfer_covers:
        selected = "Option 3: Combination (Transfer + Emergency Procurement)"
        opt1_selected, opt2_selected, opt3_selected = False, False, True
        remaining = max(0, int(math.ceil(shortage_units - transfer_qty)))
        opt1_reason = (
            f"Rejected alone: network surplus/capacity covers {transfer_qty} of {shortage_units:.0f} needed units "
            f"({'; '.join(blocking_reasons) if blocking_reasons else 'partial network surplus'})."
        )
        opt2_reason = (
            f"Rejected alone: supplier lead time ({lead_days:.0f}d) cannot prevent immediate stockout without bridge transfer."
        )
        opt3_reason = (
            f"Selected: transfer {transfer_qty} bridge units immediately ({max_transfer_transit_hours:.1f}h) "
            f"and procure remaining {remaining} units from supplier ({lead_days:.0f}d lead time)."
        )
    else:
        selected = "Option 2: Emergency Procurement"
        opt1_selected, opt2_selected, opt3_selected = False, True, False
        block_summary = "; ".join(blocking_reasons) if blocking_reasons else "No feasible donor lane"
        opt1_reason = f"Rejected (infeasible): {block_summary}."
        opt2_reason = (
            f"Selected as fallback: no feasible transfer route exists ({block_summary}); "
            f"expedite {shortage_units:.0f} units (est. INR {emergency_proc_cost:.2f}, lead time {lead_days:.0f}d)."
        )
        opt3_reason = f"Rejected: zero feasible transfer capacity ({block_summary})."

    combo_cost = round(
        transfer_cost + max(0.0, shortage_units - transfer_qty) * medicine.unit_cost * 1.10,
        2,
    )
    alternatives = [
        {
            "option": "Option 1: Inter-Facility Transfer",
            "feasible": transfer_feasible,
            "estimated_cost": round(transfer_cost, 2),
            "lead_time_days": transfer_transit_days if transfer_feasible else 0.0,
            "selected": opt1_selected,
            "reason": opt1_reason,
        },
        {
            "option": "Option 2: Emergency Procurement",
            "feasible": True,
            "estimated_cost": emergency_proc_cost,
            "lead_time_days": lead_days,
            "selected": opt2_selected,
            "reason": opt2_reason,
        },
        {
            "option": "Option 3: Combination (Transfer + Procurement)",
            "feasible": transfer_feasible,
            "estimated_cost": combo_cost,
            "lead_time_days": lead_days,
            "selected": opt3_selected,
            "reason": opt3_reason,
        },
    ]
    return selected, alternatives


def solve_medicine_redistribution(
    medicine: Medicine,
    facilities: dict[str, Facility],
    routes: dict[tuple[str, str], TransportRoute],
    batches_by_facility: dict[str, list[InventoryBatch]],
    orders_by_facility: dict[str, list[IncomingOrder]],
    risks_by_facility: dict[str, StockoutAssessment],
    expiry_by_batch: dict[str, BatchExpiryAssessment],
    residual_std_by_facility: dict[str, float],
    vehicle_headroom: dict[tuple[str, str], int],
    storage_headroom: dict[str, int],
    reference_date: date,
    horizon_days: int = REDISTRIBUTION_HORIZON_DAYS,
    allow_multi_hop: bool = True,
) -> MedicineOptimizationResult:
    """Solve constrained FEFO redistribution for a single medicine using OR-Tools MILP.

    Enforces:
    - Donor safety stock (a donor is never pushed below horizon demand + safety stock)
    - FEFO batch expiry (only ship batches consumable before expiry at destination)
    - Transit time < destination time-to-stockout
    - Cold-chain compatibility across facilities and transport vehicles
    - Route vehicle capacity and destination storage capacity
    - Multi-donor and 2-hop relay splits when direct capacity/connectivity is limited
    """
    demand_needs: dict[str, int] = {}
    donor_surplus: dict[str, int] = {}
    donor_safety_map: dict[str, float] = {}
    infeasible_cases: list[dict[str, Any]] = []

    horizon_end = reference_date + timedelta(days=horizon_days)

    for fid, fac in facilities.items():
        risk = risks_by_facility.get(fid)
        if risk is None:
            continue
        avg_daily = risk.avg_daily_forecast
        if avg_daily <= 0.0 and risk.current_stock <= 0:
            continue

        safety_stock = compute_donor_safety_stock(
            avg_daily_demand=avg_daily,
            residual_std=residual_std_by_facility.get(fid, 0.0),
            lead_time_days=medicine.supplier_lead_time_days,
            criticality_tier=medicine.criticality_tier,
        )
        donor_safety_map[fid] = safety_stock

        horizon_demand = avg_daily * horizon_days
        target_cover_units = horizon_demand + safety_stock

        # Incoming orders arriving before stockout (or within planning horizon) reduce net shortage
        incoming_helpful = sum(
            o.quantity
            for o in orders_by_facility.get(fid, [])
            if o.status in ("in_transit", "ordered")
            and reference_date < o.expected_arrival_date <= horizon_end
            and (o.expected_arrival_date - reference_date).days <= max(1.0, risk.days_of_cover_expected + 1.0)
        )

        # Donor surplus MUST only use physically on-hand usable stock (never unarrived orders)
        surplus_raw = risk.current_stock - target_cover_units
        if surplus_raw >= 1.0:
            donor_surplus[fid] = int(math.floor(surplus_raw))

        # Demand node if facility cannot cover horizon + safety with current + timely incoming orders
        net_position = risk.current_stock + incoming_helpful
        shortage_raw = target_cover_units - net_position
        if shortage_raw >= 1.0 and (risk.days_of_cover_expected <= horizon_days + 4.0 or risk.units_short_30d > 0.0):
            need = int(math.ceil(shortage_raw))
            if medicine.cold_chain_required and not fac.cold_chain_capable:
                _, alts = _evaluate_decision_alternatives(
                    shortage_units=float(need),
                    days_of_cover=risk.days_of_cover_expected,
                    medicine=medicine,
                    transfer_qty=0,
                    transfer_cost=0.0,
                    max_transfer_transit_hours=0.0,
                    expiry_value_saved=0.0,
                    blocking_reasons=["Destination facility lacks cold-chain storage capability"],
                )
                infeasible_cases.append(
                    {
                        "facility_id": fid,
                        "facility_name": fac.name,
                        "medicine_id": medicine.id,
                        "medicine_name": medicine.name,
                        "criticality_tier": medicine.criticality_tier,
                        "shortage_units_needed": float(need),
                        "units_covered_by_transfer": 0,
                        "unmet_units": float(need),
                        "days_of_cover": risk.days_of_cover_expected,
                        "blocking_reasons": ["Destination facility lacks cold-chain storage capability"],
                        "fallback_decision": "Option 2: Emergency Procurement",
                        "alternatives_considered": alts,
                    }
                )
            else:
                demand_needs[fid] = need

    if not demand_needs:
        return MedicineOptimizationResult(proposals=[], infeasible_cases=infeasible_cases)

    # Enumerate candidate 1-hop and 2-hop paths and collect exact infeasibility reasons
    candidate_paths_by_pair: dict[tuple[str, str], list[CandidatePath]] = defaultdict(list)
    rejection_reasons_by_dest: dict[str, set[str]] = defaultdict(set)

    for dest_id in sorted(demand_needs):
        dest_risk = risks_by_facility[dest_id]
        dest_fac = facilities[dest_id]

        if storage_headroom.get(dest_id, 0) <= 0:
            rejection_reasons_by_dest[dest_id].add("Destination storage capacity is full")
            continue

        if not donor_surplus:
            rejection_reasons_by_dest[dest_id].add(
                "No network donor holds surplus above safety stock"
            )
            continue

        for donor_id in sorted(donor_surplus):
            if donor_id == dest_id:
                continue
            donor_fac = facilities[donor_id]

            # 1-hop path
            direct_route = routes.get((donor_id, dest_id))
            if direct_route is not None:
                direct_transit_days = direct_route.transit_time_hours / 24.0
                if medicine.cold_chain_required and (
                    not donor_fac.cold_chain_capable
                    or not dest_fac.cold_chain_capable
                    or not direct_route.cold_chain_vehicle
                ):
                    rejection_reasons_by_dest[dest_id].add(
                        "Cold-chain compatibility failed on direct transport lane"
                    )
                elif direct_transit_days >= dest_risk.days_of_cover_expected:
                    rejection_reasons_by_dest[dest_id].add(
                        "Transit time exceeds destination time-to-stockout"
                    )
                elif vehicle_headroom.get((donor_id, dest_id), 0) <= 0:
                    rejection_reasons_by_dest[dest_id].add(
                        "Vehicle capacity exhausted on direct route"
                    )
                else:
                    candidate_paths_by_pair[(donor_id, dest_id)].append(
                        CandidatePath(
                            path_id=f"{donor_id}->{dest_id}",
                            donor_id=donor_id,
                            dest_id=dest_id,
                            legs=((donor_id, dest_id),),
                            transit_hours=direct_route.transit_time_hours,
                            transit_days=direct_transit_days,
                            cost_per_unit=direct_route.transport_cost_per_unit,
                            route_type="direct",
                        )
                    )

            # 2-hop relay paths (useful when direct lane is capacity-limited or cold-chain blocked)
            if allow_multi_hop:
                for hub_id, hub_fac in facilities.items():
                    if hub_id in (donor_id, dest_id):
                        continue
                    r1 = routes.get((donor_id, hub_id))
                    r2 = routes.get((hub_id, dest_id))
                    if r1 is None or r2 is None:
                        continue
                    if medicine.cold_chain_required and (
                        not donor_fac.cold_chain_capable
                        or not hub_fac.cold_chain_capable
                        or not dest_fac.cold_chain_capable
                        or not r1.cold_chain_vehicle
                        or not r2.cold_chain_vehicle
                    ):
                        continue
                    if vehicle_headroom.get((donor_id, hub_id), 0) <= 0:
                        continue
                    if vehicle_headroom.get((hub_id, dest_id), 0) <= 0:
                        continue
                    # 1.0 hour cross-docking overhead at intermediate hub
                    total_hours = round(r1.transit_time_hours + r2.transit_time_hours + 1.0, 2)
                    total_days = total_hours / 24.0
                    if total_days >= dest_risk.days_of_cover_expected:
                        continue
                    candidate_paths_by_pair[(donor_id, dest_id)].append(
                        CandidatePath(
                            path_id=f"{donor_id}->{hub_id}->{dest_id}",
                            donor_id=donor_id,
                            dest_id=dest_id,
                            legs=((donor_id, hub_id), (hub_id, dest_id)),
                            transit_hours=total_hours,
                            transit_days=total_days,
                            cost_per_unit=round(
                                r1.transport_cost_per_unit + r2.transport_cost_per_unit, 2
                            ),
                            route_type="multi_hop",
                        )
                    )

    # Filter donor batches that are usable & consumable at destinations
    solver = pywraplp.Solver.CreateSolver("SCIP")
    if solver is None:
        solver = pywraplp.Solver.CreateSolver("CBC")

    x_vars: dict[tuple[str, str], Any] = {}  # (path_id, batch_id) -> IntVar
    u_vars: dict[str, Any] = {}             # dest_id -> NumVar (unmet demand)
    w_vars: dict[str, Any] = {}             # batch_id -> NumVar (unrescued expiry wastage)

    batch_lookup: dict[str, InventoryBatch] = {}
    donor_batches_usable: dict[str, list[InventoryBatch]] = {}

    for donor_id in sorted(donor_surplus):
        valid_batches = sorted(
            [
                b for b in batches_by_facility.get(donor_id, [])
                if b.quantity > 0 and (b.expiry_date - reference_date).days > 1
            ],
            key=lambda b: (b.expiry_date, b.batch_id),
        )
        donor_batches_usable[donor_id] = valid_batches
        for b in valid_batches:
            batch_lookup[b.batch_id] = b

    # Earlier-expiring stock already at destination delays consumption of newly arrived batches
    dest_batches_sorted: dict[str, list[InventoryBatch]] = {
        dest_id: sorted(
            [b for b in batches_by_facility.get(dest_id, []) if b.quantity > 0],
            key=lambda b: b.expiry_date,
        )
        for dest_id in demand_needs
    }

    vars_to_dest: dict[str, list[Any]] = defaultdict(list)
    vars_from_donor: dict[str, list[Any]] = defaultdict(list)
    vars_from_batch: dict[str, list[Any]] = defaultdict(list)
    vars_on_edge: dict[tuple[str, str], list[Any]] = defaultdict(list)
    vars_by_dest_expiry_bucket: dict[tuple[str, int], list[Any]] = defaultdict(list)
    min_transit_by_dest: dict[str, float] = {}

    for dest_id, need in demand_needs.items():
        u_vars[dest_id] = solver.NumVar(0.0, float(need), f"unmet_{dest_id}")
        dest_risk = risks_by_facility[dest_id]
        dest_rate = max(0.05, dest_risk.avg_daily_forecast)

        for donor_id in sorted(donor_surplus):
            paths = candidate_paths_by_pair.get((donor_id, dest_id), [])
            if not paths:
                continue

            for batch in donor_batches_usable.get(donor_id, []):
                dte = (batch.expiry_date - reference_date).days
                # Existing batches at destination expiring BEFORE this donor batch consume first under FEFO
                earlier_qty = sum(
                    db_item.quantity
                    for db_item in dest_batches_sorted[dest_id]
                    if db_item.expiry_date <= batch.expiry_date
                )
                earlier_days = earlier_qty / dest_rate

                for path in paths:
                    usable_days_at_dest = dte - max(path.transit_days, earlier_days)
                    if (dte - path.transit_days) <= 1.0 or usable_days_at_dest <= 0.5:
                        rejection_reasons_by_dest[dest_id].add(
                            "Donor batch would expire before destination can consume it"
                        )
                        continue

                    consumable_cap = int(math.floor(usable_days_at_dest * dest_rate))
                    leg_cap = min(vehicle_headroom[leg] for leg in path.legs)
                    ub = min(
                        batch.quantity,
                        donor_surplus[donor_id],
                        need,
                        storage_headroom.get(dest_id, 0),
                        leg_cap,
                        consumable_cap,
                    )
                    if ub <= 0:
                        continue

                    var = solver.IntVar(0, ub, f"x_{path.path_id}_{batch.batch_id}")
                    x_vars[(path.path_id, batch.batch_id)] = var
                    vars_to_dest[dest_id].append((path, batch, var))
                    vars_from_donor[donor_id].append(var)
                    vars_from_batch[batch.batch_id].append(var)
                    for leg in path.legs:
                        vars_on_edge[leg].append(var)
                    if dte <= 90:
                        vars_by_dest_expiry_bucket[(dest_id, dte)].append((dte, var))
                        prev_t = min_transit_by_dest.get(dest_id, 999.0)
                        min_transit_by_dest[dest_id] = min(prev_t, path.transit_days)

    # Constraints:
    # 1) Demand balance at destination
    for dest_id, need in demand_needs.items():
        expr = u_vars[dest_id]
        for _, _, var in vars_to_dest[dest_id]:
            expr = expr + var
        solver.Add(expr == float(need))

        # 2) Destination storage capacity
        if vars_to_dest[dest_id]:
            solver.Add(
                sum(var for _, _, var in vars_to_dest[dest_id])
                <= float(storage_headroom.get(dest_id, 0))
            )

        # 3) Cumulative FEFO expiry cap for near-expiry batches sent to dest_id
        dest_rate = max(0.05, risks_by_facility[dest_id].avg_daily_forecast)
        bucket_dtes = sorted({dte for (d_id, dte) in vars_by_dest_expiry_bucket if d_id == dest_id})
        for cutoff_dte in bucket_dtes:
            cum_vars = [
                var
                for (d_id, dte), items in vars_by_dest_expiry_bucket.items()
                if d_id == dest_id and dte <= cutoff_dte
                for _, var in items
            ]
            if cum_vars:
                t_min = min_transit_by_dest.get(dest_id, 0.0)
                cap = max(0, int(math.floor(max(0.0, cutoff_dte - t_min) * dest_rate)))
                solver.Add(sum(cum_vars) <= float(cap))

    # 4) Donor batch & donor safety stock constraints
    for donor_id, surplus_limit in donor_surplus.items():
        if vars_from_donor[donor_id]:
            solver.Add(sum(vars_from_donor[donor_id]) <= float(surplus_limit))
        for b in donor_batches_usable.get(donor_id, []):
            b_vars = vars_from_batch.get(b.batch_id, [])
            if b_vars:
                solver.Add(sum(b_vars) <= float(b.quantity))

    # 5) Directed route vehicle capacity
    for leg, leg_vars in vars_on_edge.items():
        solver.Add(sum(leg_vars) <= float(vehicle_headroom[leg]))

    # 6) Unrescued wastage variables on at-risk donor batches
    for b_id, b_vars in vars_from_batch.items():
        exp_assess = expiry_by_batch.get(b_id)
        if exp_assess and exp_assess.projected_wastage_units > 0:
            w_var = solver.NumVar(0.0, exp_assess.projected_wastage_units, f"waste_{b_id}")
            w_vars[b_id] = w_var
            solver.Add(w_var >= exp_assess.projected_wastage_units - sum(b_vars))

    # Objective: minimize weighted unmet critical demand + expiry wastage + transport & FEFO age cost
    objective = solver.Objective()
    for dest_id, u_var in u_vars.items():
        objective.SetCoefficient(u_var, 1000.0 * medicine.criticality_weight)

    for b_id, w_var in w_vars.items():
        objective.SetCoefficient(w_var, max(1.0, medicine.unit_cost))

    path_by_id: dict[str, CandidatePath] = {}
    for p_list in candidate_paths_by_pair.values():
        for p in p_list:
            path_by_id[p.path_id] = p

    for (path_id, batch_id), var in x_vars.items():
        path = path_by_id[path_id]
        b = batch_lookup[batch_id]
        dte = max(1, (b.expiry_date - reference_date).days)
        hop_surcharge = 0.50 if path.route_type == "multi_hop" else 0.0
        fefo_age_penalty = 0.05 * (min(dte, 365) / 365.0)
        objective.SetCoefficient(var, path.cost_per_unit + hop_surcharge + fefo_age_penalty)

    objective.SetMinimization()
    status = solver.Solve()

    # Extract feasible transfers (or empty if solver couldn't improve)
    solved_ok = status in (pywraplp.Solver.OPTIMAL, pywraplp.Solver.FEASIBLE)

    # Group allocations by (path_id) -> list of batch slices
    allocations_by_path: dict[str, list[tuple[InventoryBatch, int]]] = defaultdict(list)
    batch_wastage_remaining: dict[str, float] = {
        b_id: expiry_by_batch[b_id].projected_wastage_units
        for b_id in batch_lookup
        if b_id in expiry_by_batch
    }

    if solved_ok:
        # Process earliest-expiring batches first when computing waste avoided attribution
        sorted_items = sorted(
            x_vars.items(),
            key=lambda kv: (batch_lookup[kv[0][1]].expiry_date, kv[0][1], kv[0][0]),
        )
        for (path_id, batch_id), var in sorted_items:
            qty = int(round(var.solution_value()))
            if qty > 0:
                allocations_by_path[path_id].append((batch_lookup[batch_id], qty))

    # Build proposal payloads and track per-destination coverage
    dest_transfer_qty: dict[str, int] = defaultdict(int)
    dest_transfer_cost: dict[str, float] = defaultdict(float)
    dest_max_transit: dict[str, float] = defaultdict(float)
    dest_waste_value_saved: dict[str, float] = defaultdict(float)
    raw_proposals_for_dest: dict[str, list[dict[str, Any]]] = defaultdict(list)

    donor_remaining_stock: dict[str, int] = {
        fid: risks_by_facility[fid].current_stock for fid in donor_surplus
    }

    # First compute per-path waste avoided & deduct vehicle/storage headroom
    for path_id, batch_slices in sorted(allocations_by_path.items()):
        path = path_by_id[path_id]
        total_path_qty = sum(q for _, q in batch_slices)
        if total_path_qty <= 0:
            continue

        # Deduct shared vehicle and storage capacity for downstream medicines
        for leg in path.legs:
            vehicle_headroom[leg] = max(0, vehicle_headroom[leg] - total_path_qty)
        storage_headroom[path.dest_id] = max(0, storage_headroom[path.dest_id] - total_path_qty)
        donor_remaining_stock[path.donor_id] = max(
            0, donor_remaining_stock[path.donor_id] - total_path_qty
        )

        waste_avoided_units = 0.0
        formatted_batches: list[dict[str, Any]] = []
        for b, qty in batch_slices:
            rem_waste = batch_wastage_remaining.get(b.batch_id, 0.0)
            saved = min(float(qty), rem_waste)
            batch_wastage_remaining[b.batch_id] = max(0.0, rem_waste - saved)
            waste_avoided_units += saved
            formatted_batches.append(
                {
                    "batch_id": b.batch_id,
                    "quantity": qty,
                    "expiry_date": b.expiry_date.isoformat(),
                    "days_to_expiry": (b.expiry_date - reference_date).days,
                }
            )

        waste_avoided_units = round(waste_avoided_units, 2)
        waste_value_saved = round(waste_avoided_units * medicine.unit_cost, 2)
        path_cost = round(total_path_qty * path.cost_per_unit, 2)

        dest_transfer_qty[path.dest_id] += total_path_qty
        dest_transfer_cost[path.dest_id] += path_cost
        dest_max_transit[path.dest_id] = max(dest_max_transit[path.dest_id], path.transit_hours)
        dest_waste_value_saved[path.dest_id] += waste_value_saved

        dest_risk = risks_by_facility[path.dest_id]
        days_added = round(total_path_qty / max(0.1, dest_risk.avg_daily_forecast), 1)
        units_short_avoided = round(min(float(total_path_qty), dest_risk.units_short_30d), 2)

        raw_proposals_for_dest[path.dest_id].append(
            {
                "path": path,
                "batches": formatted_batches,
                "quantity": total_path_qty,
                "cost": path_cost,
                "waste_avoided_units": waste_avoided_units,
                "waste_value_saved": waste_value_saved,
                "days_added": days_added,
                "units_short_avoided": units_short_avoided,
            }
        )

    proposals_out: list[dict[str, Any]] = []

    for dest_id, need in sorted(demand_needs.items()):
        dest_risk = risks_by_facility[dest_id]
        dest_fac = facilities[dest_id]
        covered = dest_transfer_qty.get(dest_id, 0)
        unmet = max(0.0, float(need - covered))
        reasons = sorted(rejection_reasons_by_dest.get(dest_id, set()))

        selected_opt, alternatives = _evaluate_decision_alternatives(
            shortage_units=float(need),
            days_of_cover=dest_risk.days_of_cover_expected,
            medicine=medicine,
            transfer_qty=covered,
            transfer_cost=dest_transfer_cost.get(dest_id, 0.0),
            max_transfer_transit_hours=dest_max_transit.get(dest_id, 0.0),
            expiry_value_saved=dest_waste_value_saved.get(dest_id, 0.0),
            blocking_reasons=reasons,
        )

        if unmet >= 1.0:
            if not reasons:
                reasons = ["Insufficient donor surplus above safety stock across network"]
            infeasible_cases.append(
                {
                    "facility_id": dest_id,
                    "facility_name": dest_fac.name,
                    "medicine_id": medicine.id,
                    "medicine_name": medicine.name,
                    "criticality_tier": medicine.criticality_tier,
                    "shortage_units_needed": float(need),
                    "units_covered_by_transfer": covered,
                    "unmet_units": round(unmet, 2),
                    "days_of_cover": dest_risk.days_of_cover_expected,
                    "blocking_reasons": reasons,
                    "fallback_decision": selected_opt,
                    "alternatives_considered": alternatives,
                }
            )

        for item in raw_proposals_for_dest.get(dest_id, []):
            path: CandidatePath = item["path"]
            donor_id = path.donor_id
            donor_safety = donor_safety_map.get(donor_id, 0.0)
            donor_after = donor_remaining_stock.get(donor_id, 0)

            constraints_checked = [
                f"Donor safety stock preserved ({donor_after} >= {donor_safety:.1f} units)",
                "FEFO batch priority & destination pre-expiry consumability verified",
                f"Transit time ({path.transit_hours:.1f}h = {path.transit_days:.2f}d) < stockout horizon ({dest_risk.days_of_cover_expected:.1f}d)",
                "Vehicle capacity and destination storage headroom verified",
            ]
            if medicine.cold_chain_required:
                constraints_checked.append("Cold-chain facility & refrigerated vehicle compatibility verified")

            hop_group = f"HOP-{medicine.id}-{path.path_id}" if path.route_type == "multi_hop" else None

            for leg_idx, (leg_from, leg_to) in enumerate(path.legs, start=1):
                leg_route = routes[(leg_from, leg_to)]
                leg_cost = (
                    item["cost"]
                    if len(path.legs) == 1
                    else round(item["quantity"] * leg_route.transport_cost_per_unit, 2)
                )
                reasoning_payload = {
                    "selected_option": selected_opt,
                    "summary": (
                        f"Transfer {item['quantity']} units of {medicine.name} from "
                        f"{facilities[leg_from].name} to {facilities[leg_to].name} "
                        f"({path.route_type} path {path.path_id}) to cover {dest_fac.name} "
                        f"({dest_risk.days_of_cover_expected:.1f}d cover)."
                    ),
                    "alternatives_considered": alternatives,
                    "constraints_checked": constraints_checked,
                    "donor_safety_stock": donor_safety,
                    "donor_stock_after_transfer": donor_after,
                    "route_type": path.route_type,
                    "notes": None,
                }
                proposals_out.append(
                    {
                        "from_facility_id": leg_from,
                        "to_facility_id": leg_to,
                        "medicine_id": medicine.id,
                        "batches": item["batches"],
                        "quantity": item["quantity"],
                        "transit_time_hours": leg_route.transit_time_hours,
                        "cost": leg_cost,
                        "expected_stockout_avoided_days": item["days_added"] if leg_idx == len(path.legs) else 0.0,
                        "expected_stockout_avoided_units": item["units_short_avoided"] if leg_idx == len(path.legs) else 0.0,
                        "expiry_waste_avoided": item["waste_avoided_units"] if leg_idx == 1 else 0.0,
                        "expiry_value_avoided": item["waste_value_saved"] if leg_idx == 1 else 0.0,
                        "hop_group_id": hop_group,
                        "hop_sequence": leg_idx,
                        "reasoning": reasoning_payload,
                    }
                )

    return MedicineOptimizationResult(proposals=proposals_out, infeasible_cases=infeasible_cases)


def generate_and_persist_proposals(
    db: Session,
    reset_existing: bool = True,
    actor: str = "system_optimizer",
) -> tuple[list[TransferProposal], list[dict[str, Any]]]:
    """Run network-wide constrained redistribution across medicines ordered by criticality."""
    active = get_active_scenario_state(db)
    reference_date = active.reference_date if active else settings.reference_date
    scenario_name = active.name if active else "unknown"

    if reset_existing:
        db.execute(delete(TransferProposal))
        db.execute(delete(OptimizationRun))
        db.flush()

    facilities = {f.id: f for f in db.scalars(select(Facility).order_by(Facility.id)).all()}
    medicines = list(
        db.scalars(select(Medicine).order_by(Medicine.criticality_tier.asc(), Medicine.id.asc())).all()
    )
    routes = {
        (r.from_facility_id, r.to_facility_id): r
        for r in db.scalars(select(TransportRoute)).all()
    }

    all_batches = list(db.scalars(select(InventoryBatch)).all())
    all_orders = list(db.scalars(select(IncomingOrder)).all())

    _, risk_items, expiry_items = compute_network_intelligence(db)
    risks_by_med_fac: dict[str, dict[str, StockoutAssessment]] = defaultdict(dict)
    for r in risk_items:
        risks_by_med_fac[r.medicine_id][r.facility_id] = r

    expiry_by_batch: dict[str, BatchExpiryAssessment] = {
        e.batch_id: e for e in expiry_items
    }

    # Residual std approximation from forecast bounds: upper_80 - mean ≈ 1.2816 * sigma
    from app.services.risk_engine import _load_or_compute_all_forecasts

    forecasts = _load_or_compute_all_forecasts(db, reference_date)
    residual_by_med_fac: dict[str, dict[str, float]] = defaultdict(dict)
    for (fid, mid), fc in forecasts.items():
        residual_by_med_fac[mid][fid] = fc.residual_std

    batches_by_med_fac: dict[str, dict[str, list[InventoryBatch]]] = defaultdict(lambda: defaultdict(list))
    stock_by_facility: dict[str, int] = defaultdict(int)
    for b in all_batches:
        if b.expiry_date > reference_date and b.quantity > 0:
            batches_by_med_fac[b.medicine_id][b.facility_id].append(b)
            stock_by_facility[b.facility_id] += b.quantity

    orders_by_med_fac: dict[str, dict[str, list[IncomingOrder]]] = defaultdict(lambda: defaultdict(list))
    for o in all_orders:
        orders_by_med_fac[o.medicine_id][o.facility_id].append(o)

    vehicle_headroom: dict[tuple[str, str], int] = {
        key: r.vehicle_capacity_units for key, r in routes.items()
    }
    storage_headroom: dict[str, int] = {
        fid: max(0, fac.storage_capacity - stock_by_facility.get(fid, 0))
        for fid, fac in facilities.items()
    }

    all_proposal_dicts: list[dict[str, Any]] = []
    all_infeasible: list[dict[str, Any]] = []

    for med in medicines:
        res = solve_medicine_redistribution(
            medicine=med,
            facilities=facilities,
            routes=routes,
            batches_by_facility=batches_by_med_fac[med.id],
            orders_by_facility=orders_by_med_fac[med.id],
            risks_by_facility=risks_by_med_fac[med.id],
            expiry_by_batch=expiry_by_batch,
            residual_std_by_facility=residual_by_med_fac[med.id],
            vehicle_headroom=vehicle_headroom,
            storage_headroom=storage_headroom,
            reference_date=reference_date,
        )
        all_proposal_dicts.extend(res.proposals)
        all_infeasible.extend(res.infeasible_cases)

    now_utc = datetime.now(UTC).replace(tzinfo=None)
    created_rows: list[TransferProposal] = []
    for idx, p in enumerate(all_proposal_dicts, start=1):
        prop_id = f"PRP-{idx:04d}"
        row = TransferProposal(
            id=prop_id,
            from_facility_id=p["from_facility_id"],
            to_facility_id=p["to_facility_id"],
            medicine_id=p["medicine_id"],
            batches_json=json.dumps(p["batches"]),
            quantity=p["quantity"],
            transit_time_hours=p["transit_time_hours"],
            cost=p["cost"],
            expected_stockout_avoided_days=p["expected_stockout_avoided_days"],
            expected_stockout_avoided_units=p["expected_stockout_avoided_units"],
            expiry_waste_avoided=p["expiry_waste_avoided"],
            expiry_value_avoided=p["expiry_value_avoided"],
            hop_group_id=p["hop_group_id"],
            hop_sequence=p["hop_sequence"],
            status="Pending",
            created_at=now_utc,
            updated_at=now_utc,
            reasoning_json=json.dumps(p["reasoning"]),
        )
        db.add(row)
        created_rows.append(row)

    db.add(
        OptimizationRun(
            scenario_name=scenario_name,
            created_at=now_utc,
            infeasible_cases_json=json.dumps(all_infeasible),
        )
    )
    db.add(
        AuditLog(
            timestamp=now_utc,
            actor=actor,
            action="PROPOSALS_GENERATED",
            entity_type="System",
            entity_id=scenario_name,
            previous_status=None,
            new_status="generated",
            details_json=json.dumps(
                {
                    "proposals_created": len(created_rows),
                    "infeasible_shortages": len(all_infeasible),
                }
            ),
        )
    )
    db.commit()
    return created_rows, all_infeasible
