"""Deterministic supply-chain dataset generator for MediSync (seed=42).

Generates two reproducible scenarios:
1. ``demo_canonical``: Exact 3-facility (A, B, C), 3-medicine (X, Y, Z) scenario
   matching the problem statement canonical example.
2. ``full_network``: 8 Indian healthcare facilities across Pune District and
   15 essential medicines with 12 months of daily demand, batch inventory,
   expiry pressures, supplier lead times, incoming orders, and transport lanes.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
import math
from typing import Any

import numpy as np

DEFAULT_SEED = 42
DEFAULT_REFERENCE_DATE = date(2026, 12, 10)
HISTORY_DAYS = 365


@dataclass(frozen=True)
class ScenarioSpec:
    """Metadata describing a supported simulation scenario."""

    name: str
    display_name: str
    description: str
    expected_facilities: int
    expected_medicines: int
    vehicle_default_capacity: int


SCENARIO_CATALOG: dict[str, ScenarioSpec] = {
    "demo_canonical": ScenarioSpec(
        name="demo_canonical",
        display_name="Canonical Demo (Facilities A/B/C & Medicines X/Y/Z)",
        description=(
            "Exact problem-statement demo: Medicine X (A=5, B=100, C=20), "
            "Medicine Y (A=80, B=10, C=15), Medicine Z (A=20, B=15, C=120). "
            "Facility A depletes Medicine X in ~4 days while B holds surplus "
            "and near-expiry stock."
        ),
        expected_facilities=3,
        expected_medicines=3,
        vehicle_default_capacity=100,
    ),
    "full_network": ScenarioSpec(
        name="full_network",
        display_name="Pune District Healthcare Network (8 Facilities, 15 Medicines)",
        description=(
            "Simulated last-mile supply chain across 8 district facilities and "
            "15 WHO-style essential medicines with 12 months of daily consumption, "
            "monsoon seasonality, demand spikes, near-expiry batches, incoming "
            "orders, and constrained transport lanes."
        ),
        expected_facilities=8,
        expected_medicines=15,
        vehicle_default_capacity=400,
    ),
}


@dataclass(frozen=True)
class GeneratedDataset:
    """In-memory deterministic bundle ready for SQLite persistence."""

    scenario: ScenarioSpec
    seed: int
    reference_date: date
    facilities: list[dict[str, Any]]
    medicines: list[dict[str, Any]]
    inventory_batches: list[dict[str, Any]]
    daily_consumption: list[dict[str, Any]]
    incoming_orders: list[dict[str, Any]]
    transport_routes: list[dict[str, Any]]


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Return great-circle distance in kilometers between two WGS84 coordinates."""
    earth_radius_km = 6371.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lon2 - lon1)
    a = (
        math.sin(d_phi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2.0) ** 2
    )
    return 2.0 * earth_radius_km * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))


def build_transport_routes(
    facilities: list[dict[str, Any]],
    vehicle_capacity_units: int,
) -> list[dict[str, Any]]:
    """Build a directed distance/transit-time matrix across all facility pairs."""
    routes: list[dict[str, Any]] = []
    for origin in facilities:
        for dest in facilities:
            if origin["id"] == dest["id"]:
                continue
            straight_km = haversine_km(
                origin["latitude"],
                origin["longitude"],
                dest["latitude"],
                dest["longitude"],
            )
            road_km = round(max(6.0, straight_km * 1.25), 1)
            transit_hours = round(road_km / 38.0 + 0.5, 2)
            cold_chain_vehicle = bool(
                origin["cold_chain_capable"] and dest["cold_chain_capable"]
            )
            cost_per_unit = round(0.25 + road_km * 0.03, 2)
            routes.append(
                {
                    "id": f"RTE-{origin['id']}-{dest['id']}",
                    "from_facility_id": origin["id"],
                    "to_facility_id": dest["id"],
                    "distance_km": road_km,
                    "transit_time_hours": transit_hours,
                    "vehicle_capacity_units": vehicle_capacity_units,
                    "cold_chain_vehicle": cold_chain_vehicle,
                    "transport_cost_per_unit": cost_per_unit,
                }
            )
    return routes


def _generate_daily_series(
    rng: np.random.Generator,
    reference_date: date,
    base_mean: float,
    seasonal_profile: str,
    weekday_sensitivity: float,
    spike_offsets: list[tuple[int, int, float]],
    preserve_trailing_mean: bool = False,
) -> list[tuple[date, float]]:
    """Generate 365 days of realistic daily demand ending on reference_date.

    Args:
        rng: Deterministic NumPy random generator.
        reference_date: Final day in the 12-month historical series.
        base_mean: Baseline expected daily consumption units.
        seasonal_profile: One of ``"none"``, ``"monsoon"``, or ``"winter"``.
        weekday_sensitivity: Multiplier amplitude for weekday vs Sunday OPD traffic.
        spike_offsets: List of ``(start_day_idx, duration_days, multiplier)`` spikes.
        preserve_trailing_mean: If True, keep the trailing 30-day average close to
            ``base_mean`` (used for canonical demo verification).
    """
    if base_mean <= 0.0:
        start_date = reference_date - timedelta(days=HISTORY_DAYS - 1)
        return [
            (start_date + timedelta(days=i), 0.0)
            for i in range(HISTORY_DAYS)
        ]

    start_date = reference_date - timedelta(days=HISTORY_DAYS - 1)
    weekday_weights = {
        0: 1.0 + 0.16 * weekday_sensitivity,   # Monday OPD rush
        1: 1.0 + 0.12 * weekday_sensitivity,   # Tuesday
        2: 1.0 + 0.06 * weekday_sensitivity,   # Wednesday
        3: 1.0 + 0.04 * weekday_sensitivity,   # Thursday
        4: 1.0 + 0.10 * weekday_sensitivity,   # Friday
        5: 1.0 - 0.08 * weekday_sensitivity,   # Saturday
        6: 1.0 - 0.40 * weekday_sensitivity,   # Sunday reduced OPD
    }

    spike_map: dict[int, float] = {}
    for start_idx, duration, mult in spike_offsets:
        for d in range(start_idx, min(HISTORY_DAYS, start_idx + duration)):
            spike_map[d] = max(spike_map.get(d, 1.0), mult)

    expected_rates: list[float] = []
    dates: list[date] = []
    for day_idx in range(HISTORY_DAYS):
        cur_date = start_date + timedelta(days=day_idx)
        dates.append(cur_date)
        wd_mult = weekday_weights[cur_date.weekday()]

        month = cur_date.month
        season_mult = 1.0
        if seasonal_profile == "monsoon":
            if month in (7, 8):
                season_mult = 1.85
            elif month in (6, 9):
                season_mult = 1.45
        elif seasonal_profile == "winter":
            if month in (12, 1, 2):
                season_mult = 1.35

        spike_mult = spike_map.get(day_idx, 1.0)
        expected_rates.append(base_mean * wd_mult * season_mult * spike_mult)

    noise = rng.normal(loc=1.0, scale=0.14, size=HISTORY_DAYS)
    noise = np.clip(noise, 0.55, 1.65)

    values = np.array(expected_rates) * noise
    if preserve_trailing_mean:
        # Calibrate trailing 30 days to stay tight around base_mean so ~days-of-cover
        # in canonical scenario matches the specification cleanly.
        trailing_slice = values[-30:]
        trailing_avg = float(np.mean(trailing_slice))
        if trailing_avg > 0:
            values[-30:] = trailing_slice * (base_mean / trailing_avg)

    rounded = np.maximum(0.0, np.round(values, 2))
    return list(zip(dates, [float(v) for v in rounded]))


def generate_demo_canonical(
    seed: int = DEFAULT_SEED,
    reference_date: date = DEFAULT_REFERENCE_DATE,
) -> GeneratedDataset:
    """Generate the exact canonical X/Y/Z scenario across Facilities A, B, and C."""
    rng = np.random.default_rng(seed)
    spec = SCENARIO_CATALOG["demo_canonical"]

    facilities: list[dict[str, Any]] = [
        {
            "id": "A",
            "name": "Facility A (District Clinic)",
            "facility_type": "phc",
            "region": "Pune Health Corridor",
            "latitude": 18.5204,
            "longitude": 73.8567,
            "storage_capacity": 500,
            "cold_chain_capable": True,
        },
        {
            "id": "B",
            "name": "Facility B (Regional Hub)",
            "facility_type": "medical_store",
            "region": "Pune Health Corridor",
            "latitude": 18.6100,
            "longitude": 74.0200,
            "storage_capacity": 1200,
            "cold_chain_capable": True,
        },
        {
            "id": "C",
            "name": "Facility C (Sub-District Hospital)",
            "facility_type": "chc",
            "region": "Pune Health Corridor",
            "latitude": 18.3800,
            "longitude": 74.1800,
            "storage_capacity": 700,
            "cold_chain_capable": True,
        },
    ]

    medicines: list[dict[str, Any]] = [
        {
            "id": "X",
            "name": "Medicine X",
            "category": "Essential Antibiotic / Biologic",
            "criticality_tier": 1,
            "criticality_weight": 3.0,
            "unit_cost": 45.0,
            "unit_volume": 1.0,
            "cold_chain_required": True,
            "shelf_life_days": 365,
            "supplier_lead_time_days": 10,
        },
        {
            "id": "Y",
            "name": "Medicine Y",
            "category": "Maternal Health",
            "criticality_tier": 1,
            "criticality_weight": 3.0,
            "unit_cost": 30.0,
            "unit_volume": 1.0,
            "cold_chain_required": False,
            "shelf_life_days": 540,
            "supplier_lead_time_days": 9,
        },
        {
            "id": "Z",
            "name": "Medicine Z",
            "category": "Rehydration & IV",
            "criticality_tier": 2,
            "criticality_weight": 2.0,
            "unit_cost": 20.0,
            "unit_volume": 1.0,
            "cold_chain_required": False,
            "shelf_life_days": 730,
            "supplier_lead_time_days": 8,
        },
    ]

    # Exact canonical quantities:
    # X: A=5, B=100, C=20
    # Y: A=80, B=10, C=15
    # Z: A=20, B=15, C=120
    inventory_batches: list[dict[str, Any]] = [
        # Medicine X
        {
            "batch_id": "CAN-X-A-01",
            "facility_id": "A",
            "medicine_id": "X",
            "quantity": 5,
            "expiry_date": reference_date + timedelta(days=90),
            "received_date": reference_date - timedelta(days=60),
        },
        {
            "batch_id": "CAN-X-B-01",
            "facility_id": "B",
            "medicine_id": "X",
            "quantity": 45,
            "expiry_date": reference_date + timedelta(days=18),
            "received_date": reference_date - timedelta(days=347),
        },
        {
            "batch_id": "CAN-X-B-02",
            "facility_id": "B",
            "medicine_id": "X",
            "quantity": 55,
            "expiry_date": reference_date + timedelta(days=180),
            "received_date": reference_date - timedelta(days=45),
        },
        {
            "batch_id": "CAN-X-C-01",
            "facility_id": "C",
            "medicine_id": "X",
            "quantity": 20,
            "expiry_date": reference_date + timedelta(days=140),
            "received_date": reference_date - timedelta(days=50),
        },
        # Medicine Y
        {
            "batch_id": "CAN-Y-A-01",
            "facility_id": "A",
            "medicine_id": "Y",
            "quantity": 30,
            "expiry_date": reference_date + timedelta(days=22),
            "received_date": reference_date - timedelta(days=310),
        },
        {
            "batch_id": "CAN-Y-A-02",
            "facility_id": "A",
            "medicine_id": "Y",
            "quantity": 50,
            "expiry_date": reference_date + timedelta(days=200),
            "received_date": reference_date - timedelta(days=40),
        },
        {
            "batch_id": "CAN-Y-B-01",
            "facility_id": "B",
            "medicine_id": "Y",
            "quantity": 10,
            "expiry_date": reference_date + timedelta(days=120),
            "received_date": reference_date - timedelta(days=30),
        },
        {
            "batch_id": "CAN-Y-C-01",
            "facility_id": "C",
            "medicine_id": "Y",
            "quantity": 15,
            "expiry_date": reference_date + timedelta(days=150),
            "received_date": reference_date - timedelta(days=35),
        },
        # Medicine Z
        {
            "batch_id": "CAN-Z-A-01",
            "facility_id": "A",
            "medicine_id": "Z",
            "quantity": 20,
            "expiry_date": reference_date + timedelta(days=160),
            "received_date": reference_date - timedelta(days=45),
        },
        {
            "batch_id": "CAN-Z-B-01",
            "facility_id": "B",
            "medicine_id": "Z",
            "quantity": 15,
            "expiry_date": reference_date + timedelta(days=110),
            "received_date": reference_date - timedelta(days=55),
        },
        {
            "batch_id": "CAN-Z-C-01",
            "facility_id": "C",
            "medicine_id": "Z",
            "quantity": 45,
            "expiry_date": reference_date + timedelta(days=25),
            "received_date": reference_date - timedelta(days=320),
        },
        {
            "batch_id": "CAN-Z-C-02",
            "facility_id": "C",
            "medicine_id": "Z",
            "quantity": 75,
            "expiry_date": reference_date + timedelta(days=210),
            "received_date": reference_date - timedelta(days=30),
        },
    ]

    # Daily demand targets calibrated so A runs out of X in ~4 days (5 / 1.25 = 4.0)
    # and B/C expiry dynamics align cleanly.
    demand_means: dict[tuple[str, str], float] = {
        ("A", "X"): 1.25,
        ("B", "X"): 1.50,
        ("C", "X"): 1.40,
        ("A", "Y"): 1.20,
        ("B", "Y"): 2.00,
        ("C", "Y"): 1.80,
        ("A", "Z"): 1.50,
        ("B", "Z"): 2.50,
        ("C", "Z"): 1.80,
    }

    daily_consumption: list[dict[str, Any]] = []
    for fac in facilities:
        for med in medicines:
            series = _generate_daily_series(
                rng=rng,
                reference_date=reference_date,
                base_mean=demand_means[(fac["id"], med["id"])],
                seasonal_profile="none",
                weekday_sensitivity=0.35,
                spike_offsets=[],
                preserve_trailing_mean=True,
            )
            for c_date, qty in series:
                daily_consumption.append(
                    {
                        "facility_id": fac["id"],
                        "medicine_id": med["id"],
                        "consumption_date": c_date,
                        "quantity": qty,
                    }
                )

    incoming_orders: list[dict[str, Any]] = [
        {
            "id": "ORD-CAN-01",
            "facility_id": "A",
            "medicine_id": "Z",
            "quantity": 20,
            "order_date": reference_date - timedelta(days=3),
            "expected_arrival_date": reference_date + timedelta(days=5),
            "status": "in_transit",
        },
    ]

    transport_routes = build_transport_routes(
        facilities=facilities,
        vehicle_capacity_units=spec.vehicle_default_capacity,
    )

    return GeneratedDataset(
        scenario=spec,
        seed=seed,
        reference_date=reference_date,
        facilities=facilities,
        medicines=medicines,
        inventory_batches=inventory_batches,
        daily_consumption=daily_consumption,
        incoming_orders=incoming_orders,
        transport_routes=transport_routes,
    )


def generate_full_network(
    seed: int = DEFAULT_SEED,
    reference_date: date = DEFAULT_REFERENCE_DATE,
) -> GeneratedDataset:
    """Generate the 8-facility, 15-medicine Pune District health supply network."""
    rng = np.random.default_rng(seed)
    spec = SCENARIO_CATALOG["full_network"]

    facilities: list[dict[str, Any]] = [
        {
            "id": "FAC-01",
            "name": "Pune District Hospital",
            "facility_type": "district_hospital",
            "region": "Pune District, Maharashtra",
            "latitude": 18.5204,
            "longitude": 73.8567,
            "storage_capacity": 8500,
            "cold_chain_capable": True,
        },
        {
            "id": "FAC-02",
            "name": "Pune Regional Medical Store",
            "facility_type": "medical_store",
            "region": "Pune District, Maharashtra",
            "latitude": 18.5626,
            "longitude": 73.9140,
            "storage_capacity": 14000,
            "cold_chain_capable": True,
        },
        {
            "id": "FAC-03",
            "name": "Baramati CHC",
            "facility_type": "chc",
            "region": "Pune District, Maharashtra",
            "latitude": 18.1517,
            "longitude": 74.5767,
            "storage_capacity": 8000,
            "cold_chain_capable": True,
        },
        {
            "id": "FAC-04",
            "name": "Shirur CHC",
            "facility_type": "chc",
            "region": "Pune District, Maharashtra",
            "latitude": 18.8260,
            "longitude": 74.3740,
            "storage_capacity": 6500,
            "cold_chain_capable": True,
        },
        {
            "id": "FAC-05",
            "name": "Junnar PHC",
            "facility_type": "phc",
            "region": "Pune District, Maharashtra",
            "latitude": 19.2089,
            "longitude": 73.8744,
            "storage_capacity": 3500,
            "cold_chain_capable": True,
        },
        {
            "id": "FAC-06",
            "name": "Mulshi Rural PHC",
            "facility_type": "phc",
            "region": "Pune District, Maharashtra",
            "latitude": 18.5011,
            "longitude": 73.5130,
            "storage_capacity": 2500,
            "cold_chain_capable": False,
        },
        {
            "id": "FAC-07",
            "name": "Daund PHC",
            "facility_type": "phc",
            "region": "Pune District, Maharashtra",
            "latitude": 18.4650,
            "longitude": 74.5789,
            "storage_capacity": 2400,
            "cold_chain_capable": False,
        },
        {
            "id": "FAC-08",
            "name": "Bhor CHC",
            "facility_type": "chc",
            "region": "Pune District, Maharashtra",
            "latitude": 18.1528,
            "longitude": 73.8419,
            "storage_capacity": 5000,
            "cold_chain_capable": True,
        },
    ]

    # Metadata includes seasonal profile used only during daily series synthesis
    medicine_specs: list[dict[str, Any]] = [
        {
            "id": "MED-01",
            "name": "Human Insulin (Regular)",
            "category": "Endocrine",
            "criticality_tier": 1,
            "criticality_weight": 3.0,
            "unit_cost": 145.0,
            "unit_volume": 1.0,
            "cold_chain_required": True,
            "shelf_life_days": 365,
            "supplier_lead_time_days": 10,
            "seasonal": "none",
            "base_demand": 6.0,
        },
        {
            "id": "MED-02",
            "name": "Oxytocin Injection (10 IU)",
            "category": "Maternal Health",
            "criticality_tier": 1,
            "criticality_weight": 3.0,
            "unit_cost": 28.0,
            "unit_volume": 0.5,
            "cold_chain_required": True,
            "shelf_life_days": 365,
            "supplier_lead_time_days": 9,
            "seasonal": "none",
            "base_demand": 5.5,
        },
        {
            "id": "MED-03",
            "name": "Polyvalent Anti-Snake Venom",
            "category": "Emergency / Antivenom",
            "criticality_tier": 1,
            "criticality_weight": 3.0,
            "unit_cost": 480.0,
            "unit_volume": 1.5,
            "cold_chain_required": True,
            "shelf_life_days": 540,
            "supplier_lead_time_days": 14,
            "seasonal": "monsoon",
            "base_demand": 2.2,
        },
        {
            "id": "MED-04",
            "name": "Epinephrine (Adrenaline) 1mg/mL",
            "category": "Emergency",
            "criticality_tier": 1,
            "criticality_weight": 3.0,
            "unit_cost": 22.0,
            "unit_volume": 0.5,
            "cold_chain_required": False,
            "shelf_life_days": 540,
            "supplier_lead_time_days": 11,
            "seasonal": "none",
            "base_demand": 3.5,
        },
        {
            "id": "MED-05",
            "name": "Ceftriaxone 1g IV",
            "category": "Antibiotic",
            "criticality_tier": 1,
            "criticality_weight": 3.0,
            "unit_cost": 65.0,
            "unit_volume": 1.0,
            "cold_chain_required": False,
            "shelf_life_days": 730,
            "supplier_lead_time_days": 8,
            "seasonal": "monsoon",
            "base_demand": 7.5,
        },
        {
            "id": "MED-06",
            "name": "Amoxicillin 500mg",
            "category": "Antibiotic",
            "criticality_tier": 2,
            "criticality_weight": 2.0,
            "unit_cost": 4.5,
            "unit_volume": 0.4,
            "cold_chain_required": False,
            "shelf_life_days": 730,
            "supplier_lead_time_days": 7,
            "seasonal": "monsoon",
            "base_demand": 18.0,
        },
        {
            "id": "MED-07",
            "name": "Artemether-Lumefantrine",
            "category": "Antimalarial",
            "criticality_tier": 2,
            "criticality_weight": 2.0,
            "unit_cost": 35.0,
            "unit_volume": 0.6,
            "cold_chain_required": False,
            "shelf_life_days": 540,
            "supplier_lead_time_days": 12,
            "seasonal": "monsoon",
            "base_demand": 6.5,
        },
        {
            "id": "MED-08",
            "name": "Oral Rehydration Salts (ORS)",
            "category": "Rehydration",
            "criticality_tier": 2,
            "criticality_weight": 2.0,
            "unit_cost": 8.0,
            "unit_volume": 0.5,
            "cold_chain_required": False,
            "shelf_life_days": 730,
            "supplier_lead_time_days": 5,
            "seasonal": "monsoon",
            "base_demand": 22.0,
        },
        {
            "id": "MED-09",
            "name": "Ringer Lactate IV (500 mL)",
            "category": "IV Fluids",
            "criticality_tier": 2,
            "criticality_weight": 2.0,
            "unit_cost": 42.0,
            "unit_volume": 2.0,
            "cold_chain_required": False,
            "shelf_life_days": 730,
            "supplier_lead_time_days": 6,
            "seasonal": "monsoon",
            "base_demand": 10.0,
        },
        {
            "id": "MED-10",
            "name": "Salbutamol Inhaler",
            "category": "Respiratory",
            "criticality_tier": 2,
            "criticality_weight": 2.0,
            "unit_cost": 110.0,
            "unit_volume": 0.8,
            "cold_chain_required": False,
            "shelf_life_days": 540,
            "supplier_lead_time_days": 9,
            "seasonal": "winter",
            "base_demand": 5.0,
        },
        {
            "id": "MED-11",
            "name": "Metformin 500mg",
            "category": "Chronic / Metabolic",
            "criticality_tier": 3,
            "criticality_weight": 1.0,
            "unit_cost": 3.0,
            "unit_volume": 0.3,
            "cold_chain_required": False,
            "shelf_life_days": 730,
            "supplier_lead_time_days": 6,
            "seasonal": "none",
            "base_demand": 20.0,
        },
        {
            "id": "MED-12",
            "name": "Paracetamol 500mg",
            "category": "Analgesic / Antipyretic",
            "criticality_tier": 3,
            "criticality_weight": 1.0,
            "unit_cost": 2.0,
            "unit_volume": 0.3,
            "cold_chain_required": False,
            "shelf_life_days": 730,
            "supplier_lead_time_days": 5,
            "seasonal": "winter",
            "base_demand": 28.0,
        },
        {
            "id": "MED-13",
            "name": "Ibuprofen 400mg",
            "category": "Analgesic",
            "criticality_tier": 3,
            "criticality_weight": 1.0,
            "unit_cost": 3.5,
            "unit_volume": 0.3,
            "cold_chain_required": False,
            "shelf_life_days": 730,
            "supplier_lead_time_days": 6,
            "seasonal": "none",
            "base_demand": 15.0,
        },
        {
            "id": "MED-14",
            "name": "Omeprazole 20mg",
            "category": "Gastrointestinal",
            "criticality_tier": 3,
            "criticality_weight": 1.0,
            "unit_cost": 4.0,
            "unit_volume": 0.3,
            "cold_chain_required": False,
            "shelf_life_days": 730,
            "supplier_lead_time_days": 7,
            "seasonal": "none",
            "base_demand": 14.0,
        },
        {
            "id": "MED-15",
            "name": "Iron + Folic Acid",
            "category": "Maternal / Nutritional",
            "criticality_tier": 3,
            "criticality_weight": 1.0,
            "unit_cost": 2.5,
            "unit_volume": 0.3,
            "cold_chain_required": False,
            "shelf_life_days": 730,
            "supplier_lead_time_days": 6,
            "seasonal": "none",
            "base_demand": 19.0,
        },
    ]

    medicines: list[dict[str, Any]] = [
        {
            "id": m["id"],
            "name": m["name"],
            "category": m["category"],
            "criticality_tier": m["criticality_tier"],
            "criticality_weight": m["criticality_weight"],
            "unit_cost": m["unit_cost"],
            "unit_volume": m["unit_volume"],
            "cold_chain_required": m["cold_chain_required"],
            "shelf_life_days": m["shelf_life_days"],
            "supplier_lead_time_days": m["supplier_lead_time_days"],
        }
        for m in medicine_specs
    ]

    facility_demand_scale = {
        "FAC-01": 1.55,   # District hospital - highest clinical load
        "FAC-02": 0.90,   # Regional medical store - modest direct issue baseline
        "FAC-03": 1.15,   # Baramati CHC
        "FAC-04": 1.05,   # Shirur CHC
        "FAC-05": 0.65,   # Junnar PHC
        "FAC-06": 0.50,   # Mulshi Rural PHC
        "FAC-07": 0.55,   # Daund PHC
        "FAC-08": 0.95,   # Bhor CHC
    }

    # Localized outbreak / health-camp demand spikes: (start_day_idx, duration, mult)
    facility_spikes: dict[tuple[str, str], list[tuple[int, int, float]]] = {
        ("FAC-03", "MED-08"): [(210, 8, 2.3)],
        ("FAC-05", "MED-07"): [(235, 10, 2.5)],
        ("FAC-01", "MED-05"): [(260, 6, 2.0)],
        ("FAC-08", "MED-03"): [(225, 7, 2.8)],
        ("FAC-04", "MED-10"): [(330, 7, 1.9)],
    }

    daily_consumption: list[dict[str, Any]] = []
    mean_daily_lookup: dict[tuple[str, str], float] = {}

    for fac in facilities:
        scale = facility_demand_scale[fac["id"]]
        for med_spec in medicine_specs:
            # Facilities without cold-chain capability do not hold/dispense cold-chain items
            if med_spec["cold_chain_required"] and not fac["cold_chain_capable"]:
                base_mean = 0.0
            else:
                jitter = float(rng.uniform(0.88, 1.12))
                base_mean = round(med_spec["base_demand"] * scale * jitter, 2)

            spikes = facility_spikes.get((fac["id"], med_spec["id"]), [])
            weekday_sens = 0.25 if med_spec["criticality_tier"] == 1 else 0.70

            series = _generate_daily_series(
                rng=rng,
                reference_date=reference_date,
                base_mean=base_mean,
                seasonal_profile=med_spec["seasonal"],
                weekday_sensitivity=weekday_sens,
                spike_offsets=spikes,
                preserve_trailing_mean=False,
            )

            trailing_30_mean = float(np.mean([qty for _, qty in series[-30:]]))
            mean_daily_lookup[(fac["id"], med_spec["id"])] = trailing_30_mean

            for c_date, qty in series:
                daily_consumption.append(
                    {
                        "facility_id": fac["id"],
                        "medicine_id": med_spec["id"],
                        "consumption_date": c_date,
                        "quantity": qty,
                    }
                )

    # Deliberately engineer shortage pairs (~2.5-4 days of cover) and
    # surplus + near-expiry donor pairs (with older batches expiring within 15-30 days).
    shortage_cover_days: dict[tuple[str, str], float] = {
        ("FAC-01", "MED-01"): 3.0,
        ("FAC-05", "MED-02"): 2.5,
        ("FAC-08", "MED-03"): 3.0,
        ("FAC-06", "MED-06"): 3.0,
        ("FAC-07", "MED-08"): 3.5,
        ("FAC-05", "MED-07"): 4.0,
        ("FAC-01", "MED-09"): 3.5,
        ("FAC-07", "MED-12"): 4.0,
        ("FAC-08", "MED-04"): 3.8,
        ("FAC-06", "MED-11"): 4.2,
    }

    surplus_near_expiry_donors: dict[tuple[str, str], tuple[float, int]] = {
        # (total_cover_days, near_expiry_days)
        ("FAC-02", "MED-01"): (55.0, 19),
        ("FAC-03", "MED-02"): (48.0, 17),
        ("FAC-02", "MED-03"): (60.0, 23),
        ("FAC-04", "MED-06"): (45.0, 24),
        ("FAC-02", "MED-08"): (52.0, 21),
        ("FAC-03", "MED-07"): (50.0, 20),
        ("FAC-04", "MED-09"): (46.0, 26),
        ("FAC-02", "MED-12"): (58.0, 25),
        ("FAC-02", "MED-04"): (45.0, 22),
        ("FAC-03", "MED-11"): (48.0, 27),
    }

    inventory_batches: list[dict[str, Any]] = []
    for fac in facilities:
        for med in medicines:
            fid, mid = fac["id"], med["id"]
            if med["cold_chain_required"] and not fac["cold_chain_capable"]:
                continue

            avg_demand = max(0.5, mean_daily_lookup[(fid, mid)])

            if (fid, mid) in shortage_cover_days:
                target_days = shortage_cover_days[(fid, mid)]
                qty = max(2, int(round(avg_demand * target_days)))
                exp_days = int(rng.integers(75, 190))
                inventory_batches.append(
                    {
                        "batch_id": f"B-{fid}-{mid}-01",
                        "facility_id": fid,
                        "medicine_id": mid,
                        "quantity": qty,
                        "expiry_date": reference_date + timedelta(days=exp_days),
                        "received_date": reference_date - timedelta(days=60),
                    }
                )
            elif (fid, mid) in surplus_near_expiry_donors:
                total_days, near_exp_days = surplus_near_expiry_donors[(fid, mid)]
                total_qty = max(30, int(round(avg_demand * total_days)))
                # Make near-expiry batch exceed what donor itself can consume before expiry
                near_qty = max(12, int(round(total_qty * 0.45)))
                fresh_qty = total_qty - near_qty

                inventory_batches.append(
                    {
                        "batch_id": f"B-{fid}-{mid}-01",
                        "facility_id": fid,
                        "medicine_id": mid,
                        "quantity": near_qty,
                        "expiry_date": reference_date + timedelta(days=near_exp_days),
                        "received_date": reference_date
                        - timedelta(days=max(30, med["shelf_life_days"] - near_exp_days)),
                    }
                )
                inventory_batches.append(
                    {
                        "batch_id": f"B-{fid}-{mid}-02",
                        "facility_id": fid,
                        "medicine_id": mid,
                        "quantity": fresh_qty,
                        "expiry_date": reference_date
                        + timedelta(days=int(rng.integers(150, min(330, med["shelf_life_days"])))),
                        "received_date": reference_date - timedelta(days=25),
                    }
                )
            else:
                # Normal operating stock (medical store holds higher buffer stock)
                if fac["facility_type"] == "medical_store":
                    cover_days = float(rng.uniform(32.0, 50.0))
                else:
                    cover_days = float(rng.uniform(12.0, 26.0))
                total_qty = max(6, int(round(avg_demand * cover_days)))
                split_ratio = float(rng.uniform(0.35, 0.55))
                b1_qty = max(3, int(round(total_qty * split_ratio)))
                b2_qty = max(1, total_qty - b1_qty)

                b1_exp = int(rng.integers(55, 140))
                b2_exp = int(rng.integers(150, min(360, med["shelf_life_days"])))

                inventory_batches.append(
                    {
                        "batch_id": f"B-{fid}-{mid}-01",
                        "facility_id": fid,
                        "medicine_id": mid,
                        "quantity": b1_qty,
                        "expiry_date": reference_date + timedelta(days=b1_exp),
                        "received_date": reference_date - timedelta(days=90),
                    }
                )
                inventory_batches.append(
                    {
                        "batch_id": f"B-{fid}-{mid}-02",
                        "facility_id": fid,
                        "medicine_id": mid,
                        "quantity": b2_qty,
                        "expiry_date": reference_date + timedelta(days=b2_exp),
                        "received_date": reference_date - timedelta(days=20),
                    }
                )

    incoming_orders: list[dict[str, Any]] = [
        {
            "id": "ORD-FN-01",
            "facility_id": "FAC-01",
            "medicine_id": "MED-05",
            "quantity": 120,
            "order_date": reference_date - timedelta(days=5),
            "expected_arrival_date": reference_date + timedelta(days=3),
            "status": "in_transit",
        },
        {
            "id": "ORD-FN-02",
            "facility_id": "FAC-03",
            "medicine_id": "MED-10",
            "quantity": 80,
            "order_date": reference_date - timedelta(days=4),
            "expected_arrival_date": reference_date + timedelta(days=5),
            "status": "in_transit",
        },
        {
            "id": "ORD-FN-03",
            "facility_id": "FAC-04",
            "medicine_id": "MED-13",
            "quantity": 150,
            "order_date": reference_date - timedelta(days=2),
            "expected_arrival_date": reference_date + timedelta(days=4),
            "status": "in_transit",
        },
        {
            "id": "ORD-FN-04",
            "facility_id": "FAC-02",
            "medicine_id": "MED-01",
            "quantity": 180,
            "order_date": reference_date - timedelta(days=2),
            "expected_arrival_date": reference_date + timedelta(days=8),
            "status": "ordered",
        },
        {
            "id": "ORD-FN-05",
            "facility_id": "FAC-05",
            "medicine_id": "MED-14",
            "quantity": 90,
            "order_date": reference_date - timedelta(days=1),
            "expected_arrival_date": reference_date + timedelta(days=6),
            "status": "ordered",
        },
        {
            "id": "ORD-FN-06",
            "facility_id": "FAC-08",
            "medicine_id": "MED-15",
            "quantity": 160,
            "order_date": reference_date - timedelta(days=3),
            "expected_arrival_date": reference_date + timedelta(days=3),
            "status": "in_transit",
        },
    ]

    transport_routes = build_transport_routes(
        facilities=facilities,
        vehicle_capacity_units=spec.vehicle_default_capacity,
    )

    return GeneratedDataset(
        scenario=spec,
        seed=seed,
        reference_date=reference_date,
        facilities=facilities,
        medicines=medicines,
        inventory_batches=inventory_batches,
        daily_consumption=daily_consumption,
        incoming_orders=incoming_orders,
        transport_routes=transport_routes,
    )


def generate_scenario_dataset(
    scenario_name: str,
    seed: int = DEFAULT_SEED,
    reference_date: date = DEFAULT_REFERENCE_DATE,
) -> GeneratedDataset:
    """Generate a deterministic dataset by scenario name."""
    if scenario_name == "demo_canonical":
        return generate_demo_canonical(seed=seed, reference_date=reference_date)
    if scenario_name == "full_network":
        return generate_full_network(seed=seed, reference_date=reference_date)
    raise ValueError(f"Unknown scenario '{scenario_name}'. Expected one of {list(SCENARIO_CATALOG)}.")
