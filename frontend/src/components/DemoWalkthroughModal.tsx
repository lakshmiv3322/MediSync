import { useEffect, useRef, useState } from "react";
import { ArrowRight, CheckCircle2, PlayCircle, X } from "lucide-react";
import type {
  ExpiryRiskOut,
  ProposalPlanOut,
  StockoutRiskOut,
} from "../lib/api";

export function DemoWalkthroughModal({
  open,
  onClose,
  risks,
  expiries,
  proposalPlan,
  onJumpToRiskDetail,
  onJumpToTab,
}: {
  open: boolean;
  onClose: () => void;
  risks: StockoutRiskOut[];
  expiries: ExpiryRiskOut[];
  proposalPlan: ProposalPlanOut;
  onJumpToRiskDetail: (facilityId: string, medicineId: string) => void;
  onJumpToTab: (tab: "command" | "risk" | "expiry" | "redistribution" | "procurement" | "ask") => void;
}) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const [step, setStep] = useState(0);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    if (open) {
      setStep(0);
      if (!dialog.open) dialog.showModal();
    } else if (dialog.open) {
      dialog.close();
    }
  }, [open]);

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
      if (!inside) dialog.close();
    };
    dialog.addEventListener("click", handleClick);
    return () => dialog.removeEventListener("click", handleClick);
  }, []);

  const riskAX = risks.find((r) => r.facility_id === "A" && r.medicine_id === "X");
  const riskBX = risks.find((r) => r.facility_id === "B" && r.medicine_id === "X");
  const riskCX = risks.find((r) => r.facility_id === "C" && r.medicine_id === "X");
  const expBX = expiries.find((e) => e.batch_id === "CAN-X-B-01");
  const propBA = proposalPlan.proposals.find(
    (p) => p.from_facility_id === "B" && p.to_facility_id === "A" && p.medicine_id === "X"
  );

  const steps = [
    {
      title: "1. Canonical Stock Imbalance Across A, B, C",
      body: `Medicine X stock stands at A=${riskAX?.current_stock ?? 5}, B=${riskBX?.current_stock ?? 100}, C=${riskCX?.current_stock ?? 20} (with Medicine Y concentrated at A=80 and Medicine Z at C=120). Nobody can coordinate this without predictive visibility.`,
      ctaLabel: "Open Command Center Map",
      onCta: () => {
        onJumpToTab("command");
        dialogRef.current?.close();
      },
    },
    {
      title: "2. Predictive Stockout: Facility A Depletes Medicine X",
      body: riskAX
        ? `Holt-Winters forecasting predicts ${riskAX.avg_daily_forecast} units/day demand at Facility A. With ${riskAX.current_stock} units on hand, A runs out in ${riskAX.days_of_cover_expected} days (${riskAX.risk_level}, score ${riskAX.risk_score}), faster than the ${riskAX.supplier_lead_time_days}-day supplier lead time.`
        : "Facility A is flagged Critical with ~4 days of cover remaining.",
      ctaLabel: "Inspect A / X Forecast & AI Explanation",
      onCta: () => {
        dialogRef.current?.close();
        onJumpToRiskDetail("A", "X");
      },
    },
    {
      title: "3. Expiry Intelligence: Facility B Holds Expiring Surplus",
      body: expBX
        ? `Batch ${expBX.batch_id} at Facility B holds ${expBX.quantity} units expiring in ${expBX.days_to_expiry} days. FEFO simulation shows B only consumes ${expBX.expected_consumed_before_expiry} units—leaving ${expBX.projected_wastage_units} units (₹${expBX.value_at_risk}) At-Risk.`
        : "Facility B holds near-expiry stock of Medicine X that will partially waste unless moved.",
      ctaLabel: "View Expiry Intelligence",
      onCta: () => {
        onJumpToTab("expiry");
        dialogRef.current?.close();
      },
    },
    {
      title: "4. OR-Tools Redistribution & Human Approval",
      body: propBA
        ? `Proposal ${propBA.id} recommends transferring ${propBA.quantity} units of X from B to A in ${propBA.transit_time_hours}h using batch ${propBA.batches[0]?.batch_id}, avoiding ${propBA.expiry_waste_avoided} wastage units (₹${propBA.expiry_value_avoided}) while keeping B at ${propBA.reasoning.donor_stock_after_transfer} units (well above ${propBA.reasoning.donor_safety_stock} safety stock).`
        : "OR-Tools recommends transferring surplus X from B to A ready for approval.",
      ctaLabel: "Approve or Modify in Redistribution",
      onCta: () => {
        onJumpToTab("redistribution");
        dialogRef.current?.close();
      },
    },
  ];

  const current = steps[step];

  return (
    <dialog
      ref={dialogRef}
      {...({ closedby: "any" } as Record<string, string>)}
      aria-labelledby="walkthrough-title"
      onClose={onClose}
      className="m-auto w-full max-w-xl rounded-2xl border border-slate-200 bg-white p-0 text-slate-900 shadow-2xl"
    >
      <div className="flex items-center justify-between border-b border-slate-200 px-6 py-4">
        <div className="flex items-center gap-2">
          <PlayCircle className="h-5 w-5 text-sky-600" aria-hidden="true" />
          <h1 id="walkthrough-title" className="text-base font-bold text-slate-900">
            Canonical Demo Walkthrough (A / B / C &amp; X / Y / Z)
          </h1>
        </div>
        <button
          type="button"
          onClick={() => dialogRef.current?.close()}
          aria-label="Close walkthrough"
          className="inline-flex min-h-[34px] min-w-[34px] items-center justify-center rounded-lg border border-slate-300 text-slate-600 hover:bg-slate-100"
        >
          <X className="h-4 w-4" aria-hidden="true" />
        </button>
      </div>

      <div className="space-y-4 p-6">
        <div className="flex items-center gap-2">
          {steps.map((s, idx) => (
            <button
              key={s.title}
              type="button"
              onClick={() => setStep(idx)}
              className={`h-2 flex-1 rounded-full transition ${
                idx <= step ? "bg-sky-600" : "bg-slate-200"
              }`}
              aria-label={`Jump to step ${idx + 1}`}
            />
          ))}
        </div>

        <div className="rounded-xl border border-sky-200 bg-sky-50/60 p-4">
          <h2 className="text-sm font-bold text-slate-900">{current.title}</h2>
          <p className="mt-2 text-sm leading-relaxed text-slate-700">{current.body}</p>
          <button
            type="button"
            onClick={current.onCta}
            className="mt-4 inline-flex min-h-[36px] items-center gap-1.5 rounded-lg bg-sky-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-sky-700"
          >
            {current.ctaLabel}
            <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
          </button>
        </div>

        <div className="flex items-center justify-between pt-2">
          <button
            type="button"
            disabled={step === 0}
            onClick={() => setStep((s) => Math.max(0, s - 1))}
            className="min-h-[36px] rounded-lg border border-slate-300 px-3 py-1.5 text-xs font-semibold text-slate-700 disabled:opacity-40"
          >
            Previous
          </button>
          <span className="text-xs font-medium text-slate-500">
            Step {step + 1} of {steps.length}
          </span>
          {step < steps.length - 1 ? (
            <button
              type="button"
              onClick={() => setStep((s) => Math.min(steps.length - 1, s + 1))}
              className="min-h-[36px] rounded-lg bg-slate-900 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-slate-800"
            >
              Next Step
            </button>
          ) : (
            <button
              type="button"
              onClick={() => dialogRef.current?.close()}
              className="inline-flex min-h-[36px] items-center gap-1 rounded-lg bg-emerald-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-emerald-700"
            >
              <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />
              Finish
            </button>
          )}
        </div>
      </div>
    </dialog>
  );
}
