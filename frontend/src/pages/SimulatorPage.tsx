import { useMemo, useState } from "react";
import { AlertTriangle, ArrowRight, Play, RotateCcw, Sliders } from "lucide-react";
import {
  api,
  type FacilityOut,
  type MedicineOut,
  type SimulationResultOut,
} from "../lib/api";
import { RiskBadge } from "../components/RiskBadge";
import { ErrorState, LoadingState } from "../components/StateFeedback";

export function SimulatorPage({
  facilities,
  medicines,
}: {
  facilities: FacilityOut[];
  medicines: MedicineOut[];
}) {
  const [demandMultiplier, setDemandMultiplier] = useState(1.0);
  const [selectedCategory, setSelectedCategory] = useState("");
  const [categoryMultiplier, setCategoryMultiplier] = useState(1.0);
  const [selectedFacility, setSelectedFacility] = useState("");
  const [facilityMultiplier, setFacilityMultiplier] = useState(1.0);
  const [supplierDelayDays, setSupplierDelayDays] = useState(0);
  const [expiryShiftDays, setExpiryShiftDays] = useState(0);
  const [outageFacilities, setOutageFacilities] = useState<string[]>([]);

  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<SimulationResultOut | null>(null);

  const categories = useMemo(
    () => Array.from(new Set(medicines.map((m) => m.category))).sort(),
    [medicines]
  );

  function toggleOutage(fid: string) {
    setOutageFacilities((prev) =>
      prev.includes(fid) ? prev.filter((x) => x !== fid) : [...prev, fid]
    );
  }

  async function runSimulation(overrides?: {
    demand?: number;
    cat?: string;
    catMult?: number;
    fac?: string;
    facMult?: number;
    delay?: number;
    expiry?: number;
    outages?: string[];
  }) {
    const dMult = overrides?.demand ?? demandMultiplier;
    const cat = overrides?.cat ?? selectedCategory;
    const cMult = overrides?.catMult ?? categoryMultiplier;
    const fac = overrides?.fac ?? selectedFacility;
    const fMult = overrides?.facMult ?? facilityMultiplier;
    const delay = overrides?.delay ?? supplierDelayDays;
    const expiry = overrides?.expiry ?? expiryShiftDays;
    const outages = overrides?.outages ?? outageFacilities;

    setLoading(true);
    setError(null);
    try {
      const res = await api.simulate({
        demand_multiplier: dMult,
        category_multipliers: cat && cMult !== 1.0 ? { [cat]: cMult } : {},
        facility_multipliers: fac && fMult !== 1.0 ? { [fac]: fMult } : {},
        supplier_delay_days: delay,
        outage_facility_ids: outages,
        expiry_shift_days: expiry,
      });
      setResult(res);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Simulation failed.");
    } finally {
      setLoading(false);
    }
  }

  function applyPreset(preset: "monsoon" | "outage" | "delay" | "expiry" | "reset") {
    if (preset === "reset") {
      setDemandMultiplier(1.0);
      setSelectedCategory("");
      setCategoryMultiplier(1.0);
      setSelectedFacility("");
      setFacilityMultiplier(1.0);
      setSupplierDelayDays(0);
      setExpiryShiftDays(0);
      setOutageFacilities([]);
      setResult(null);
      return;
    }
    if (preset === "monsoon") {
      const cat = categories.find((c) => c.toLowerCase().includes("antibiotic")) ?? categories[0] ?? "";
      setDemandMultiplier(1.2);
      setSelectedCategory(cat);
      setCategoryMultiplier(1.6);
      setSelectedFacility("");
      setFacilityMultiplier(1.0);
      setSupplierDelayDays(2);
      setExpiryShiftDays(0);
      setOutageFacilities([]);
      void runSimulation({
        demand: 1.2,
        cat,
        catMult: 1.6,
        fac: "",
        facMult: 1.0,
        delay: 2,
        expiry: 0,
        outages: [],
      });
    } else if (preset === "outage") {
      const hub = facilities.find((f) => f.facility_type === "medical_store")?.id ?? facilities[0]?.id ?? "";
      const outages = hub ? [hub] : [];
      setDemandMultiplier(1.0);
      setSelectedCategory("");
      setCategoryMultiplier(1.0);
      setSelectedFacility("");
      setFacilityMultiplier(1.0);
      setSupplierDelayDays(0);
      setExpiryShiftDays(0);
      setOutageFacilities(outages);
      void runSimulation({
        demand: 1.0,
        cat: "",
        catMult: 1.0,
        fac: "",
        facMult: 1.0,
        delay: 0,
        expiry: 0,
        outages,
      });
    } else if (preset === "delay") {
      setDemandMultiplier(1.0);
      setSelectedCategory("");
      setCategoryMultiplier(1.0);
      setSelectedFacility("");
      setFacilityMultiplier(1.0);
      setSupplierDelayDays(7);
      setExpiryShiftDays(0);
      setOutageFacilities([]);
      void runSimulation({
        demand: 1.0,
        cat: "",
        catMult: 1.0,
        fac: "",
        facMult: 1.0,
        delay: 7,
        expiry: 0,
        outages: [],
      });
    } else if (preset === "expiry") {
      setDemandMultiplier(1.0);
      setSelectedCategory("");
      setCategoryMultiplier(1.0);
      setSelectedFacility("");
      setFacilityMultiplier(1.0);
      setSupplierDelayDays(0);
      setExpiryShiftDays(-10);
      setOutageFacilities([]);
      void runSimulation({
        demand: 1.0,
        cat: "",
        catMult: 1.0,
        fac: "",
        facMult: 1.0,
        delay: 0,
        expiry: -10,
        outages: [],
      });
    }
  }

  function formatDelta(val: number, unit = "", invertPositive = false) {
    if (val === 0) return <span className="text-slate-500">0{unit}</span>;
    const sign = val > 0 ? "+" : "";
    const bad = invertPositive ? val < 0 : val > 0;
    return (
      <span className={`font-bold ${bad ? "text-red-700" : "text-emerald-700"}`}>
        {sign}
        {val.toLocaleString()}
        {unit}
      </span>
    );
  }

  return (
    <div className="space-y-6">
      <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
        <div className="flex flex-wrap items-start justify-between gap-3 border-b border-slate-100 pb-3">
          <div className="flex items-start gap-2.5">
            <Sliders className="mt-0.5 h-5 w-5 text-sky-600" aria-hidden="true" />
            <div>
              <h2 className="text-base font-bold text-slate-900">
                What-If Supply Chain Stress Simulator
              </h2>
              <p className="text-xs text-slate-600">
                Non-mutating sandbox: re-runs forecasting, risk, OR-Tools redistribution, and procurement without altering saved SQLite data.
              </p>
            </div>
          </div>

          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              onClick={() => applyPreset("monsoon")}
              className="min-h-[32px] rounded-full border border-sky-200 bg-sky-50 px-3 py-1 text-xs font-medium text-sky-900 hover:bg-sky-100"
            >
              Monsoon Surge
            </button>
            <button
              type="button"
              onClick={() => applyPreset("outage")}
              className="min-h-[32px] rounded-full border border-amber-200 bg-amber-50 px-3 py-1 text-xs font-medium text-amber-900 hover:bg-amber-100"
            >
              Hub Outage
            </button>
            <button
              type="button"
              onClick={() => applyPreset("delay")}
              className="min-h-[32px] rounded-full border border-slate-200 bg-slate-100 px-3 py-1 text-xs font-medium text-slate-800 hover:bg-slate-200"
            >
              +7d Supplier Delay
            </button>
            <button
              type="button"
              onClick={() => applyPreset("expiry")}
              className="min-h-[32px] rounded-full border border-slate-200 bg-slate-100 px-3 py-1 text-xs font-medium text-slate-800 hover:bg-slate-200"
            >
              -10d Expiry Shift
            </button>
          </div>
        </div>

        <div className="mt-4 grid grid-cols-1 gap-5 md:grid-cols-2 lg:grid-cols-3">
          <div>
            <label htmlFor="sim-global-demand" className="flex justify-between text-xs font-semibold text-slate-700">
              <span>Global Demand Multiplier</span>
              <span className="font-mono text-sky-800">{demandMultiplier.toFixed(1)}×</span>
            </label>
            <input
              id="sim-global-demand"
              type="range"
              min={0.5}
              max={2.5}
              step={0.1}
              value={demandMultiplier}
              onChange={(e) => setDemandMultiplier(Number(e.target.value))}
              className="mt-2 w-full accent-sky-600"
            />
          </div>

          <div>
            <label htmlFor="sim-delay" className="flex justify-between text-xs font-semibold text-slate-700">
              <span>Supplier Delay (Days)</span>
              <span className="font-mono text-sky-800">+{supplierDelayDays}d</span>
            </label>
            <input
              id="sim-delay"
              type="range"
              min={0}
              max={21}
              step={1}
              value={supplierDelayDays}
              onChange={(e) => setSupplierDelayDays(Number(e.target.value))}
              className="mt-2 w-full accent-sky-600"
            />
          </div>

          <div>
            <label htmlFor="sim-expiry" className="flex justify-between text-xs font-semibold text-slate-700">
              <span>Batch Expiry Shift (Days)</span>
              <span className="font-mono text-sky-800">
                {expiryShiftDays >= 0 ? `+${expiryShiftDays}d` : `${expiryShiftDays}d`}
              </span>
            </label>
            <input
              id="sim-expiry"
              type="range"
              min={-30}
              max={30}
              step={1}
              value={expiryShiftDays}
              onChange={(e) => setExpiryShiftDays(Number(e.target.value))}
              className="mt-2 w-full accent-sky-600"
            />
          </div>

          <div className="rounded-lg border border-slate-200 bg-slate-50 p-3">
            <label htmlFor="sim-cat-select" className="block text-xs font-semibold text-slate-700">
              Category Demand Override
            </label>
            <select
              id="sim-cat-select"
              value={selectedCategory}
              onChange={(e) => setSelectedCategory(e.target.value)}
              className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs text-slate-900"
            >
              <option value="">None (use global only)</option>
              {categories.map((c) => (
                <option key={c} value={c}>
                  {c}
                </option>
              ))}
            </select>
            {selectedCategory && (
              <div className="mt-2">
                <label htmlFor="sim-cat-mult" className="flex justify-between text-xs text-slate-600">
                  <span>{selectedCategory} Multiplier</span>
                  <span className="font-mono font-semibold">{categoryMultiplier.toFixed(1)}×</span>
                </label>
                <input
                  id="sim-cat-mult"
                  type="range"
                  min={0.5}
                  max={3.0}
                  step={0.1}
                  value={categoryMultiplier}
                  onChange={(e) => setCategoryMultiplier(Number(e.target.value))}
                  className="mt-1 w-full accent-sky-600"
                />
              </div>
            )}
          </div>

          <div className="rounded-lg border border-slate-200 bg-slate-50 p-3">
            <label htmlFor="sim-fac-select" className="block text-xs font-semibold text-slate-700">
              Facility Demand Surge Override
            </label>
            <select
              id="sim-fac-select"
              value={selectedFacility}
              onChange={(e) => setSelectedFacility(e.target.value)}
              className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs text-slate-900"
            >
              <option value="">None</option>
              {facilities.map((f) => (
                <option key={f.id} value={f.id}>
                  {f.name} ({f.id})
                </option>
              ))}
            </select>
            {selectedFacility && (
              <div className="mt-2">
                <label htmlFor="sim-fac-mult" className="flex justify-between text-xs text-slate-600">
                  <span>Facility Multiplier</span>
                  <span className="font-mono font-semibold">{facilityMultiplier.toFixed(1)}×</span>
                </label>
                <input
                  id="sim-fac-mult"
                  type="range"
                  min={0.5}
                  max={3.0}
                  step={0.1}
                  value={facilityMultiplier}
                  onChange={(e) => setFacilityMultiplier(Number(e.target.value))}
                  className="mt-1 w-full accent-sky-600"
                />
              </div>
            )}
          </div>

          <fieldset className="rounded-lg border border-slate-200 bg-slate-50 p-3">
            <legend className="px-1 text-xs font-semibold text-slate-700">
              Facility Outage (Offline Nodes)
            </legend>
            <div className="mt-1 grid max-h-28 grid-cols-2 gap-1.5 overflow-y-auto text-xs">
              {facilities.map((f) => (
                <label key={f.id} className="flex items-center gap-1.5 text-slate-700">
                  <input
                    type="checkbox"
                    checked={outageFacilities.includes(f.id)}
                    onChange={() => toggleOutage(f.id)}
                    className="rounded border-slate-300 text-sky-600"
                  />
                  <span className="truncate">{f.id}</span>
                </label>
              ))}
            </div>
          </fieldset>
        </div>

        <div className="mt-5 flex flex-wrap items-center gap-3">
          <button
            type="button"
            disabled={loading}
            onClick={() => void runSimulation()}
            className="inline-flex min-h-[38px] items-center gap-2 rounded-lg bg-sky-600 px-4 py-2 text-sm font-semibold text-white hover:bg-sky-700 disabled:opacity-50"
          >
            <Play className="h-4 w-4" aria-hidden="true" />
            {loading ? "Running Simulation..." : "Run What-If Simulation"}
          </button>
          <button
            type="button"
            disabled={loading}
            onClick={() => applyPreset("reset")}
            className="inline-flex min-h-[38px] items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
          >
            <RotateCcw className="h-4 w-4" aria-hidden="true" />
            Reset
          </button>
        </div>
      </section>

      {error && <ErrorState message={error} />}
      {loading && <LoadingState label="Re-running forecasts, risk engine & OR-Tools on simulated clone..." />}

      {result && !loading && (
        <div className="space-y-6">
          <section aria-label="Before and after simulation diff" className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
              <p className="text-xs font-semibold uppercase text-slate-500">Critical Stockouts</p>
              <div className="mt-2 flex items-baseline gap-2">
                <span className="text-sm text-slate-500">{result.baseline_summary.critical_stockouts}</span>
                <ArrowRight className="h-3.5 w-3.5 text-slate-400" aria-hidden="true" />
                <span className="text-2xl font-bold text-slate-900">{result.simulated_summary.critical_stockouts}</span>
              </div>
              <p className="mt-1 text-xs">Delta: {formatDelta(result.deltas.critical_stockouts ?? 0)}</p>
            </div>

            <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
              <p className="text-xs font-semibold uppercase text-slate-500">30d Shortage Units</p>
              <div className="mt-2 flex items-baseline gap-2">
                <span className="text-sm text-slate-500">{result.baseline_summary.total_units_short_30d.toLocaleString()}</span>
                <ArrowRight className="h-3.5 w-3.5 text-slate-400" aria-hidden="true" />
                <span className="text-2xl font-bold text-slate-900">{result.simulated_summary.total_units_short_30d.toLocaleString()}</span>
              </div>
              <p className="mt-1 text-xs">Delta: {formatDelta(result.deltas.total_units_short_30d ?? 0, "u")}</p>
            </div>

            <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
              <p className="text-xs font-semibold uppercase text-slate-500">Transfer Units Needed</p>
              <div className="mt-2 flex items-baseline gap-2">
                <span className="text-sm text-slate-500">{result.baseline_summary.total_transfer_units.toLocaleString()}</span>
                <ArrowRight className="h-3.5 w-3.5 text-slate-400" aria-hidden="true" />
                <span className="text-2xl font-bold text-slate-900">{result.simulated_summary.total_transfer_units.toLocaleString()}</span>
              </div>
              <p className="mt-1 text-xs">
                Proposals: {result.baseline_summary.proposals_count} → {result.simulated_summary.proposals_count}
              </p>
            </div>

            <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
              <p className="text-xs font-semibold uppercase text-slate-500">Procurement Cost</p>
              <div className="mt-2 flex items-baseline gap-2">
                <span className="text-sm text-slate-500">₹{result.baseline_summary.procurement_cost.toLocaleString()}</span>
                <ArrowRight className="h-3.5 w-3.5 text-slate-400" aria-hidden="true" />
                <span className="text-2xl font-bold text-slate-900">₹{result.simulated_summary.procurement_cost.toLocaleString()}</span>
              </div>
              <p className="mt-1 text-xs">Delta: {formatDelta(result.deltas.procurement_cost ?? 0)}</p>
            </div>
          </section>

          {result.simulated_infeasible_cases.length > 0 && (
            <div className="rounded-xl border border-amber-300 bg-amber-50 p-4 text-xs text-amber-950">
              <div className="flex items-center gap-2 font-bold">
                <AlertTriangle className="h-4 w-4 text-amber-800" aria-hidden="true" />
                <span>
                  {result.simulated_summary.infeasible_shortages_count} Infeasible Transfer Shortage(s) Under Stress Scenario
                </span>
              </div>
              <div className="mt-2 grid grid-cols-1 gap-2 md:grid-cols-2">
                {result.simulated_infeasible_cases.slice(0, 6).map((inf) => (
                  <div key={`${inf.facility_id}-${inf.medicine_id}`} className="rounded border border-amber-200 bg-white p-2.5">
                    <span className="font-semibold text-slate-900">
                      {inf.facility_name} — {inf.medicine_name}
                    </span>{" "}
                    ({inf.unmet_units} unmet): {inf.blocking_reasons.join("; ")}
                  </div>
                ))}
              </div>
            </div>
          )}

          <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
            <section className="overflow-x-auto rounded-xl border border-slate-200 bg-white shadow-sm">
              <div className="border-b border-slate-200 px-4 py-3">
                <h3 className="text-sm font-semibold text-slate-900">
                  Risk Diff (Before vs After Overrides)
                </h3>
              </div>
              <table className="w-full border-collapse text-left text-xs">
                <thead className="bg-slate-50 font-semibold text-slate-700">
                  <tr>
                    <th scope="col" className="px-3 py-2">Facility &amp; Medicine</th>
                    <th scope="col" className="px-3 py-2">Cover (Before → After)</th>
                    <th scope="col" className="px-3 py-2">Risk Shift</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {result.risk_changes.length === 0 ? (
                    <tr>
                      <td colSpan={3} className="px-3 py-6 text-center text-slate-500">
                        No risk level or score changes under current sliders.
                      </td>
                    </tr>
                  ) : (
                    result.risk_changes.map((rc) => (
                      <tr key={`${rc.facility_id}-${rc.medicine_id}`}>
                        <td className="px-3 py-2">
                          <div className="font-semibold text-slate-900">{rc.medicine_name}</div>
                          <div className="text-slate-600">{rc.facility_name}</div>
                        </td>
                        <td className="px-3 py-2 tabular-nums">
                          {rc.before_days_of_cover}d → <strong>{rc.after_days_of_cover}d</strong>
                        </td>
                        <td className="px-3 py-2">
                          <div className="flex flex-wrap items-center gap-1.5">
                            <RiskBadge level={rc.before_risk_level} />
                            <ArrowRight className="h-3 w-3 text-slate-400" aria-hidden="true" />
                            <RiskBadge level={rc.after_risk_level} />
                          </div>
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </section>

            <section className="overflow-x-auto rounded-xl border border-slate-200 bg-white shadow-sm">
              <div className="border-b border-slate-200 px-4 py-3">
                <h3 className="text-sm font-semibold text-slate-900">
                  Re-optimized Transfer Proposals ({result.simulated_summary.proposals_count})
                </h3>
              </div>
              <table className="w-full border-collapse text-left text-xs">
                <thead className="bg-slate-50 font-semibold text-slate-700">
                  <tr>
                    <th scope="col" className="px-3 py-2">Route</th>
                    <th scope="col" className="px-3 py-2">Medicine</th>
                    <th scope="col" className="px-3 py-2">Qty &amp; Cost</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {result.simulated_proposals.map((sp, idx) => (
                    <tr key={idx}>
                      <td className="px-3 py-2 font-medium text-slate-900">
                        {sp.from_facility_id} → {sp.to_facility_id}
                        <div className="text-[11px] text-slate-500">{sp.transit_time_hours}h</div>
                      </td>
                      <td className="px-3 py-2 text-slate-800">{sp.medicine_name}</td>
                      <td className="px-3 py-2 tabular-nums">
                        <strong>{sp.quantity}u</strong> · ₹{sp.cost}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </section>
          </div>
        </div>
      )}
    </div>
  );
}
