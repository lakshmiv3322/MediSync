import {
  AlertOctagon,
  ArrowRight,
  Clock,
  IndianRupee,
  PackageCheck,
  ShieldAlert,
} from "lucide-react";
import type {
  FacilityOut,
  NetworkSummaryOut,
  ProposalPlanOut,
  StockoutRiskOut,
} from "../lib/api";
import { NetworkMap } from "../components/NetworkMap";
import { ExpiryBadge, RiskBadge } from "../components/RiskBadge";
import { KpiCard } from "../components/StateFeedback";

export function CommandCenterPage({
  summary,
  facilities,
  risks,
  proposalPlan,
  onInspectRisk,
  onNavigate,
}: {
  summary: NetworkSummaryOut;
  facilities: FacilityOut[];
  risks: StockoutRiskOut[];
  proposalPlan: ProposalPlanOut;
  onInspectRisk: (facilityId: string, medicineId: string) => void;
  onNavigate: (tab: "risk" | "expiry" | "redistribution", facilityFilter?: string) => void;
}) {
  return (
    <div className="space-y-6">
      <section aria-label="Key performance indicators" className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-5">
        <KpiCard
          label="Critical Stockouts"
          value={summary.critical_stockouts}
          subtext={`${summary.high_risk_stockouts} high risk · ${summary.total_units_short_30d.toLocaleString()} units short (30d)`}
          tone={summary.critical_stockouts > 0 ? "critical" : "positive"}
          icon={<AlertOctagon className="h-5 w-5 text-red-600" aria-hidden="true" />}
        />
        <KpiCard
          label="Units at Expiry Risk"
          value={summary.units_at_risk.toLocaleString()}
          subtext={`${summary.expiring_batches_count} expiring batches (${summary.watch_batches_count} watch)`}
          tone={summary.units_at_risk > 0 ? "warning" : "positive"}
          icon={<ShieldAlert className="h-5 w-5 text-amber-600" aria-hidden="true" />}
        />
        <KpiCard
          label="Expiring Value"
          value={`₹${summary.value_of_expiring_stock.toLocaleString()}`}
          subtext={`Out of ₹${summary.total_stock_value.toLocaleString()} total stock`}
          tone={summary.value_of_expiring_stock > 0 ? "warning" : "positive"}
          icon={<IndianRupee className="h-5 w-5 text-amber-600" aria-hidden="true" />}
        />
        <KpiCard
          label="Pending Proposals"
          value={proposalPlan.summary.pending_count + proposalPlan.summary.modified_count}
          subtext={`${proposalPlan.summary.total_units_proposed.toLocaleString()} units planned · ${proposalPlan.summary.approved_count} approved`}
          tone="info"
          icon={<Clock className="h-5 w-5 text-sky-600" aria-hidden="true" />}
        />
        <KpiCard
          label="Estimated Savings"
          value={`₹${proposalPlan.summary.total_expiry_value_avoided.toLocaleString()}`}
          subtext={`${proposalPlan.summary.total_expiry_waste_avoided.toLocaleString()} expiry units rescued (cost ₹${proposalPlan.summary.total_transport_cost.toLocaleString()})`}
          tone="positive"
          icon={<PackageCheck className="h-5 w-5 text-emerald-600" aria-hidden="true" />}
        />
      </section>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
        <div className="lg:col-span-7">
          <NetworkMap
            facilities={facilities}
            risks={risks}
            proposals={proposalPlan.proposals}
            onSelectFacility={(fid) => onNavigate("risk", fid)}
          />
        </div>

        <section
          aria-labelledby="top-risks-heading"
          className="flex flex-col rounded-xl border border-slate-200 bg-white shadow-sm lg:col-span-5"
        >
          <div className="flex items-center justify-between border-b border-slate-200 px-4 py-3">
            <div>
              <h2 id="top-risks-heading" className="text-sm font-semibold text-slate-900">
                Top Risks Today
              </h2>
              <p className="text-xs text-slate-600">
                Select any row to open forecast bounds, depletion curve &amp; AI briefing.
              </p>
            </div>
            <button
              type="button"
              onClick={() => onNavigate("risk")}
              className="inline-flex min-h-[32px] items-center gap-1 text-xs font-semibold text-sky-700 hover:underline"
            >
              All risks <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          </div>

          <ul className="divide-y divide-slate-100">
            {summary.top_critical_risks.map((item) => (
              <li key={`${item.facility_id}-${item.medicine_id}`}>
                <button
                  type="button"
                  onClick={() => onInspectRisk(item.facility_id, item.medicine_id)}
                  className="flex w-full items-center justify-between gap-3 px-4 py-3 text-left transition hover:bg-slate-50"
                >
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="truncate text-sm font-semibold text-slate-900">
                        {item.medicine_name}
                      </span>
                      <RiskBadge level={item.risk_level} />
                    </div>
                    <p className="mt-0.5 truncate text-xs text-slate-600">
                      {item.facility_name} · Stock: {item.current_stock} units · Lead:{" "}
                      {item.supplier_lead_time_days}d
                    </p>
                  </div>
                  <div className="shrink-0 text-right">
                    <p className="text-sm font-bold text-red-700">
                      {item.days_of_cover_expected}d left
                    </p>
                    <p className="text-[11px] text-slate-500">
                      Score {item.risk_score}
                    </p>
                  </div>
                </button>
              </li>
            ))}
          </ul>
        </section>
      </div>

      <section
        aria-labelledby="top-expiry-heading"
        className="rounded-xl border border-slate-200 bg-white shadow-sm"
      >
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 px-4 py-3">
          <div>
            <h2 id="top-expiry-heading" className="text-sm font-semibold text-slate-900">
              Near-Expiry Batches Requiring Action
            </h2>
            <p className="text-xs text-slate-600">
              FEFO wastage projection against forecasted facility demand.
            </p>
          </div>
          <div className="flex items-center gap-3">
            <button
              type="button"
              onClick={() => onNavigate("expiry")}
              className="inline-flex min-h-[32px] items-center gap-1 text-xs font-semibold text-sky-700 hover:underline"
            >
              Expiry intelligence <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
            <button
              type="button"
              onClick={() => onNavigate("redistribution")}
              className="inline-flex min-h-[32px] items-center gap-1 rounded-lg bg-sky-600 px-3 py-1 text-xs font-semibold text-white hover:bg-sky-700"
            >
              Review {proposalPlan.summary.pending_count} proposals
            </button>
          </div>
        </div>
        {summary.top_expiry_risks.length === 0 ? (
          <p className="p-4 text-sm text-slate-600">
            No batches are currently projected to expire unused.
          </p>
        ) : (
          <div className="grid grid-cols-1 gap-3 p-4 md:grid-cols-2 xl:grid-cols-3">
            {summary.top_expiry_risks.map((b) => (
              <div
                key={b.batch_id}
                className="flex items-start justify-between gap-3 rounded-lg border border-slate-200 bg-slate-50/70 p-3"
              >
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-mono text-xs font-semibold text-slate-800">
                      {b.batch_id}
                    </span>
                    <ExpiryBadge classification={b.classification} />
                  </div>
                  <p className="mt-1 truncate text-sm font-semibold text-slate-900">
                    {b.medicine_name}
                  </p>
                  <p className="truncate text-xs text-slate-600">
                    {b.facility_name} · {b.days_to_expiry}d left
                  </p>
                </div>
                <div className="shrink-0 text-right">
                  <p className="text-sm font-bold text-amber-800">
                    ₹{b.value_at_risk.toLocaleString()}
                  </p>
                  <p className="text-[11px] text-slate-600">
                    {b.projected_wastage_units} units wasted
                  </p>
                  <span className="mt-1 inline-block rounded bg-white px-2 py-0.5 text-[11px] font-medium text-slate-700 border border-slate-200">
                    {b.recommended_action}
                  </span>
                </div>
              </div>
            ))}
          </div>
        )}
      </section>
    </div>
  );
}
