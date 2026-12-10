import { useEffect, useState } from "react";
import {
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { Info, ShieldCheck, TrendingDown } from "lucide-react";
import { api, type BacktestResultOut } from "../lib/api";
import { ErrorState, KpiCard, LoadingState } from "../components/StateFeedback";

export function ImpactPage({ activeScenario }: { activeScenario: string }) {
  const [data, setData] = useState<BacktestResultOut | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    api
      .getBacktest()
      .then((res) => {
        if (!cancelled) setData(res);
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : "Failed to run 90-day backtest.");
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [activeScenario]);

  if (loading) {
    return <LoadingState label="Replaying 90-day historical backtest (Reactive Baseline vs MediSync)..." />;
  }
  if (error || !data) {
    return <ErrorState message={error ?? "Backtest data unavailable."} />;
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-3 rounded-xl border border-sky-200 bg-sky-50 p-4 text-sky-950">
        <div className="flex items-start gap-2.5">
          <Info className="mt-0.5 h-5 w-5 shrink-0 text-sky-700" aria-hidden="true" />
          <div>
            <p className="text-sm font-bold">
              Simulated 90-Day Historical Backtest ({data.window_start_date} to {data.window_end_date})
            </p>
            <p className="mt-0.5 text-xs text-sky-900">{data.disclaimer}</p>
          </div>
        </div>
        <span className="inline-flex items-center gap-1 rounded-full border border-sky-300 bg-white px-2.5 py-0.5 text-xs font-semibold text-sky-900">
          <ShieldCheck className="h-3.5 w-3.5 text-emerald-600" aria-hidden="true" />
          {data.cached ? "Cached Replay" : "Fresh Replay"}
        </span>
      </div>

      <section className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <KpiCard
          label="Stockout-Days Reduced"
          value={`${data.improvements.stockout_days_reduction_pct}%`}
          subtext={`Baseline: ${data.baseline.stockout_days} → MediSync: ${data.medisync.stockout_days} (${data.improvements.stockout_days_prevented} saved)`}
          tone="positive"
          icon={<TrendingDown className="h-5 w-5 text-emerald-600" aria-hidden="true" />}
        />
        <KpiCard
          label="Unmet Units Prevented"
          value={`${data.improvements.units_unmet_reduction_pct}%`}
          subtext={`Baseline: ${data.baseline.units_unmet.toLocaleString()} → MediSync: ${data.medisync.units_unmet.toLocaleString()}`}
          tone="positive"
          icon={<TrendingDown className="h-5 w-5 text-emerald-600" aria-hidden="true" />}
        />
        <KpiCard
          label="Expired Units Avoided"
          value={`${data.improvements.expired_units_reduction_pct}%`}
          subtext={`Baseline: ${data.baseline.expired_units.toLocaleString()} → MediSync: ${data.medisync.expired_units.toLocaleString()}`}
          tone="positive"
          icon={<TrendingDown className="h-5 w-5 text-emerald-600" aria-hidden="true" />}
        />
        <KpiCard
          label="Expiry Value Saved"
          value={`₹${data.improvements.expired_value_saved.toLocaleString()}`}
          subtext={`${data.improvements.expired_value_reduction_pct}% reduction vs reactive baseline`}
          tone="positive"
          icon={<TrendingDown className="h-5 w-5 text-emerald-600" aria-hidden="true" />}
        />
      </section>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <section className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
          <h2 className="text-sm font-semibold text-slate-900">
            Cumulative Unmet Demand Over 90 Simulated Days (Units)
          </h2>
          <p className="mb-3 text-xs text-slate-600">
            Mode A (Reactive threshold, no transfers) vs Mode B (MediSync predictive ROP + FEFO transfers).
          </p>
          <div className="h-64 w-full">
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={data.daily_series}>
                <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                <XAxis dataKey="date" tickFormatter={(d: string) => d.slice(5)} tick={{ fontSize: 11 }} />
                <YAxis tick={{ fontSize: 11 }} />
                <Tooltip />
                <Legend />
                <Line
                  type="monotone"
                  dataKey="baseline_cumulative_unmet"
                  stroke="#dc2626"
                  strokeWidth={2.5}
                  dot={false}
                  name="Mode A: Reactive Baseline"
                />
                <Line
                  type="monotone"
                  dataKey="medisync_cumulative_unmet"
                  stroke="#059669"
                  strokeWidth={2.5}
                  dot={false}
                  name="Mode B: MediSync"
                />
              </LineChart>
            </ResponsiveContainer>
          </div>
        </section>

        <section className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
          <h2 className="text-sm font-semibold text-slate-900">
            Cumulative Value Lost to Expiry Over 90 Simulated Days (INR)
          </h2>
          <p className="mb-3 text-xs text-slate-600">
            Proactive near-expiry redirection avoids wastage before expiration.
          </p>
          <div className="h-64 w-full">
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={data.daily_series}>
                <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                <XAxis dataKey="date" tickFormatter={(d: string) => d.slice(5)} tick={{ fontSize: 11 }} />
                <YAxis tick={{ fontSize: 11 }} />
                <Tooltip />
                <Legend />
                <Line
                  type="monotone"
                  dataKey="baseline_cumulative_expired_value"
                  stroke="#d97706"
                  strokeWidth={2.5}
                  dot={false}
                  name="Mode A: Reactive Expiry Loss"
                />
                <Line
                  type="monotone"
                  dataKey="medisync_cumulative_expired_value"
                  stroke="#0284c7"
                  strokeWidth={2.5}
                  dot={false}
                  name="Mode B: MediSync Expiry Loss"
                />
              </LineChart>
            </ResponsiveContainer>
          </div>
        </section>
      </div>

      <section className="overflow-x-auto rounded-xl border border-slate-200 bg-white shadow-sm">
        <table className="w-full border-collapse text-left text-sm">
          <caption className="px-4 py-3 text-left text-xs font-medium text-slate-600">
            90-day simulated replay comparison ({data.scenario_name}).
          </caption>
          <thead className="border-y border-slate-200 bg-slate-50 text-xs font-semibold uppercase text-slate-700">
            <tr>
              <th scope="col" className="px-4 py-2.5">Metric (Simulated 90 Days)</th>
              <th scope="col" className="px-4 py-2.5">Mode A: Reactive Baseline</th>
              <th scope="col" className="px-4 py-2.5">Mode B: MediSync</th>
              <th scope="col" className="px-4 py-2.5">Improvement</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100 text-sm">
            <tr>
              <td className="px-4 py-2.5 font-medium text-slate-900">Stockout-Days (Facility × Day)</td>
              <td className="px-4 py-2.5 tabular-nums text-red-700">{data.baseline.stockout_days.toLocaleString()}</td>
              <td className="px-4 py-2.5 tabular-nums font-bold text-emerald-700">{data.medisync.stockout_days.toLocaleString()}</td>
              <td className="px-4 py-2.5 font-semibold text-emerald-800">{data.improvements.stockout_days_reduction_pct}% fewer</td>
            </tr>
            <tr>
              <td className="px-4 py-2.5 font-medium text-slate-900">Unmet Demand Units</td>
              <td className="px-4 py-2.5 tabular-nums text-red-700">{data.baseline.units_unmet.toLocaleString()}</td>
              <td className="px-4 py-2.5 tabular-nums font-bold text-emerald-700">{data.medisync.units_unmet.toLocaleString()}</td>
              <td className="px-4 py-2.5 font-semibold text-emerald-800">{data.improvements.units_unmet_reduction_pct}% prevented</td>
            </tr>
            <tr>
              <td className="px-4 py-2.5 font-medium text-slate-900">Expired Units Wasted</td>
              <td className="px-4 py-2.5 tabular-nums text-amber-800">{data.baseline.expired_units.toLocaleString()}</td>
              <td className="px-4 py-2.5 tabular-nums font-bold text-sky-800">{data.medisync.expired_units.toLocaleString()}</td>
              <td className="px-4 py-2.5 font-semibold text-emerald-800">{data.improvements.expired_units_reduction_pct}% avoided</td>
            </tr>
            <tr>
              <td className="px-4 py-2.5 font-medium text-slate-900">Expired Stock Value (INR)</td>
              <td className="px-4 py-2.5 tabular-nums text-amber-800">₹{data.baseline.expired_value.toLocaleString()}</td>
              <td className="px-4 py-2.5 tabular-nums font-bold text-sky-800">₹{data.medisync.expired_value.toLocaleString()}</td>
              <td className="px-4 py-2.5 font-semibold text-emerald-800">₹{data.improvements.expired_value_saved.toLocaleString()} saved ({data.improvements.expired_value_reduction_pct}%)</td>
            </tr>
            <tr>
              <td className="px-4 py-2.5 font-medium text-slate-900">Transfers &amp; Supplier Orders</td>
              <td className="px-4 py-2.5 tabular-nums text-slate-700">{data.baseline.transfers_executed} transfers · {data.baseline.orders_placed} orders</td>
              <td className="px-4 py-2.5 tabular-nums text-slate-900">{data.medisync.transfers_executed} transfers · {data.medisync.orders_placed} orders</td>
              <td className="px-4 py-2.5 text-xs text-slate-600">Proactive FEFO balancing</td>
            </tr>
          </tbody>
        </table>
      </section>
    </div>
  );
}
