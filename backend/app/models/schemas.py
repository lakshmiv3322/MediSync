"""Pydantic response and request schemas for MediSync REST API."""

from datetime import date, datetime

from pydantic import BaseModel, ConfigDict


class FacilityOut(BaseModel):
    """Facility representation returned by GET /api/facilities."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    facility_type: str
    region: str
    latitude: float
    longitude: float
    storage_capacity: int
    cold_chain_capable: bool
    total_stock_units: int = 0
    batch_count: int = 0
    capacity_utilization_pct: float = 0.0


class MedicineOut(BaseModel):
    """Medicine representation returned by GET /api/medicines."""

    model_config = ConfigDict(from_attributes=True)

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
    total_network_stock: int = 0
    near_expiry_stock: int = 0


class InventoryBatchOut(BaseModel):
    """Batch inventory record returned by GET /api/inventory."""

    batch_id: str
    facility_id: str
    facility_name: str
    medicine_id: str
    medicine_name: str
    category: str
    criticality_tier: int
    cold_chain_required: bool
    quantity: int
    expiry_date: date
    received_date: date
    days_to_expiry: int
    is_near_expiry: bool


class InventoryPositionOut(BaseModel):
    """Aggregated stock per (facility, medicine) for quick inventory inspection."""

    facility_id: str
    facility_name: str
    medicine_id: str
    medicine_name: str
    total_quantity: int
    batch_count: int
    earliest_expiry_date: date | None
    days_to_earliest_expiry: int | None
    near_expiry_quantity: int
    avg_30d_daily_consumption: float


class TransportRouteOut(BaseModel):
    """Directed facility-to-facility transport lane."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    from_facility_id: str
    to_facility_id: str
    distance_km: float
    transit_time_hours: float
    vehicle_capacity_units: int
    cold_chain_vehicle: bool
    transport_cost_per_unit: float


class IncomingOrderOut(BaseModel):
    """Pending replenishment order."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    facility_id: str
    medicine_id: str
    quantity: int
    order_date: date
    expected_arrival_date: date
    status: str


class ScenarioOut(BaseModel):
    """Available simulation scenario metadata."""

    model_config = ConfigDict(from_attributes=True)

    name: str
    display_name: str
    description: str
    seed: int
    reference_date: date
    vehicle_default_capacity: int
    expected_facilities: int
    expected_medicines: int
    is_active: bool
    loaded_at: datetime | None = None


class ScenarioCounts(BaseModel):
    """Row counts loaded into SQLite for a scenario."""

    facilities: int
    medicines: int
    inventory_batches: int
    daily_consumption_records: int
    incoming_orders: int
    transport_routes: int


class ScenarioLoadResponse(BaseModel):
    """Response returned by POST /api/scenarios/{name}/load."""

    status: str
    scenario: str
    seed: int
    reference_date: date
    counts: ScenarioCounts


class HealthOut(BaseModel):
    """Health check response."""

    status: str
    app_name: str
    active_scenario: str | None
    reference_date: date
    counts: ScenarioCounts
