"""Pydantic response and request schemas for MediSync REST API."""

from datetime import date, datetime
import math

from pydantic import BaseModel, ConfigDict, Field, field_validator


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
    version: str = "0.1.0"
    environment: str = "development"
    database_ok: bool = True
    gemini_configured: bool = False
    rate_limit: dict[str, int | bool] = Field(default_factory=dict)
    active_scenario: str | None
    reference_date: date
    counts: ScenarioCounts


class ForecastPointOut(BaseModel):
    """Single day in the 30-day statistical demand forecast."""

    date: date
    day_index: int
    mean: float
    lower_80: float
    upper_80: float


class HistoryPointOut(BaseModel):
    """Single day of observed historical consumption."""

    date: date
    quantity: float


class DepletionPointOut(BaseModel):
    """Single day in the stock depletion simulation curve."""

    date: date
    day_index: int
    opening_stock: float
    incoming_units: float
    expired_units: float
    demand_expected: float
    closing_stock_expected: float
    closing_stock_optimistic: float
    closing_stock_pessimistic: float
    shortage_units: float


class StockoutRiskOut(BaseModel):
    """Stockout risk intelligence for a single (facility, medicine) pair."""

    model_config = ConfigDict(from_attributes=True)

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
    risk_level: str
    transfer_recommended_over_procure: bool


class ExpiryRiskOut(BaseModel):
    """FEFO batch expiry intelligence item."""

    model_config = ConfigDict(from_attributes=True)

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
    classification: str
    recommended_action: str


class StockoutRiskDetailOut(BaseModel):
    """Detailed risk drill-down with forecast bounds, depletion curve, and batches."""

    risk: StockoutRiskOut
    forecast_method: str
    residual_std: float
    history_30d: list[HistoryPointOut]
    forecast_series: list[ForecastPointOut]
    depletion_curve: list[DepletionPointOut]
    batches: list[ExpiryRiskOut]


class NetworkSummaryOut(BaseModel):
    """Executive KPI summary across stockout and expiry intelligence."""

    active_scenario: str | None
    reference_date: date
    total_facilities: int
    total_medicines: int
    total_stock_units: int
    total_stock_value: float
    critical_stockouts: int
    high_risk_stockouts: int
    medium_risk_stockouts: int
    low_risk_pairs: int
    total_units_short_30d: float
    units_at_risk: float
    value_of_expiring_stock: float
    expiring_batches_count: int
    will_expire_batches_count: int
    at_risk_batches_count: int
    watch_batches_count: int
    top_critical_risks: list[StockoutRiskOut]
    top_expiry_risks: list[ExpiryRiskOut]


class BatchAllocationOut(BaseModel):
    """Batch slice included inside a transfer proposal."""

    batch_id: str
    quantity: int
    expiry_date: date
    days_to_expiry: int


class DecisionAlternativeOut(BaseModel):
    """Alternative evaluated when resolving a facility shortage."""

    option: str
    feasible: bool
    estimated_cost: float
    lead_time_days: float
    selected: bool
    reason: str


class ProposalReasoningOut(BaseModel):
    """Structured justification and constraints check for a transfer proposal."""

    selected_option: str
    summary: str
    alternatives_considered: list[DecisionAlternativeOut]
    constraints_checked: list[str]
    donor_safety_stock: float
    donor_stock_after_transfer: int
    route_type: str = "direct"
    notes: str | None = None


class TransferProposalOut(BaseModel):
    """Inter-facility transfer proposal returned by /api/proposals."""

    id: str
    from_facility_id: str
    from_facility_name: str
    to_facility_id: str
    to_facility_name: str
    medicine_id: str
    medicine_name: str
    criticality_tier: int
    cold_chain_required: bool
    batches: list[BatchAllocationOut]
    quantity: int
    transit_time_hours: float
    cost: float
    expected_stockout_avoided_days: float
    expected_stockout_avoided_units: float
    expiry_waste_avoided: float
    expiry_value_avoided: float
    hop_group_id: str | None = None
    hop_sequence: int = 1
    status: str
    created_at: datetime
    updated_at: datetime
    reasoning: ProposalReasoningOut


class InfeasibleShortageOut(BaseModel):
    """Shortage that could not be fully covered via feasible transfers."""

    facility_id: str
    facility_name: str
    medicine_id: str
    medicine_name: str
    criticality_tier: int
    shortage_units_needed: float
    units_covered_by_transfer: int
    unmet_units: float
    days_of_cover: float
    blocking_reasons: list[str]
    fallback_decision: str
    alternatives_considered: list[DecisionAlternativeOut]


class ProposalSummaryOut(BaseModel):
    """Aggregate KPIs for the active transfer proposal set."""

    total_proposals: int
    pending_count: int
    approved_count: int
    rejected_count: int
    modified_count: int
    total_units_proposed: int
    total_transport_cost: float
    total_expiry_waste_avoided: float
    total_expiry_value_avoided: float
    infeasible_shortages_count: int


class ProposalPlanOut(BaseModel):
    """Combined proposals, infeasible diagnostics, and optimization KPIs."""

    proposals: list[TransferProposalOut]
    infeasible_cases: list[InfeasibleShortageOut]
    summary: ProposalSummaryOut


class ProposalActionRequest(BaseModel):
    """Optional actor and notes payload for approve/reject requests."""

    actor: str = Field(default="authorized_ops_officer", min_length=1, max_length=120)
    reason: str | None = Field(default=None, max_length=500)

    @field_validator("actor")
    @classmethod
    def _validate_actor(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("actor must not be blank")
        return cleaned

    @field_validator("reason")
    @classmethod
    def _normalize_reason(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned if cleaned else None


class ProposalModifyRequest(BaseModel):
    """Quantity edit payload for POST /api/proposals/{id}/modify."""

    quantity: int = Field(ge=1, le=1_000_000)
    actor: str = Field(default="authorized_ops_officer", min_length=1, max_length=120)
    reason: str | None = Field(default=None, max_length=500)

    @field_validator("actor")
    @classmethod
    def _validate_actor(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("actor must not be blank")
        return cleaned

    @field_validator("reason")
    @classmethod
    def _normalize_reason(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned if cleaned else None


class ProcurementRecommendationOut(BaseModel):
    """Net procurement recommendation produced by the reorder-point planner."""

    id: str
    facility_id: str
    facility_name: str
    medicine_id: str
    medicine_name: str
    criticality_tier: int
    supplier_lead_time_days: int
    unit_cost: float
    current_stock: int
    incoming_orders_qty: int
    planned_transfer_in_qty: int
    planned_transfer_out_qty: int
    effective_inventory: int
    reorder_point: float
    safety_stock: float
    service_level: float
    recommended_order_date: date
    recommended_qty: int
    estimated_cost: float
    urgency: str
    reason: str


class ProcurementSummaryOut(BaseModel):
    """Aggregate procurement KPIs."""

    total_recommendations: int
    critical_count: int
    high_count: int
    total_units_to_order: int
    total_estimated_cost: float
    units_offset_by_transfers: int
    units_offset_by_incoming_orders: int


class ProcurementPlanOut(BaseModel):
    """Response schema for GET /api/procurement."""

    recommendations: list[ProcurementRecommendationOut]
    summary: ProcurementSummaryOut


class AuditLogOut(BaseModel):
    """Audit trail entry returned by GET /api/audit."""

    id: int
    timestamp: datetime
    actor: str
    action: str
    entity_type: str
    entity_id: str
    previous_status: str | None
    new_status: str | None
    details: dict[str, object]


class ExplanationOut(BaseModel):
    """Grounded AI explanation response with guardrail and cache metadata."""

    headline: str
    root_causes: list[str]
    affected_facilities: list[str]
    recommended_action: str
    risk_if_ignored: str
    confidence_note: str
    source: str
    guardrail_triggered: bool
    fallback_reason: str | None = None
    cached: bool = False
    evidence_packet: dict[str, object]


class AskRequest(BaseModel):
    """Natural-language question request for POST /api/ask."""

    question: str = Field(min_length=2, max_length=500)

    @field_validator("question")
    @classmethod
    def _validate_question(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 2:
            raise ValueError("question must contain at least 2 non-whitespace characters")
        return cleaned


class AskResponseOut(BaseModel):
    """Natural-language query response with safe filter and matched engine rows."""

    question: str
    answer: str
    applied_filter: dict[str, object]
    matched_count: int
    results: list[dict[str, object]]
    source: str
    guardrail_triggered: bool
    fallback_reason: str | None = None


class SimulateRequest(BaseModel):
    """Scenario override parameters for non-mutating What-If simulation."""

    demand_multiplier: float = Field(default=1.0, ge=0.2, le=5.0)
    category_multipliers: dict[str, float] = Field(default_factory=dict)
    facility_multipliers: dict[str, float] = Field(default_factory=dict)
    supplier_delay_days: int = Field(default=0, ge=0, le=30)
    outage_facility_ids: list[str] = Field(default_factory=list, max_length=50)
    expiry_shift_days: int = Field(default=0, ge=-60, le=60)

    @field_validator("demand_multiplier")
    @classmethod
    def _validate_demand_multiplier(cls, value: float) -> float:
        if not math.isfinite(value):
            raise ValueError("demand_multiplier must be finite")
        return value

    @field_validator("category_multipliers", "facility_multipliers")
    @classmethod
    def _validate_multiplier_maps(cls, value: dict[str, float]) -> dict[str, float]:
        cleaned: dict[str, float] = {}
        for key, mult in value.items():
            clean_key = str(key).strip()
            if not clean_key or len(clean_key) > 64:
                raise ValueError("Multiplier key must be 1..64 non-whitespace characters")
            if not math.isfinite(mult) or mult < 0.2 or mult > 5.0:
                raise ValueError(
                    f"Multiplier for '{clean_key}' must be between 0.2 and 5.0"
                )
            cleaned[clean_key] = float(mult)
        return cleaned

    @field_validator("outage_facility_ids")
    @classmethod
    def _validate_outage_ids(cls, value: list[str]) -> list[str]:
        seen: set[str] = set()
        result: list[str] = []
        for item in value:
            clean = str(item).strip()
            if not clean or len(clean) > 32:
                raise ValueError("outage_facility_ids entries must be 1..32 characters")
            if clean not in seen:
                seen.add(clean)
                result.append(clean)
        return result


class SimulationSummaryMetrics(BaseModel):
    """Comparable KPI snapshot for baseline vs simulated runs."""

    critical_stockouts: int
    high_risk_stockouts: int
    total_units_short_30d: float
    units_at_risk: float
    value_of_expiring_stock: float
    proposals_count: int
    total_transfer_units: int
    transfer_cost: float
    expiry_waste_avoided: float
    infeasible_shortages_count: int
    procurement_orders_count: int
    procurement_units: int
    procurement_cost: float


class RiskDiffItemOut(BaseModel):
    """Before/after comparison for a single (facility, medicine) pair."""

    facility_id: str
    facility_name: str
    medicine_id: str
    medicine_name: str
    before_days_of_cover: float
    after_days_of_cover: float
    before_risk_level: str
    after_risk_level: str
    before_score: float
    after_score: float
    score_delta: float


class SimulatedProposalSummaryOut(BaseModel):
    """Compact transfer proposal produced under What-If simulation."""

    from_facility_id: str
    from_facility_name: str
    to_facility_id: str
    to_facility_name: str
    medicine_id: str
    medicine_name: str
    quantity: int
    transit_time_hours: float
    cost: float
    expiry_waste_avoided: float
    expected_stockout_avoided_days: float


class SimulationResultOut(BaseModel):
    """Full before/after comparison returned by POST /api/simulate."""

    scenario_name: str
    overrides_applied: dict[str, object]
    baseline_summary: SimulationSummaryMetrics
    simulated_summary: SimulationSummaryMetrics
    deltas: dict[str, float]
    risk_changes: list[RiskDiffItemOut]
    simulated_proposals: list[SimulatedProposalSummaryOut]
    simulated_infeasible_cases: list[InfeasibleShortageOut]


class BacktestModeMetricsOut(BaseModel):
    """Aggregate KPI metrics for a single backtest replay mode."""

    stockout_days: int
    units_unmet: float
    expired_units: float
    expired_value: float
    orders_placed: int
    transfers_executed: int


class BacktestImprovementsOut(BaseModel):
    """Absolute and percentage improvements of MediSync over reactive baseline."""

    stockout_days_prevented: int
    stockout_days_reduction_pct: float
    units_unmet_prevented: float
    units_unmet_reduction_pct: float
    expired_units_avoided: float
    expired_units_reduction_pct: float
    expired_value_saved: float
    expired_value_reduction_pct: float


class BacktestDayPointOut(BaseModel):
    """Single day in the 90-day comparative historical backtest."""

    day_index: int
    date: str
    baseline_cumulative_unmet: float
    medisync_cumulative_unmet: float
    baseline_cumulative_expired_value: float
    medisync_cumulative_expired_value: float
    baseline_stockouts_today: int
    medisync_stockouts_today: int


class BacktestResultOut(BaseModel):
    """90-day simulated historical backtest result returned by GET /api/backtest."""

    is_simulated: bool
    disclaimer: str
    scenario_name: str
    window_start_date: str
    window_end_date: str
    days_replayed: int
    baseline: BacktestModeMetricsOut
    medisync: BacktestModeMetricsOut
    improvements: BacktestImprovementsOut
    daily_series: list[BacktestDayPointOut]
    cached: bool = False
