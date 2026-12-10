"""90-day simulated historical backtest comparing Reactive Baseline vs MediSync."""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
import math
import threading
from typing import Any

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.db_models import (
    DailyConsumption,
    Facility,
    Medicine,
    TransportRoute,
)
from app.services.policy import compute_statistical_safety_stock
from app.services.scenario_service import get_active_scenario_state

BACKTEST_DAYS = 90
_BACKTEST_CACHE: dict[tuple[str, str, str], dict[str, Any]] = {}
_BACKTEST_LOCK = threading.Lock()


def clear_backtest_cache() -> None:
    """Clear cached backtest evaluations (called on scenario reload or tests)."""
    _BACKTEST_CACHE.clear()


def _pct_improvement(baseline: float, medisync: float) -> float:
    if baseline <= 1e-6:
        return 0.0
    return round(((baseline - medisync) / baseline) * 100.0, 1)


def run_backtest_90d(db: Session) -> dict[str, Any]:
    """Replay the last 90 days of simulated daily demand under Mode A vs Mode B.

    Mode A (Reactive Baseline):
        - No inter-facility transfers.
        - Places a supplier order only when on-hand + in-transit drops to <= 3 days
          of historical baseline cover (reactive threshold), ordering 18 days of supply.

    Mode B (MediSync Predictive + Transfers):
        - Evaluates trailing 21-day demand trend and statistical reorder point (ROP)
          with tier-based safety stock.
        - Proactively transfers surplus (especially near-expiry batches) between
          cold-chain-compatible facilities when cover falls below lead time + 3 days.
    """
    active = get_active_scenario_state(db)
    ref_date = active.reference_date if active else settings.reference_date
    scen_name = active.name if active else "unknown"
    loaded_iso = active.loaded_at.isoformat() if (active and active.loaded_at) else ref_date.isoformat()
    bind_url = str(db.get_bind().url) if db.get_bind() is not None else "default"

    cache_key = (bind_url, scen_name, loaded_iso)
    if cache_key in _BACKTEST_CACHE:
        cached = dict(_BACKTEST_CACHE[cache_key])
        cached["cached"] = True
        return cached

    with _BACKTEST_LOCK:
        if cache_key in _BACKTEST_CACHE:
            cached = dict(_BACKTEST_CACHE[cache_key])
            cached["cached"] = True
            return cached
        return _run_backtest_90d_locked(db, cache_key, scen_name, ref_date)


def _run_backtest_90d_locked(
    db: Session,
    cache_key: tuple[str, str, str],
    scen_name: str,
    ref_date: date,
) -> dict[str, Any]:

    facilities = {f.id: f for f in db.scalars(select(Facility).order_by(Facility.id)).all()}
    medicines = {m.id: m for m in db.scalars(select(Medicine).order_by(Medicine.id)).all()}
    routes = {
        (r.from_facility_id, r.to_facility_id): r
        for r in db.scalars(select(TransportRoute)).all()
    }

    rows = db.execute(
        select(
            DailyConsumption.facility_id,
            DailyConsumption.medicine_id,
            DailyConsumption.consumption_date,
            DailyConsumption.quantity,
        ).order_by(
            DailyConsumption.facility_id,
            DailyConsumption.medicine_id,
            DailyConsumption.consumption_date.asc(),
        )
    ).all()

    series_by_pair: dict[tuple[str, str], list[tuple[date, float]]] = defaultdict(list)
    for fid, mid, c_date, qty in rows:
        series_by_pair[(fid, mid)].append((c_date, float(qty)))

    # Determine 90-day replay window from trailing consumption dates
    all_dates = sorted({c_date for _, _, c_date, _ in rows})
    if len(all_dates) <= BACKTEST_DAYS:
        replay_dates = all_dates
        warmup_count = 0
    else:
        replay_dates = all_dates[-BACKTEST_DAYS:]
        warmup_count = len(all_dates) - BACKTEST_DAYS

    window_start = replay_dates[0] if replay_dates else ref_date - timedelta(days=89)
    window_end = replay_dates[-1] if replay_dates else ref_date

    # Deterministically seed identical starting inventory on day 0 of the replay window
    rng = np.random.default_rng(42)
    initial_batches_template: dict[tuple[str, str], list[tuple[int, float]]] = {}
    pre_window_stats: dict[tuple[str, str], tuple[float, float]] = {}

    fac_ids = sorted(facilities.keys())
    med_ids = sorted(medicines.keys())

    for fid in fac_ids:
        fac = facilities[fid]
        for mid in med_ids:
            med = medicines[mid]
            pair_series = series_by_pair.get((fid, mid), [])
            if not pair_series:
                continue
            warmup_vals = [q for _, q in pair_series[:max(1, warmup_count)]]
            pre_mean = float(np.mean(warmup_vals[-30:])) if warmup_vals else 0.0
            pre_std = float(np.std(warmup_vals[-30:], ddof=1)) if len(warmup_vals[-30:]) > 1 else 0.1 * pre_mean
            pre_window_stats[(fid, mid)] = (pre_mean, pre_std)

            if pre_mean <= 0.01:
                continue

            # Medical stores & CHCs start with higher buffer + an older batch (14-20d expiry)
            # exceeding their own consumption before expiry, while PHCs / DHs start leaner.
            if fac.facility_type in ("medical_store", "chc"):
                cover_days = float(rng.uniform(38.0, 54.0))
                total_units = max(18.0, round(pre_mean * cover_days))
                old_share = round(total_units * 0.55)
                fresh_share = max(1.0, total_units - old_share)
                old_exp_day = int(rng.integers(14, 21))
                fresh_exp_day = int(rng.integers(120, 240))
                initial_batches_template[(fid, mid)] = [
                    (old_exp_day, float(old_share)),
                    (fresh_exp_day, float(fresh_share)),
                ]
            else:
                cover_days = float(rng.uniform(4.5, 11.0))
                total_units = max(4.0, round(pre_mean * cover_days))
                exp_day = int(rng.integers(70, 180))
                initial_batches_template[(fid, mid)] = [(exp_day, float(total_units))]

    def _simulate_mode(predictive_and_transfers: bool) -> dict[str, Any]:
        # Clone identical starting lots: (fid, mid) -> list of [exp_day_idx, qty]
        lots: dict[tuple[str, str], list[list[float]]] = {
            k: [[float(exp_d), float(qty)] for exp_d, qty in v]
            for k, v in initial_batches_template.items()
        }
        # Scheduled arrivals: arrival_day_idx -> list of (fid, mid, exp_day_idx, qty)
        arrivals: dict[int, list[tuple[str, str, int, float]]] = defaultdict(list)

        stockout_days = 0
        units_unmet = 0.0
        expired_units = 0.0
        expired_value = 0.0
        orders_placed = 0
        transfers_executed = 0

        daily_cum_unmet: list[float] = []
        daily_cum_expired_val: list[float] = []
        daily_stockouts: list[int] = []

        active_pairs = sorted(initial_batches_template.keys())

        for d_idx, cur_date in enumerate(replay_dates):
            # 1. Receive scheduled supplier orders or incoming transfers
            for fid, mid, exp_day, qty in arrivals.get(d_idx, ()):
                lots.setdefault((fid, mid), []).append([float(exp_day), float(qty)])
                lots[(fid, mid)].sort(key=lambda x: x[0])

            # 2. Dispose expired batches at start of day
            for key in active_pairs:
                mid = key[1]
                med = medicines[mid]
                valid_lots: list[list[float]] = []
                for lot in lots.get(key, []):
                    if int(lot[0]) < d_idx:
                        if lot[1] > 1e-6:
                            expired_units += lot[1]
                            expired_value += lot[1] * med.unit_cost
                    elif lot[1] > 1e-6:
                        valid_lots.append(lot)
                lots[key] = valid_lots

            # 3. Serve today's observed demand using FEFO
            stockouts_today = 0
            for key in active_pairs:
                fid, mid = key
                pair_series = series_by_pair[(fid, mid)]
                obs_idx = warmup_count + d_idx
                demand = pair_series[obs_idx][1] if obs_idx < len(pair_series) else 0.0
                if demand <= 0.0:
                    continue

                available = sum(l[1] for l in lots.get(key, []))
                if available >= demand:
                    rem = demand
                    for lot in lots[key]:
                        if rem <= 1e-9:
                            break
                        take = min(lot[1], rem)
                        lot[1] -= take
                        rem -= take
                else:
                    stockouts_today += 1
                    stockout_days += 1
                    units_unmet += demand - available
                    for lot in lots.get(key, []):
                        lot[1] = 0.0

            # Track pending incoming quantities per pair
            pending_in: dict[tuple[str, str], float] = defaultdict(float)
            for arr_d, arr_list in arrivals.items():
                if arr_d > d_idx:
                    for fid, mid, _, qty in arr_list:
                        pending_in[(fid, mid)] += qty

            # 4. Mode B proactive transfers (evaluated every 2 days or urgently)
            if predictive_and_transfers:
                for mid, med in medicines.items():
                    # Estimate trailing 14-day rate for each facility up to day d_idx (causal, no future leak)
                    rates: dict[str, float] = {}
                    on_hand: dict[str, float] = {}
                    for fid in fac_ids:
                        if (fid, mid) not in initial_batches_template:
                            continue
                        pair_series = series_by_pair[(fid, mid)]
                        end_slice = warmup_count + d_idx + 1
                        start_slice = max(0, end_slice - 14)
                        rates[fid] = max(0.1, float(np.mean([q for _, q in pair_series[start_slice:end_slice]])))
                        on_hand[fid] = sum(l[1] for l in lots.get((fid, mid), []))

                    # 4a. Identify needy receivers (< lead_time + 1 days cover including pending arrivals)
                    for dest_id in sorted(rates):
                        dest_fac = facilities[dest_id]
                        if med.cold_chain_required and not dest_fac.cold_chain_capable:
                            continue
                        eff_dest = on_hand[dest_id] + pending_in.get((dest_id, mid), 0.0)
                        dest_cover = eff_dest / rates[dest_id]
                        target_cover = med.supplier_lead_time_days + 4.0
                        if dest_cover >= med.supplier_lead_time_days + 1.0:
                            continue

                        need_qty = math.ceil(target_cover * rates[dest_id] - eff_dest)
                        if need_qty < 2:
                            continue

                        # Find compatible donor with surplus above safety + 14d reserve
                        best_donors = []
                        for donor_id in sorted(rates):
                            if donor_id == dest_id:
                                continue
                            route = routes.get((donor_id, dest_id))
                            if route is None:
                                continue
                            donor_fac = facilities[donor_id]
                            if med.cold_chain_required and (
                                not donor_fac.cold_chain_capable or not route.cold_chain_vehicle
                            ):
                                continue
                            transit_days = max(1, int(math.ceil(route.transit_time_hours / 24.0)))
                            if transit_days >= max(1.0, on_hand[dest_id] / rates[dest_id]):
                                continue
                            donor_reserve = (14.0 + 5.0) * rates[donor_id]
                            surplus = math.floor(on_hand[donor_id] - donor_reserve)
                            if surplus >= 2:
                                has_near_exp = any(
                                    (l[0] - d_idx) <= 35 and l[1] > 0
                                    for l in lots.get((donor_id, mid), [])
                                )
                                best_donors.append((0 if has_near_exp else 1, route.distance_km, donor_id, surplus, transit_days))

                        best_donors.sort()
                        for _, _, donor_id, surplus, transit_days in best_donors:
                            if need_qty <= 0:
                                break
                            send_qty = min(need_qty, surplus, routes[(donor_id, dest_id)].vehicle_capacity_units)
                            if send_qty <= 0:
                                continue

                            # Allocate earliest-expiring lots consumable at destination
                            rem_send = float(send_qty)
                            moved = 0.0
                            for lot in lots.get((donor_id, mid), []):
                                if rem_send <= 1e-6:
                                    break
                                rem_life = int(lot[0]) - d_idx - transit_days
                                if rem_life <= 2 or lot[1] <= 1e-6:
                                    continue
                                dest_can_consume = math.floor(rem_life * rates[dest_id])
                                take = min(rem_send, lot[1], max(0.0, dest_can_consume))
                                if take >= 1.0:
                                    take_int = math.floor(take)
                                    lot[1] -= take_int
                                    rem_send -= take_int
                                    moved += take_int
                                    arrivals[d_idx + transit_days].append(
                                        (dest_id, mid, int(lot[0]), float(take_int))
                                    )
                            if moved > 0:
                                on_hand[donor_id] -= moved
                                on_hand[dest_id] += moved
                                pending_in[(dest_id, mid)] += moved
                                need_qty -= int(moved)
                                transfers_executed += 1

                    # 4b. Proactive expiry-rescue pass for near-expiry donor lots
                    for donor_id in sorted(rates):
                        donor_fac = facilities[donor_id]
                        donor_reserve = (12.0 + 5.0) * rates[donor_id]
                        surplus = math.floor(on_hand[donor_id] - donor_reserve)
                        if surplus < 2:
                            continue
                        for lot in lots.get((donor_id, mid), []):
                            rem_days = int(lot[0]) - d_idx
                            if rem_days < 4 or rem_days > 24 or lot[1] <= 1.0:
                                continue
                            donor_can_use = rem_days * rates[donor_id]
                            excess_at_risk = math.floor(min(lot[1] - donor_can_use, surplus))
                            if excess_at_risk < 2:
                                continue
                            for dest_id in sorted(rates):
                                if dest_id == donor_id or excess_at_risk < 2:
                                    continue
                                route = routes.get((donor_id, dest_id))
                                dest_fac = facilities[dest_id]
                                if route is None:
                                    continue
                                if med.cold_chain_required and (
                                    not donor_fac.cold_chain_capable
                                    or not dest_fac.cold_chain_capable
                                    or not route.cold_chain_vehicle
                                ):
                                    continue
                                transit_days = max(1, int(math.ceil(route.transit_time_hours / 24.0)))
                                rem_life = rem_days - transit_days
                                if rem_life <= 2:
                                    continue
                                dest_headroom = math.floor(rem_life * rates[dest_id] * 0.9)
                                send_qty = int(min(excess_at_risk, dest_headroom, surplus, route.vehicle_capacity_units))
                                if send_qty >= 2:
                                    lot[1] -= send_qty
                                    on_hand[donor_id] -= send_qty
                                    on_hand[dest_id] += send_qty
                                    pending_in[(dest_id, mid)] += send_qty
                                    surplus -= send_qty
                                    excess_at_risk -= send_qty
                                    arrivals[d_idx + transit_days].append(
                                        (dest_id, mid, int(lot[0]), float(send_qty))
                                    )
                                    transfers_executed += 1

            # 5. Replenishment ordering step (Mode A reactive vs Mode B predictive ROP)
            for key in active_pairs:
                fid, mid = key
                med = medicines[mid]
                on_hand_val = sum(l[1] for l in lots.get(key, []))
                in_transit_val = pending_in.get(key, 0.0)
                eff_pos = on_hand_val + in_transit_val

                if not predictive_and_transfers:
                    # Mode A: Reactive only when effective stock hits <= 3 days of static pre-window mean
                    static_mean, _ = pre_window_stats[key]
                    trigger = 3.0 * max(0.1, static_mean)
                    if eff_pos <= trigger:
                        order_qty = max(1, int(math.ceil(18.0 * max(0.1, static_mean) - eff_pos)))
                        arrival_day = d_idx + med.supplier_lead_time_days
                        arrivals[arrival_day].append(
                            (fid, mid, arrival_day + med.shelf_life_days, float(order_qty))
                        )
                        orders_placed += 1
                else:
                    # Mode B: Predictive trailing 14-day rate + statistical safety stock ROP
                    pair_series = series_by_pair[key]
                    end_slice = warmup_count + d_idx + 1
                    start_slice = max(0, end_slice - 14)
                    recent_vals = [q for _, q in pair_series[start_slice:end_slice]]
                    mean_now = max(0.1, float(np.mean(recent_vals)))
                    std_now = float(np.std(recent_vals, ddof=1)) if len(recent_vals) > 1 else 0.15 * mean_now
                    ss = compute_statistical_safety_stock(
                        mean_now, std_now, med.supplier_lead_time_days, med.criticality_tier
                    )
                    rop = mean_now * med.supplier_lead_time_days + ss
                    if eff_pos <= rop:
                        target = mean_now * (med.supplier_lead_time_days + 16.0) + ss
                        order_qty = max(1, int(math.ceil(target - eff_pos)))
                        arrival_day = d_idx + med.supplier_lead_time_days
                        arrivals[arrival_day].append(
                            (fid, mid, arrival_day + med.shelf_life_days, float(order_qty))
                        )
                        orders_placed += 1

            daily_cum_unmet.append(round(units_unmet, 2))
            daily_cum_expired_val.append(round(expired_value, 2))
            daily_stockouts.append(stockouts_today)

        return {
            "metrics": {
                "stockout_days": stockout_days,
                "units_unmet": round(units_unmet, 2),
                "expired_units": round(expired_units, 2),
                "expired_value": round(expired_value, 2),
                "orders_placed": orders_placed,
                "transfers_executed": transfers_executed,
            },
            "daily_cum_unmet": daily_cum_unmet,
            "daily_cum_expired_val": daily_cum_expired_val,
            "daily_stockouts": daily_stockouts,
        }

    baseline_res = _simulate_mode(predictive_and_transfers=False)
    medisync_res = _simulate_mode(predictive_and_transfers=True)

    b_m = baseline_res["metrics"]
    m_m = medisync_res["metrics"]

    improvements = {
        "stockout_days_prevented": b_m["stockout_days"] - m_m["stockout_days"],
        "stockout_days_reduction_pct": _pct_improvement(b_m["stockout_days"], m_m["stockout_days"]),
        "units_unmet_prevented": round(b_m["units_unmet"] - m_m["units_unmet"], 2),
        "units_unmet_reduction_pct": _pct_improvement(b_m["units_unmet"], m_m["units_unmet"]),
        "expired_units_avoided": round(b_m["expired_units"] - m_m["expired_units"], 2),
        "expired_units_reduction_pct": _pct_improvement(b_m["expired_units"], m_m["expired_units"]),
        "expired_value_saved": round(b_m["expired_value"] - m_m["expired_value"], 2),
        "expired_value_reduction_pct": _pct_improvement(b_m["expired_value"], m_m["expired_value"]),
    }

    daily_series = [
        {
            "day_index": idx + 1,
            "date": cur_date.isoformat(),
            "baseline_cumulative_unmet": baseline_res["daily_cum_unmet"][idx],
            "medisync_cumulative_unmet": medisync_res["daily_cum_unmet"][idx],
            "baseline_cumulative_expired_value": baseline_res["daily_cum_expired_val"][idx],
            "medisync_cumulative_expired_value": medisync_res["daily_cum_expired_val"][idx],
            "baseline_stockouts_today": baseline_res["daily_stockouts"][idx],
            "medisync_stockouts_today": medisync_res["daily_stockouts"][idx],
        }
        for idx, cur_date in enumerate(replay_dates)
    ]

    result = {
        "is_simulated": True,
        "disclaimer": (
            "Simulated 90-day historical replay using deterministic synthetic demand and "
            "supply-chain rules (seed=42); not live hospital telemetry."
        ),
        "scenario_name": scen_name,
        "window_start_date": window_start.isoformat(),
        "window_end_date": window_end.isoformat(),
        "days_replayed": len(replay_dates),
        "baseline": b_m,
        "medisync": m_m,
        "improvements": improvements,
        "daily_series": daily_series,
        "cached": False,
    }

    if len(_BACKTEST_CACHE) >= 4:
        _BACKTEST_CACHE.clear()
    _BACKTEST_CACHE[cache_key] = dict(result)
    return result
