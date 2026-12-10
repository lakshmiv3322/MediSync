"""Shared clinical inventory policy constants (service levels, z-scores, safety stock)."""

from __future__ import annotations

import math

# Service levels and inverse-normal z-scores by WHO-style criticality tier
SERVICE_LEVEL_BY_TIER: dict[int, float] = {
    1: 0.99,   # Life-saving: 99% service level
    2: 0.95,   # Important: 95% service level
    3: 0.90,   # Routine: 90% service level
}

Z_SCORE_BY_TIER: dict[int, float] = {
    1: 2.3263,
    2: 1.6449,
    3: 1.2816,
}

# Minimum clinical days of safety stock reserved at a donor facility
DONOR_MIN_SAFETY_DAYS_BY_TIER: dict[int, float] = {
    1: 5.0,
    2: 4.0,
    3: 3.0,
}

REDISTRIBUTION_HORIZON_DAYS = 14
PROCUREMENT_TARGET_DAYS = 30


def get_service_level_and_z(criticality_tier: int) -> tuple[float, float]:
    """Return target service level and z-score for a medicine criticality tier."""
    tier = criticality_tier if criticality_tier in SERVICE_LEVEL_BY_TIER else 2
    return SERVICE_LEVEL_BY_TIER[tier], Z_SCORE_BY_TIER[tier]


def compute_statistical_safety_stock(
    avg_daily_demand: float,
    residual_std: float,
    lead_time_days: int,
    criticality_tier: int,
) -> float:
    """Compute statistical safety stock: z * daily_sigma * sqrt(lead_time_days)."""
    if avg_daily_demand <= 0.0:
        return 0.0
    _, z = get_service_level_and_z(criticality_tier)
    effective_sigma = max(residual_std, 0.10 * avg_daily_demand)
    return round(z * effective_sigma * math.sqrt(max(1, lead_time_days)), 2)


def compute_donor_safety_stock(
    avg_daily_demand: float,
    residual_std: float,
    lead_time_days: int,
    criticality_tier: int,
) -> float:
    """Compute minimum safety buffer a donor facility must retain after transfers."""
    if avg_daily_demand <= 0.0:
        return 0.0
    stat_ss = compute_statistical_safety_stock(
        avg_daily_demand, residual_std, lead_time_days, criticality_tier
    )
    min_days = DONOR_MIN_SAFETY_DAYS_BY_TIER.get(criticality_tier, 4.0)
    return round(max(stat_ss, min_days * avg_daily_demand), 2)
