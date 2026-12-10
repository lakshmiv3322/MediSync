/**
 * Typed REST client for MediSync FastAPI backend.
 * All operational metrics rendered in the UI come strictly from these endpoints.
 */

export interface ScenarioCounts {
  facilities: number;
  medicines: number;
  inventory_batches: number;
  daily_consumption_records: number;
  incoming_orders: number;
  transport_routes: number;
}

export interface HealthOut {
  status: string;
  app_name: string;
  version?: string;
  environment?: string;
  database_ok?: boolean;
  gemini_configured?: boolean;
  rate_limit?: {
    enabled: boolean;
    requests: number;
    window_seconds: number;
  };
  active_scenario: string | null;
  reference_date: string;
  counts: ScenarioCounts;
}

export interface FacilityOut {
  id: string;
  name: string;
  facility_type: string;
  region: string;
  latitude: number;
  longitude: number;
  storage_capacity: number;
  cold_chain_capable: boolean;
  total_stock_units: number;
  batch_count: number;
  capacity_utilization_pct: number;
}

export interface MedicineOut {
  id: string;
  name: string;
  category: string;
  criticality_tier: number;
  criticality_weight: number;
  unit_cost: number;
  unit_volume: number;
  cold_chain_required: boolean;
  shelf_life_days: number;
  supplier_lead_time_days: number;
  total_network_stock: number;
  near_expiry_stock: number;
}

export interface ScenarioOut {
  name: string;
  display_name: string;
  description: string;
  seed: number;
  reference_date: string;
  vehicle_default_capacity: number;
  expected_facilities: number;
  expected_medicines: number;
  is_active: boolean;
  loaded_at: string | null;
}

export interface ScenarioLoadResponse {
  status: string;
  scenario: string;
  seed: number;
  reference_date: string;
  counts: ScenarioCounts;
}

export interface StockoutRiskOut {
  facility_id: string;
  facility_name: string;
  facility_type: string;
  medicine_id: string;
  medicine_name: string;
  category: string;
  criticality_tier: number;
  criticality_weight: number;
  cold_chain_required: boolean;
  supplier_lead_time_days: number;
  current_stock: number;
  incoming_stock_30d: number;
  forecast_method: string;
  avg_daily_forecast: number;
  forecast_30d_total: number;
  days_of_cover_expected: number;
  days_of_cover_optimistic: number;
  days_of_cover_pessimistic: number;
  predicted_stockout_date: string | null;
  stockout_date_earliest: string | null;
  stockout_date_latest: string | null;
  units_short_30d: number;
  risk_score: number;
  risk_level: "Critical" | "High" | "Medium" | "Low";
  transfer_recommended_over_procure: boolean;
}

export interface ExpiryRiskOut {
  batch_id: string;
  facility_id: string;
  facility_name: string;
  medicine_id: string;
  medicine_name: string;
  category: string;
  criticality_tier: number;
  unit_cost: number;
  quantity: number;
  expiry_date: string;
  days_to_expiry: number;
  expected_consumed_before_expiry: number;
  projected_wastage_units: number;
  value_at_risk: number;
  classification: "Safe" | "Watch" | "At-Risk" | "Will-Expire";
  recommended_action: string;
}

export interface HistoryPointOut {
  date: string;
  quantity: number;
}

export interface ForecastPointOut {
  date: string;
  day_index: number;
  mean: number;
  lower_80: number;
  upper_80: number;
}

export interface DepletionPointOut {
  date: string;
  day_index: number;
  opening_stock: number;
  incoming_units: number;
  expired_units: number;
  demand_expected: number;
  closing_stock_expected: number;
  closing_stock_optimistic: number;
  closing_stock_pessimistic: number;
  shortage_units: number;
}

export interface StockoutRiskDetailOut {
  risk: StockoutRiskOut;
  forecast_method: string;
  residual_std: number;
  history_30d: HistoryPointOut[];
  forecast_series: ForecastPointOut[];
  depletion_curve: DepletionPointOut[];
  batches: ExpiryRiskOut[];
}

export interface NetworkSummaryOut {
  active_scenario: string | null;
  reference_date: string;
  total_facilities: number;
  total_medicines: number;
  total_stock_units: number;
  total_stock_value: number;
  critical_stockouts: number;
  high_risk_stockouts: number;
  medium_risk_stockouts: number;
  low_risk_pairs: number;
  total_units_short_30d: number;
  units_at_risk: number;
  value_of_expiring_stock: number;
  expiring_batches_count: number;
  will_expire_batches_count: number;
  at_risk_batches_count: number;
  watch_batches_count: number;
  top_critical_risks: StockoutRiskOut[];
  top_expiry_risks: ExpiryRiskOut[];
}

export interface BatchAllocationOut {
  batch_id: string;
  quantity: number;
  expiry_date: string;
  days_to_expiry: number;
}

export interface DecisionAlternativeOut {
  option: string;
  feasible: boolean;
  estimated_cost: number;
  lead_time_days: number;
  selected: boolean;
  reason: string;
}

export interface ProposalReasoningOut {
  selected_option: string;
  summary: string;
  alternatives_considered: DecisionAlternativeOut[];
  constraints_checked: string[];
  donor_safety_stock: number;
  donor_stock_after_transfer: number;
  route_type: string;
  notes: string | null;
}

export interface TransferProposalOut {
  id: string;
  from_facility_id: string;
  from_facility_name: string;
  to_facility_id: string;
  to_facility_name: string;
  medicine_id: string;
  medicine_name: string;
  criticality_tier: number;
  cold_chain_required: boolean;
  batches: BatchAllocationOut[];
  quantity: number;
  transit_time_hours: number;
  cost: number;
  expected_stockout_avoided_days: number;
  expected_stockout_avoided_units: number;
  expiry_waste_avoided: number;
  expiry_value_avoided: number;
  hop_group_id: string | null;
  hop_sequence: number;
  status: "Pending" | "Approved" | "Rejected" | "Modified";
  created_at: string;
  updated_at: string;
  reasoning: ProposalReasoningOut;
}

export interface InfeasibleShortageOut {
  facility_id: string;
  facility_name: string;
  medicine_id: string;
  medicine_name: string;
  criticality_tier: number;
  shortage_units_needed: number;
  units_covered_by_transfer: number;
  unmet_units: number;
  days_of_cover: number;
  blocking_reasons: string[];
  fallback_decision: string;
  alternatives_considered: DecisionAlternativeOut[];
}

export interface ProposalSummaryOut {
  total_proposals: number;
  pending_count: number;
  approved_count: number;
  rejected_count: number;
  modified_count: number;
  total_units_proposed: number;
  total_transport_cost: number;
  total_expiry_waste_avoided: number;
  total_expiry_value_avoided: number;
  infeasible_shortages_count: number;
}

export interface ProposalPlanOut {
  proposals: TransferProposalOut[];
  infeasible_cases: InfeasibleShortageOut[];
  summary: ProposalSummaryOut;
}

export interface ProcurementRecommendationOut {
  id: string;
  facility_id: string;
  facility_name: string;
  medicine_id: string;
  medicine_name: string;
  criticality_tier: number;
  supplier_lead_time_days: number;
  unit_cost: number;
  current_stock: number;
  incoming_orders_qty: number;
  planned_transfer_in_qty: number;
  planned_transfer_out_qty: number;
  effective_inventory: number;
  reorder_point: number;
  safety_stock: number;
  service_level: number;
  recommended_order_date: string;
  recommended_qty: number;
  estimated_cost: number;
  urgency: "Critical" | "High" | "Medium" | "Low";
  reason: string;
}

export interface ProcurementSummaryOut {
  total_recommendations: number;
  critical_count: number;
  high_count: number;
  total_units_to_order: number;
  total_estimated_cost: number;
  units_offset_by_transfers: number;
  units_offset_by_incoming_orders: number;
}

export interface ProcurementPlanOut {
  recommendations: ProcurementRecommendationOut[];
  summary: ProcurementSummaryOut;
}

export interface AuditLogOut {
  id: number;
  timestamp: string;
  actor: string;
  action: string;
  entity_type: string;
  entity_id: string;
  previous_status: string | null;
  new_status: string | null;
  details: Record<string, unknown>;
}

export interface ExplanationOut {
  headline: string;
  root_causes: string[];
  affected_facilities: string[];
  recommended_action: string;
  risk_if_ignored: string;
  confidence_note: string;
  source: string;
  guardrail_triggered: boolean;
  fallback_reason: string | null;
  cached: boolean;
  evidence_packet: Record<string, unknown>;
}

export interface AskResponseOut {
  question: string;
  answer: string;
  applied_filter: Record<string, unknown>;
  matched_count: number;
  results: Array<Record<string, unknown>>;
  source: string;
  guardrail_triggered: boolean;
  fallback_reason: string | null;
}

export interface SimulateRequest {
  demand_multiplier: number;
  category_multipliers: Record<string, number>;
  facility_multipliers: Record<string, number>;
  supplier_delay_days: number;
  outage_facility_ids: string[];
  expiry_shift_days: number;
}

export interface SimulationSummaryMetrics {
  critical_stockouts: number;
  high_risk_stockouts: number;
  total_units_short_30d: number;
  units_at_risk: number;
  value_of_expiring_stock: number;
  proposals_count: number;
  total_transfer_units: number;
  transfer_cost: number;
  expiry_waste_avoided: number;
  infeasible_shortages_count: number;
  procurement_orders_count: number;
  procurement_units: number;
  procurement_cost: number;
}

export interface RiskDiffItemOut {
  facility_id: string;
  facility_name: string;
  medicine_id: string;
  medicine_name: string;
  before_days_of_cover: number;
  after_days_of_cover: number;
  before_risk_level: "Critical" | "High" | "Medium" | "Low";
  after_risk_level: "Critical" | "High" | "Medium" | "Low";
  before_score: number;
  after_score: number;
  score_delta: number;
}

export interface SimulatedProposalSummaryOut {
  from_facility_id: string;
  from_facility_name: string;
  to_facility_id: string;
  to_facility_name: string;
  medicine_id: string;
  medicine_name: string;
  quantity: number;
  transit_time_hours: number;
  cost: number;
  expiry_waste_avoided: number;
  expected_stockout_avoided_days: number;
}

export interface SimulationResultOut {
  scenario_name: string;
  overrides_applied: Record<string, unknown>;
  baseline_summary: SimulationSummaryMetrics;
  simulated_summary: SimulationSummaryMetrics;
  deltas: Record<string, number>;
  risk_changes: RiskDiffItemOut[];
  simulated_proposals: SimulatedProposalSummaryOut[];
  simulated_infeasible_cases: InfeasibleShortageOut[];
}

export interface BacktestModeMetricsOut {
  stockout_days: number;
  units_unmet: number;
  expired_units: number;
  expired_value: number;
  orders_placed: number;
  transfers_executed: number;
}

export interface BacktestImprovementsOut {
  stockout_days_prevented: number;
  stockout_days_reduction_pct: number;
  units_unmet_prevented: number;
  units_unmet_reduction_pct: number;
  expired_units_avoided: number;
  expired_units_reduction_pct: number;
  expired_value_saved: number;
  expired_value_reduction_pct: number;
}

export interface BacktestDayPointOut {
  day_index: number;
  date: string;
  baseline_cumulative_unmet: number;
  medisync_cumulative_unmet: number;
  baseline_cumulative_expired_value: number;
  medisync_cumulative_expired_value: number;
  baseline_stockouts_today: number;
  medisync_stockouts_today: number;
}

export interface BacktestResultOut {
  is_simulated: boolean;
  disclaimer: string;
  scenario_name: string;
  window_start_date: string;
  window_end_date: string;
  days_replayed: number;
  baseline: BacktestModeMetricsOut;
  medisync: BacktestModeMetricsOut;
  improvements: BacktestImprovementsOut;
  daily_series: BacktestDayPointOut[];
  cached: boolean;
}

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function requestJson<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(init?.headers ?? {}) },
    ...init,
  });

  if (!response.ok) {
    let detail = `Request failed (${response.status})`;
    try {
      const errBody = await response.json();
      if (errBody && typeof errBody.detail === "string") {
        detail = errBody.detail;
      } else if (errBody?.error && typeof errBody.error.message === "string") {
        detail = errBody.error.message;
      }
    } catch {
      // keep generic error detail
    }
    throw new ApiError(response.status, detail);
  }
  return (await response.json()) as T;
}

function buildQuery(params: Record<string, string | number | undefined | null>): string {
  const sp = new URLSearchParams();
  for (const [key, val] of Object.entries(params)) {
    if (val !== undefined && val !== null && val !== "") {
      sp.set(key, String(val));
    }
  }
  const qs = sp.toString();
  return qs ? `?${qs}` : "";
}

export const api = {
  getHealth: () => requestJson<HealthOut>("/api/health"),
  getFacilities: () => requestJson<FacilityOut[]>("/api/facilities"),
  getMedicines: () => requestJson<MedicineOut[]>("/api/medicines"),
  getScenarios: () => requestJson<ScenarioOut[]>("/api/scenarios"),
  loadScenario: (name: string) =>
    requestJson<ScenarioLoadResponse>(`/api/scenarios/${encodeURIComponent(name)}/load`, {
      method: "POST",
    }),
  getSummary: () => requestJson<NetworkSummaryOut>("/api/summary"),
  getRisks: (filters?: { facility?: string; medicine?: string; level?: string }) =>
    requestJson<StockoutRiskOut[]>(
      `/api/risk${buildQuery({
        facility: filters?.facility,
        medicine: filters?.medicine,
        level: filters?.level,
      })}`
    ),
  getRiskDetail: (facility: string, medicine: string) =>
    requestJson<StockoutRiskDetailOut>(
      `/api/risk/${encodeURIComponent(facility)}/${encodeURIComponent(medicine)}`
    ),
  getExpiry: (filters?: { facility?: string; medicine?: string; classification?: string }) =>
    requestJson<ExpiryRiskOut[]>(
      `/api/expiry${buildQuery({
        facility: filters?.facility,
        medicine: filters?.medicine,
        classification: filters?.classification,
      })}`
    ),
  getProposals: (filters?: { status?: string; facility?: string; medicine?: string }) =>
    requestJson<ProposalPlanOut>(
      `/api/proposals${buildQuery({
        status: filters?.status,
        facility: filters?.facility,
        medicine: filters?.medicine,
      })}`
    ),
  regenerateProposals: () =>
    requestJson<ProposalPlanOut>("/api/proposals/generate", { method: "POST" }),
  approveProposal: (id: string, actor = "Authorized Ops Officer", reason?: string) =>
    requestJson<TransferProposalOut>(`/api/proposals/${encodeURIComponent(id)}/approve`, {
      method: "POST",
      body: JSON.stringify({ actor, reason }),
    }),
  rejectProposal: (id: string, actor = "Authorized Ops Officer", reason?: string) =>
    requestJson<TransferProposalOut>(`/api/proposals/${encodeURIComponent(id)}/reject`, {
      method: "POST",
      body: JSON.stringify({ actor, reason }),
    }),
  modifyProposal: (
    id: string,
    quantity: number,
    actor = "Authorized Ops Officer",
    reason?: string
  ) =>
    requestJson<TransferProposalOut>(`/api/proposals/${encodeURIComponent(id)}/modify`, {
      method: "POST",
      body: JSON.stringify({ quantity, actor, reason }),
    }),
  getProcurement: () => requestJson<ProcurementPlanOut>("/api/procurement"),
  getAudit: (limit = 100) => requestJson<AuditLogOut[]>(`/api/audit?limit=${limit}`),
  explainRisk: (facility: string, medicine: string) =>
    requestJson<ExplanationOut>(
      `/api/explain/risk/${encodeURIComponent(facility)}/${encodeURIComponent(medicine)}`
    ),
  explainProposal: (id: string) =>
    requestJson<ExplanationOut>(`/api/explain/proposal/${encodeURIComponent(id)}`),
  ask: (question: string) =>
    requestJson<AskResponseOut>("/api/ask", {
      method: "POST",
      body: JSON.stringify({ question }),
    }),
  simulate: (payload: SimulateRequest) =>
    requestJson<SimulationResultOut>("/api/simulate", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  getBacktest: () => requestJson<BacktestResultOut>("/api/backtest"),
  getProposalPdfUrl: (id: string) =>
    `/api/proposals/${encodeURIComponent(id)}/pdf`,
};
