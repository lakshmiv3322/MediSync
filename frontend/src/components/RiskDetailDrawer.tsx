import { useEffect, useRef, useState } from "react";
import {
  Area,
  CartesianGrid,
  ComposedChart,
  Line,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { Bot, ShieldCheck, Sparkles, X } from "lucide-react";
import {
  api,
  type ExplanationOut,
  type StockoutRiskDetailOut,
} from "../lib/api";
import { RiskBadge, TierBadge } from "./RiskBadge";
import { ErrorState, LoadingState } from "./StateFeedback";

export function RiskDetailDrawer({
  target,
  onClose,
}: {
  target: { facilityId: string; medicineId: string } | null;
  onClose: () => void;
}) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const [detail, setDetail] = useState<StockoutRiskDetailOut | null>(null);
  const [explanation, setExplanation] = useState<ExplanationOut | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Sync native <dialog> modal open/close state cleanly
  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;

    if (target) {
      if (!dialog.open) {
        dialog.showModal();
      }
    } else if (dialog.open) {
      dialog.close();
    }
  }, [target]);

  // Progressive enhancement fallback for light-dismiss when closedBy is unsupported
  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    if ("closedBy" in HTMLDialogElement.prototype) return;

    const handleClick = (event: MouseEvent) => {
      if (event.target !== dialog) return;
      const rect = dialog.getBoundingClientRect();
      const inside =
        rect.top <= event.clientY &&
        event.clientY <= rect.top + rect.height &&
        rect.left <= event.clientX &&
        event.clientX <= rect.left + rect.width;
      if (!inside) {
        dialog.close();
      }
    };
    dialog.addEventListener("click", handleClick);
    return () => dialog.removeEventListener("click", handleClick);
  }, []);

  // Load risk curve and grounded AI explanation when target changes
  useEffect(() => {
    if (!target) {
      setDetail(null);
      setExplanation(null);
      setError(null);
      return;
    }

    let cancelled = false;
    setLoading(true);
    setError(null);

    Promise.all([
      api.getRiskDetail(target.facilityId, target.medicineId),
      api.explainRisk(target.facilityId, target.medicineId),
    ])
      .then(([det, exp]) => {
        if (!cancelled) {
          setDetail(det);
          setExplanation(exp);
        }
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : "Failed to load risk details.");
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [target]);

  const forecastChartData = detail
    ? [
        ...detail.history_30d.slice(-14).map((h) => ({
          date: h.date.slice(5),
          historical: h.quantity,
          forecastMean: null as number | null,
          bandBase: null as number | null,
          bandSpan: null as number | null,
        })),
        ...detail.forecast_series.map((f) => ({
          date: f.date.slice(5),
          historical: null as number | null,
          forecastMean: f.mean,
          bandBase: f.lower_80,
          bandSpan: Number(Math.max(0, f.upper_80 - f.lower_80).toFixed(3)),
        })),
      ]
    : [];

  const depletionChartData = detail
    ? detail.depletion_curve.map((d) => ({
        date: d.date.slice(5),
        expected: d.closing_stock_expected,
        optimistic: d.closing_stock_optimistic,
        pessimistic: d.closing_stock_pessimistic,
        incoming: d.incoming_units,
      }))
    : [];

  return (
    <dialog
      ref={dialogRef}
      {...({ closedby: "any" } as Record<string, string>)}
      aria-labelledby="risk-drawer-title"
      onClose={onClose}
      className="m-0 ml-auto h-full max-h-none w-full max-w-2xl overflow-y-auto border-l border-slate-200 bg-slate-50 p-0 text-slate-900 shadow-2xl"
    >
      <div className="sticky top-0 z-10 flex items-center justify-between gap-4 border-b border-slate-200 bg-white px-6 py-4">
        <div>
          <h1 id="risk-drawer-title" className="text-lg font-bold text-slate-900">
            {detail
              ? `${detail.risk.facility_name} — ${detail.risk.medicine_name}`
              : target
              ? `${target.facilityId} — ${target.medicineId}`
              : "Stockout Risk Drilldown"}
          </h1>
          {detail && (
            <div className="mt-1 flex flex-wrap items-center gap-2">
              <RiskBadge level={detail.risk.risk_level} />
              <TierBadge tier={detail.risk.criticality_tier} />
              <span className="text-xs text-slate-600">
                Score: <strong>{detail.risk.risk_score}</strong>/100 · Method:{" "}
                {detail.forecast_method}
              </span>
            </div>
          )}
        </div>
        <button
          type="button"
          onClick={() => dialogRef.current?.close()}
          aria-label="Close risk detail drawer"
          className="inline-flex min-h-[36px] min-w-[36px] items-center justify-center rounded-lg border border-slate-300 bg-white text-slate-700 hover:bg-slate-100"
        >
          <X className="h-5 w-5" aria-hidden="true" />
        </button>
      </div>

      <div className="space-y-6 p-6">
        {loading && <LoadingState label="Computing demand forecast, depletion curve & AI explanation..." />}
        {error && <ErrorState message={error} />}

        {detail && !loading && (
          <>
            <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
              <div className="rounded-lg border border-slate-200 bg-white p-3">
                <p className="text-xs text-slate-600">Current Stock</p>
                <p className="mt-1 text-lg font-bold text-slate-900">
                  {detail.risk.current_stock} units
                </p>
              </div>
              <div className="rounded-lg border border-slate-200 bg-white p-3">
                <p className="text-xs text-slate-600">Days of Cover</p>
                <p className="mt-1 text-lg font-bold text-slate-900">
                  {detail.risk.days_of_cover_expected}d
                </p>
                <p className="text-[11px] text-slate-500">
                  [{detail.risk.days_of_cover_pessimistic}–{detail.risk.days_of_cover_optimistic}d]
                </p>
              </div>
              <div className="rounded-lg border border-slate-200 bg-white p-3">
                <p className="text-xs text-slate-600">30d Shortage</p>
                <p className="mt-1 text-lg font-bold text-red-700">
                  {detail.risk.units_short_30d} units
                </p>
              </div>
              <div className="rounded-lg border border-slate-200 bg-white p-3">
                <p className="text-xs text-slate-600">Lead Time / Incoming</p>
                <p className="mt-1 text-lg font-bold text-slate-900">
                  {detail.risk.supplier_lead_time_days}d / +{detail.risk.incoming_stock_30d}
                </p>
              </div>
            </div>

            {explanation && (
              <section className="rounded-xl border border-sky-200 bg-white p-4 shadow-sm">
                <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-2.5">
                  <div className="flex items-center gap-2">
                    {explanation.source === "gemini" ? (
                      <Sparkles className="h-4 w-4 text-sky-600" aria-hidden="true" />
                    ) : (
                      <Bot className="h-4 w-4 text-slate-700" aria-hidden="true" />
                    )}
                    <h2 className="text-sm font-bold text-slate-900">
                      AI Decision Intelligence
                    </h2>
                  </div>
                  <div className="flex items-center gap-2 text-xs">
                    <span className="inline-flex items-center gap-1 rounded-full border border-emerald-200 bg-emerald-50 px-2 py-0.5 font-medium text-emerald-800">
                      <ShieldCheck className="h-3.5 w-3.5" aria-hidden="true" />
                      {explanation.source === "gemini" ? "Gemini Verified" : "Deterministic Grounded"}
                    </span>
                    {explanation.cached && (
                      <span className="rounded bg-slate-100 px-1.5 py-0.5 text-slate-600">
                        Cached
                      </span>
                    )}
                  </div>
                </div>
                <p className="mt-3 text-sm font-semibold text-slate-900">
                  {explanation.headline}
                </p>
                <div className="mt-3 space-y-2.5 text-xs text-slate-700">
                  <div>
                    <p className="font-semibold uppercase tracking-wide text-slate-500">
                      Root Causes
                    </p>
                    <ul className="mt-1 list-disc space-y-1 pl-4">
                      {explanation.root_causes.map((c, idx) => (
                        <li key={idx}>{c}</li>
                      ))}
                    </ul>
                  </div>
                  <div>
                    <p className="font-semibold uppercase tracking-wide text-slate-500">
                      Recommended Action
                    </p>
                    <p className="mt-1 rounded-lg bg-sky-50 p-2.5 font-medium text-sky-950">
                      {explanation.recommended_action}
                    </p>
                  </div>
                  <div>
                    <p className="font-semibold uppercase tracking-wide text-slate-500">
                      Risk if Ignored
                    </p>
                    <p className="mt-1 rounded-lg bg-red-50 p-2.5 text-red-900">
                      {explanation.risk_if_ignored}
                    </p>
                  </div>
                  <p className="text-[11px] text-slate-500">{explanation.confidence_note}</p>
                </div>
              </section>
            )}

            <section className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
              <h2 className="text-sm font-semibold text-slate-900">
                Daily Demand History &amp; 30-Day Forecast (80% Confidence Band)
              </h2>
              <p className="mb-3 text-xs text-slate-600">
                Trailing 14 days observed vs. {detail.forecast_method.replace("_", " ")} mean and 80% interval.
              </p>
              <div className="h-56 w-full">
                <ResponsiveContainer width="100%" height="100%">
                  <ComposedChart data={forecastChartData}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                    <XAxis dataKey="date" tick={{ fontSize: 11 }} />
                    <YAxis tick={{ fontSize: 11 }} />
                    <Tooltip />
                    <Area
                      type="monotone"
                      dataKey="bandBase"
                      stackId="band"
                      stroke="none"
                      fill="transparent"
                      name="Lower 80%"
                    />
                    <Area
                      type="monotone"
                      dataKey="bandSpan"
                      stackId="band"
                      stroke="none"
                      fill="#bae6fd"
                      fillOpacity={0.55}
                      name="80% Band Width"
                    />
                    <Line
                      type="monotone"
                      dataKey="historical"
                      stroke="#475569"
                      strokeWidth={2}
                      dot={false}
                      name="Historical"
                    />
                    <Line
                      type="monotone"
                      dataKey="forecastMean"
                      stroke="#0284c7"
                      strokeWidth={2.5}
                      dot={false}
                      name="Forecast Mean"
                    />
                  </ComposedChart>
                </ResponsiveContainer>
              </div>
            </section>

            <section className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
              <h2 className="text-sm font-semibold text-slate-900">
                30-Day Stock Depletion Simulation (FEFO + Incoming Orders)
              </h2>
              <p className="mb-3 text-xs text-slate-600">
                Expected, optimistic, and pessimistic stock trajectory over the next 30 days.
              </p>
              <div className="h-56 w-full">
                <ResponsiveContainer width="100%" height="100%">
                  <ComposedChart data={depletionChartData}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                    <XAxis dataKey="date" tick={{ fontSize: 11 }} />
                    <YAxis tick={{ fontSize: 11 }} />
                    <Tooltip />
                    <ReferenceLine y={0} stroke="#dc2626" strokeDasharray="3 3" />
                    <Line
                      type="monotone"
                      dataKey="optimistic"
                      stroke="#059669"
                      strokeDasharray="4 4"
                      dot={false}
                      name="Optimistic Stock"
                    />
                    <Line
                      type="monotone"
                      dataKey="expected"
                      stroke="#0284c7"
                      strokeWidth={2.5}
                      dot={false}
                      name="Expected Stock"
                    />
                    <Line
                      type="monotone"
                      dataKey="pessimistic"
                      stroke="#dc2626"
                      strokeDasharray="4 4"
                      dot={false}
                      name="Pessimistic Stock"
                    />
                  </ComposedChart>
                </ResponsiveContainer>
              </div>
            </section>
          </>
        )}
      </div>
    </dialog>
  );
}
