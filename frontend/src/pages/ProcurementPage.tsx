import { useState } from "react";
import { Calendar, IndianRupee, PackagePlus, Repeat } from "lucide-react";
import type { ProcurementPlanOut } from "../lib/api";
import { RiskBadge, TierBadge } from "../components/RiskBadge";
import { EmptyState, KpiCard } from "../components/StateFeedback";

export function ProcurementPage({ plan }: { plan: ProcurementPlanOut }) {
  const [urgencyFilter, setUrgencyFilter] = useState<string>("All");

  const filtered = plan.recommendations.filter(
    (r) => urgencyFilter === "All" || r.urgency === urgencyFilter
  );

  return (
    <div className="space-y-6">
      <section className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <KpiCard
          label="Purchase Orders Needed"
          value={plan.summary.total_recommendations}
          subtext={`${plan.summary.critical_count} critical · ${plan.summary.high_count} high urgency`}
          tone={plan.summary.critical_count > 0 ? "critical" : "info"}
          icon={<PackagePlus className="h-5 w-5 text-sky-600" aria-hidden="true" />}
        />
        <KpiCard
          label="Total Units to Order"
          value={plan.summary.total_units_to_order.toLocaleString()}
          subtext="Net of incoming & proposed transfers"
          tone="info"
          icon={<Calendar className="h-5 w-5 text-sky-600" aria-hidden="true" />}
        />
        <KpiCard
          label="Estimated Spend"
          value={`₹${plan.summary.total_estimated_cost.toLocaleString()}`}
          subtext="30-day target replenishment cost"
          tone="neutral"
          icon={<IndianRupee className="h-5 w-5 text-slate-600" aria-hidden="true" />}
        />
        <KpiCard
          label="Offset by Transfers"
          value={plan.summary.units_offset_by_transfers.toLocaleString()}
          subtext={`+${plan.summary.units_offset_by_incoming_orders} units already in transit`}
          tone="positive"
          icon={<Repeat className="h-5 w-5 text-emerald-600" aria-hidden="true" />}
        />
      </section>

      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
        <div>
          <h2 className="text-sm font-semibold text-slate-900">
            Reorder-Point Procurement Schedule (Zero Double Counting)
          </h2>
          <p className="text-xs text-slate-600">
            ROP = Mean Demand × Lead Time + Safety Stock (99% / 95% / 90% tier service level).
          </p>
        </div>
        <div className="flex items-center gap-2">
          <label htmlFor="proc-urgency" className="text-xs font-semibold text-slate-700">
            Urgency
          </label>
          <select
            id="proc-urgency"
            value={urgencyFilter}
            onChange={(e) => setUrgencyFilter(e.target.value)}
            className="min-h-[36px] rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm text-slate-900"
          >
            <option value="All">All ({plan.recommendations.length})</option>
            <option value="Critical">Critical</option>
            <option value="High">High</option>
            <option value="Medium">Medium</option>
            <option value="Low">Low</option>
          </select>
        </div>
      </div>

      {filtered.length === 0 ? (
        <EmptyState
          title="No procurement orders required"
          description="All matching facility-medicine positions sit comfortably above reorder point."
        />
      ) : (
        <div
          tabIndex={0}
          role="region"
          aria-labelledby="proc-table-caption"
          className="overflow-x-auto rounded-xl border border-slate-200 bg-white shadow-sm"
        >
          <table className="min-w-[980px] w-full border-collapse text-left text-sm">
            <caption id="proc-table-caption" className="px-4 py-3 text-left text-xs font-medium text-slate-600">
              Recommended supplier orders net of incoming shipments and planned transfers ({filtered.length} rows).
            </caption>
            <thead className="border-y border-slate-200 bg-slate-50 text-xs font-semibold uppercase tracking-wide text-slate-700">
              <tr>
                <th scope="col" className="px-4 py-2.5">Facility &amp; Medicine</th>
                <th scope="col" className="px-4 py-2.5">Net Inventory Position</th>
                <th scope="col" className="px-4 py-2.5">ROP &amp; Safety</th>
                <th scope="col" className="px-4 py-2.5">Order-By Date</th>
                <th scope="col" className="px-4 py-2.5">Order Qty &amp; Cost</th>
                <th scope="col" className="px-4 py-2.5">Urgency</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {filtered.map((r) => (
                <tr key={r.id} className="hover:bg-slate-50">
                  <td className="px-4 py-3">
                    <div className="font-semibold text-slate-900">{r.medicine_name}</div>
                    <div className="text-xs text-slate-600">{r.facility_name}</div>
                    <div className="mt-1">
                      <TierBadge tier={r.criticality_tier} />
                    </div>
                  </td>
                  <td className="px-4 py-3 text-xs tabular-nums">
                    <div className="font-bold text-slate-900">
                      Effective: {r.effective_inventory} units
                    </div>
                    <div className="mt-0.5 text-slate-600">
                      On-hand {r.current_stock}
                      {r.incoming_orders_qty > 0 ? ` + ${r.incoming_orders_qty} in` : ""}
                      {r.planned_transfer_in_qty > 0 ? ` + ${r.planned_transfer_in_qty} trf-in` : ""}
                      {r.planned_transfer_out_qty > 0 ? ` - ${r.planned_transfer_out_qty} trf-out` : ""}
                    </div>
                  </td>
                  <td className="px-4 py-3 text-xs tabular-nums text-slate-700">
                    <div>ROP: <strong>{r.reorder_point}</strong></div>
                    <div>
                      Safety: {r.safety_stock} ({Math.round(r.service_level * 100)}% SL · {r.supplier_lead_time_days}d LT)
                    </div>
                  </td>
                  <td className="px-4 py-3 font-mono text-xs font-semibold text-slate-900">
                    {r.recommended_order_date}
                  </td>
                  <td className="px-4 py-3 tabular-nums">
                    <div className="font-bold text-slate-900">{r.recommended_qty} units</div>
                    <div className="text-xs text-slate-600">₹{r.estimated_cost.toLocaleString()}</div>
                  </td>
                  <td className="px-4 py-3">
                    <RiskBadge level={r.urgency} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
