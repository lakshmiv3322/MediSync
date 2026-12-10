import { useMemo, useState } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import type { ExpiryRiskOut, FacilityOut } from "../lib/api";
import { ExpiryBadge } from "../components/RiskBadge";
import { EmptyState } from "../components/StateFeedback";

export function ExpiryIntelligencePage({
  expiries,
  facilities,
}: {
  expiries: ExpiryRiskOut[];
  facilities: FacilityOut[];
}) {
  const [classFilter, setClassFilter] = useState<string>("All");
  const [facilityFilter, setFacilityFilter] = useState<string>("");

  const filtered = useMemo(() => {
    return expiries.filter((e) => {
      if (classFilter !== "All" && e.classification !== classFilter) return false;
      if (facilityFilter && e.facility_id !== facilityFilter) return false;
      return true;
    });
  }, [expiries, classFilter, facilityFilter]);

  const valueAtRiskChartData = useMemo(() => {
    const byMed = new Map<string, { name: string; valueAtRisk: number; wastedUnits: number }>();
    for (const e of expiries) {
      if (e.value_at_risk <= 0) continue;
      const cur = byMed.get(e.medicine_id) ?? {
        name: e.medicine_name,
        valueAtRisk: 0,
        wastedUnits: 0,
      };
      cur.valueAtRisk = Number((cur.valueAtRisk + e.value_at_risk).toFixed(2));
      cur.wastedUnits = Number((cur.wastedUnits + e.projected_wastage_units).toFixed(2));
      byMed.set(e.medicine_id, cur);
    }
    return Array.from(byMed.values()).sort((a, b) => b.valueAtRisk - a.valueAtRisk);
  }, [expiries]);

  return (
    <div className="space-y-6">
      <section className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-sm font-semibold text-slate-900">
              Projected Expiry Value at Risk by Medicine (INR)
            </h2>
            <p className="text-xs text-slate-600">
              Computed via FEFO batch simulation against forecasted consumption.
            </p>
          </div>
          <span className="text-xs font-semibold text-amber-800">
            Total at risk: ₹
            {valueAtRiskChartData.reduce((s, d) => s + d.valueAtRisk, 0).toLocaleString()}
          </span>
        </div>

        {valueAtRiskChartData.length === 0 ? (
          <p className="py-8 text-center text-sm text-slate-500">
            Zero expiry wastage projected across all current batches.
          </p>
        ) : (
          <div className="h-60 w-full">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={valueAtRiskChartData}>
                <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                <XAxis dataKey="name" tick={{ fontSize: 11 }} />
                <YAxis tick={{ fontSize: 11 }} />
                <Tooltip />
                <Bar dataKey="valueAtRisk" fill="#d97706" radius={[4, 4, 0, 0]} name="Value at Risk (INR)" />
              </BarChart>
            </ResponsiveContainer>
          </div>
        )}
      </section>

      <div className="flex flex-wrap items-end gap-3 rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
        <div>
          <label htmlFor="exp-class-select" className="block text-xs font-semibold text-slate-700">
            Expiry status
          </label>
          <select
            id="exp-class-select"
            value={classFilter}
            onChange={(e) => setClassFilter(e.target.value)}
            className="mt-1 min-h-[38px] rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900"
          >
            <option value="All">All classifications</option>
            <option value="Will-Expire">Will-Expire</option>
            <option value="At-Risk">At-Risk</option>
            <option value="Watch">Watch</option>
            <option value="Safe">Safe</option>
          </select>
        </div>

        <div>
          <label htmlFor="exp-fac-select" className="block text-xs font-semibold text-slate-700">
            Facility
          </label>
          <select
            id="exp-fac-select"
            value={facilityFilter}
            onChange={(e) => setFacilityFilter(e.target.value)}
            className="mt-1 min-h-[38px] rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900"
          >
            <option value="">All facilities</option>
            {facilities.map((f) => (
              <option key={f.id} value={f.id}>
                {f.name} ({f.id})
              </option>
            ))}
          </select>
        </div>
      </div>

      {filtered.length === 0 ? (
        <EmptyState
          title="No matching batches"
          description="Adjust your expiry classification or facility filter."
        />
      ) : (
        <div
          tabIndex={0}
          role="region"
          aria-labelledby="expiry-table-caption"
          className="overflow-x-auto rounded-xl border border-slate-200 bg-white shadow-sm"
        >
          <table className="min-w-[920px] w-full border-collapse text-left text-sm">
            <caption id="expiry-table-caption" className="px-4 py-3 text-left text-xs font-medium text-slate-600">
              FEFO batch-level expiry timeline and recommended mitigation ({filtered.length} batches).
            </caption>
            <thead className="border-y border-slate-200 bg-slate-50 text-xs font-semibold uppercase tracking-wide text-slate-700">
              <tr>
                <th scope="col" className="px-4 py-2.5">Batch</th>
                <th scope="col" className="px-4 py-2.5">Facility &amp; Medicine</th>
                <th scope="col" className="px-4 py-2.5">Qty</th>
                <th scope="col" className="px-4 py-2.5">Expiry Timeline</th>
                <th scope="col" className="px-4 py-2.5">Consumed / Wasted</th>
                <th scope="col" className="px-4 py-2.5">Value at Risk</th>
                <th scope="col" className="px-4 py-2.5">Status &amp; Action</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {filtered.map((b) => {
                const timelinePct = Math.min(100, Math.max(4, Math.round((b.days_to_expiry / 180) * 100)));
                const barColor =
                  b.days_to_expiry <= 14
                    ? "bg-red-600"
                    : b.days_to_expiry <= 30
                    ? "bg-amber-500"
                    : b.days_to_expiry <= 60
                    ? "bg-sky-500"
                    : "bg-emerald-500";
                return (
                  <tr key={b.batch_id} className="hover:bg-slate-50">
                    <td className="px-4 py-3 font-mono text-xs font-semibold text-slate-800">
                      {b.batch_id}
                    </td>
                    <td className="px-4 py-3">
                      <div className="font-medium text-slate-900">{b.medicine_name}</div>
                      <div className="text-xs text-slate-600">{b.facility_name}</div>
                    </td>
                    <td className="px-4 py-3 tabular-nums font-medium text-slate-900">
                      {b.quantity}
                    </td>
                    <td className="px-4 py-3">
                      <div className="flex items-center justify-between text-xs tabular-nums">
                        <span className="font-semibold text-slate-900">{b.days_to_expiry}d</span>
                        <span className="text-slate-500">{b.expiry_date}</span>
                      </div>
                      <div className="mt-1 h-2 w-32 overflow-hidden rounded-full bg-slate-200">
                        <div className={`h-full ${barColor}`} style={{ width: `${timelinePct}%` }} />
                      </div>
                    </td>
                    <td className="px-4 py-3 text-xs tabular-nums">
                      <div className="text-slate-800">
                        Used: <strong>{b.expected_consumed_before_expiry}</strong>
                      </div>
                      <div className={b.projected_wastage_units > 0 ? "font-semibold text-red-700" : "text-slate-500"}>
                        Waste: {b.projected_wastage_units}
                      </div>
                    </td>
                    <td className="px-4 py-3 tabular-nums font-semibold text-slate-900">
                      {b.value_at_risk > 0 ? `₹${b.value_at_risk.toLocaleString()}` : "₹0"}
                    </td>
                    <td className="px-4 py-3">
                      <div className="flex flex-col items-start gap-1">
                        <ExpiryBadge classification={b.classification} />
                        <span className="rounded border border-slate-200 bg-slate-100 px-2 py-0.5 text-xs font-medium text-slate-700">
                          {b.recommended_action}
                        </span>
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
