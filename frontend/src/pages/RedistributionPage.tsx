import { useState } from "react";
import {
  AlertTriangle,
  ArrowRight,
  Bot,
  Check,
  Download,
  Edit3,
  History,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  X,
} from "lucide-react";
import {
  api,
  type AuditLogOut,
  type ExplanationOut,
  type ProposalPlanOut,
  type TransferProposalOut,
} from "../lib/api";
import { StatusBadge, TierBadge } from "../components/RiskBadge";
import { EmptyState, ErrorState } from "../components/StateFeedback";

export function RedistributionPage({
  plan,
  auditLogs,
  onMutated,
}: {
  plan: ProposalPlanOut;
  auditLogs: AuditLogOut[];
  onMutated: (notice: string) => Promise<void>;
}) {
  const [viewMode, setViewMode] = useState<"proposals" | "audit">("proposals");
  const [statusFilter, setStatusFilter] = useState<string>("All");
  const [busyId, setBusyId] = useState<string | null>(null);
  const [regenerating, setRegenerating] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);

  const [editingId, setEditingId] = useState<string | null>(null);
  const [editQty, setEditQty] = useState<string>("");
  const [editReason, setEditReason] = useState<string>("");

  const [rejectingId, setRejectingId] = useState<string | null>(null);
  const [rejectReason, setRejectReason] = useState<string>("");

  const [expandedWhyId, setExpandedWhyId] = useState<string | null>(
    plan.proposals[0]?.id ?? null
  );
  const [explanations, setExplanations] = useState<Record<string, ExplanationOut>>({});
  const [explainLoadingId, setExplainLoadingId] = useState<string | null>(null);

  const filteredProposals = plan.proposals.filter(
    (p) => statusFilter === "All" || p.status === statusFilter
  );

  async function handleApprove(p: TransferProposalOut) {
    setBusyId(p.id);
    setActionError(null);
    try {
      await api.approveProposal(p.id);
      await onMutated(`Approved ${p.id}: transferred ${p.quantity} units of ${p.medicine_name} (${p.from_facility_id} → ${p.to_facility_id}).`);
    } catch (err: unknown) {
      setActionError(err instanceof Error ? err.message : "Failed to approve proposal.");
    } finally {
      setBusyId(null);
    }
  }

  async function handleModifySubmit(p: TransferProposalOut) {
    const qty = Number(editQty);
    if (!Number.isInteger(qty) || qty <= 0) {
      setActionError("Modified quantity must be a positive whole number.");
      return;
    }
    setBusyId(p.id);
    setActionError(null);
    try {
      await api.modifyProposal(p.id, qty, "Authorized Ops Officer", editReason || undefined);
      setEditingId(null);
      setEditReason("");
      await onMutated(`Modified ${p.id} quantity from ${p.quantity} to ${qty} units after constraint re-validation.`);
    } catch (err: unknown) {
      setActionError(err instanceof Error ? err.message : "Constraint validation failed.");
    } finally {
      setBusyId(null);
    }
  }

  async function handleRejectSubmit(p: TransferProposalOut) {
    setBusyId(p.id);
    setActionError(null);
    try {
      await api.rejectProposal(p.id, "Authorized Ops Officer", rejectReason || undefined);
      setRejectingId(null);
      setRejectReason("");
      await onMutated(`Rejected proposal ${p.id}; procurement net balances updated.`);
    } catch (err: unknown) {
      setActionError(err instanceof Error ? err.message : "Failed to reject proposal.");
    } finally {
      setBusyId(null);
    }
  }

  async function handleRegenerate() {
    setRegenerating(true);
    setActionError(null);
    try {
      await api.regenerateProposals();
      setExplanations({});
      await onMutated("Re-ran OR-Tools constrained redistribution optimizer.");
    } catch (err: unknown) {
      setActionError(err instanceof Error ? err.message : "Failed to re-run optimizer.");
    } finally {
      setRegenerating(false);
    }
  }

  async function handleLoadExplanation(proposalId: string) {
    if (explanations[proposalId]) return;
    setExplainLoadingId(proposalId);
    try {
      const exp = await api.explainProposal(proposalId);
      setExplanations((prev) => ({ ...prev, [proposalId]: exp }));
    } catch (err: unknown) {
      setActionError(err instanceof Error ? err.message : "Failed to fetch AI explanation.");
    } finally {
      setExplainLoadingId(null);
    }
  }

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => setViewMode("proposals")}
            aria-pressed={viewMode === "proposals"}
            className={`min-h-[36px] rounded-lg px-3 py-1.5 text-sm font-semibold ${
              viewMode === "proposals"
                ? "bg-sky-600 text-white"
                : "border border-slate-300 bg-white text-slate-700 hover:bg-slate-50"
            }`}
          >
            Transfer Proposals ({plan.proposals.length})
          </button>
          <button
            type="button"
            onClick={() => setViewMode("audit")}
            aria-pressed={viewMode === "audit"}
            className={`inline-flex min-h-[36px] items-center gap-1.5 rounded-lg px-3 py-1.5 text-sm font-semibold ${
              viewMode === "audit"
                ? "bg-sky-600 text-white"
                : "border border-slate-300 bg-white text-slate-700 hover:bg-slate-50"
            }`}
          >
            <History className="h-4 w-4" aria-hidden="true" />
            Audit Log ({auditLogs.length})
          </button>
        </div>

        <div className="flex flex-wrap items-center gap-3">
          {viewMode === "proposals" && (
            <div className="flex items-center gap-2">
              <label htmlFor="prop-status-filter" className="text-xs font-semibold text-slate-700">
                Status
              </label>
              <select
                id="prop-status-filter"
                value={statusFilter}
                onChange={(e) => setStatusFilter(e.target.value)}
                className="min-h-[36px] rounded-lg border border-slate-300 bg-white px-2.5 py-1 text-sm text-slate-900"
              >
                <option value="All">All ({plan.proposals.length})</option>
                <option value="Pending">Pending ({plan.summary.pending_count})</option>
                <option value="Modified">Modified ({plan.summary.modified_count})</option>
                <option value="Approved">Approved ({plan.summary.approved_count})</option>
                <option value="Rejected">Rejected ({plan.summary.rejected_count})</option>
              </select>
            </div>
          )}

          <button
            type="button"
            disabled={regenerating}
            onClick={handleRegenerate}
            className="inline-flex min-h-[36px] items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm font-medium text-slate-800 hover:bg-slate-50 disabled:opacity-50"
          >
            <RefreshCw
              className={`h-4 w-4 ${regenerating ? "animate-spin" : ""}`}
              aria-hidden="true"
            />
            {regenerating ? "Optimizing..." : "Re-run Optimizer"}
          </button>
        </div>
      </div>

      {actionError && <ErrorState message={actionError} />}

      {viewMode === "proposals" ? (
        <>
          {plan.infeasible_cases.length > 0 && (
            <section
              aria-labelledby="infeasible-heading"
              className="rounded-xl border border-amber-300 bg-amber-50 p-4"
            >
              <div className="flex items-start gap-2.5">
                <AlertTriangle className="mt-0.5 h-5 w-5 shrink-0 text-amber-800" aria-hidden="true" />
                <div className="flex-1">
                  <h2 id="infeasible-heading" className="text-sm font-bold text-amber-950">
                    Unmet / Infeasible Transfer Cases ({plan.infeasible_cases.length})
                  </h2>
                  <p className="mt-0.5 text-xs text-amber-900">
                    Constraints prevented full transfer coverage for the following shortages; emergency procurement fallback has been selected.
                  </p>
                  <div className="mt-3 grid grid-cols-1 gap-2 md:grid-cols-2">
                    {plan.infeasible_cases.map((inf) => (
                      <div
                        key={`${inf.facility_id}-${inf.medicine_id}`}
                        className="rounded-lg border border-amber-200 bg-white p-3 text-xs"
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-semibold text-slate-900">
                            {inf.facility_name} — {inf.medicine_name}
                          </span>
                          <span className="font-bold text-red-700">
                            {inf.unmet_units} unmet
                          </span>
                        </div>
                        <p className="mt-1 text-slate-700">
                          {inf.blocking_reasons.join("; ")}
                        </p>
                        <p className="mt-1 font-medium text-amber-900">
                          Fallback: {inf.fallback_decision}
                        </p>
                      </div>
                    ))}
                  </div>
                </div>
              </div>
            </section>
          )}

          {filteredProposals.length === 0 ? (
            <EmptyState
              title="No transfer proposals match this filter"
              description="Switch the status filter or re-run the OR-Tools optimizer."
            />
          ) : (
            <div className="space-y-4">
              {filteredProposals.map((p) => {
                const isActable = p.status === "Pending" || p.status === "Modified";
                const isBusy = busyId === p.id;
                const isWhyOpen = expandedWhyId === p.id;
                const aiExp = explanations[p.id];

                return (
                  <article
                    key={p.id}
                    className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm"
                  >
                    <div className="flex flex-wrap items-start justify-between gap-4">
                      <div>
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-mono text-xs font-bold text-slate-600">
                            {p.id}
                          </span>
                          <StatusBadge status={p.status} />
                          <TierBadge tier={p.criticality_tier} />
                          {p.cold_chain_required && (
                            <span className="rounded border border-cyan-200 bg-cyan-50 px-2 py-0.5 text-xs font-medium text-cyan-900">
                              Cold-Chain Verified
                            </span>
                          )}
                        </div>
                        <h3 className="mt-2 flex flex-wrap items-center gap-2 text-base font-bold text-slate-900">
                          <span>{p.medicine_name}:</span>
                          <span className="text-slate-700">{p.from_facility_name}</span>
                          <ArrowRight className="h-4 w-4 text-sky-600" aria-hidden="true" />
                          <span className="text-sky-900">{p.to_facility_name}</span>
                        </h3>
                      </div>

                      {isActable ? (
                        <div className="flex flex-wrap items-center gap-2">
                          <button
                            type="button"
                            disabled={isBusy}
                            onClick={() => handleApprove(p)}
                            className="inline-flex min-h-[36px] items-center gap-1.5 rounded-lg bg-emerald-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-emerald-700 disabled:opacity-50"
                          >
                            <Check className="h-4 w-4" aria-hidden="true" />
                            Approve Transfer
                          </button>
                          <button
                            type="button"
                            disabled={isBusy}
                            onClick={() => {
                              setRejectingId(null);
                              setEditingId(editingId === p.id ? null : p.id);
                              setEditQty(String(p.quantity));
                            }}
                            className="inline-flex min-h-[36px] items-center gap-1.5 rounded-lg border border-sky-300 bg-sky-50 px-3 py-1.5 text-xs font-semibold text-sky-900 hover:bg-sky-100 disabled:opacity-50"
                          >
                            <Edit3 className="h-4 w-4" aria-hidden="true" />
                            Modify
                          </button>
                          <button
                            type="button"
                            disabled={isBusy}
                            onClick={() => {
                              setEditingId(null);
                              setRejectingId(rejectingId === p.id ? null : p.id);
                            }}
                            className="inline-flex min-h-[36px] items-center gap-1.5 rounded-lg border border-red-300 bg-red-50 px-3 py-1.5 text-xs font-semibold text-red-900 hover:bg-red-100 disabled:opacity-50"
                          >
                            <X className="h-4 w-4" aria-hidden="true" />
                            Reject
                          </button>
                        </div>
                      ) : p.status === "Approved" ? (
                        <a
                          href={api.getProposalPdfUrl(p.id)}
                          download={`transfer-order-${p.id}.pdf`}
                          className="inline-flex min-h-[36px] items-center gap-1.5 rounded-lg bg-slate-900 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-slate-800"
                        >
                          <Download className="h-4 w-4" aria-hidden="true" />
                          Download Order PDF
                        </a>
                      ) : null}
                    </div>

                    <div className="mt-4 grid grid-cols-2 gap-3 rounded-lg bg-slate-50 p-3 text-xs sm:grid-cols-6">
                      <div>
                        <span className="text-slate-500">Quantity</span>
                        <p className="mt-0.5 text-sm font-bold text-slate-900">{p.quantity} units</p>
                      </div>
                      <div>
                        <span className="text-slate-500">Transit Time</span>
                        <p className="mt-0.5 text-sm font-bold text-slate-900">{p.transit_time_hours}h</p>
                      </div>
                      <div>
                        <span className="text-slate-500">Transport Cost</span>
                        <p className="mt-0.5 text-sm font-bold text-slate-900">₹{p.cost.toLocaleString()}</p>
                      </div>
                      <div>
                        <span className="text-slate-500">Stockout Avoided</span>
                        <p className="mt-0.5 text-sm font-bold text-emerald-800">
                          +{p.expected_stockout_avoided_days}d ({p.expected_stockout_avoided_units}u)
                        </p>
                      </div>
                      <div>
                        <span className="text-slate-500">Expiry Waste Saved</span>
                        <p className="mt-0.5 text-sm font-bold text-amber-800">
                          {p.expiry_waste_avoided}u (₹{p.expiry_value_avoided.toLocaleString()})
                        </p>
                      </div>
                      <div>
                        <span className="text-slate-500">Donor Safety Check</span>
                        <p className="mt-0.5 text-sm font-bold text-slate-900">
                          {p.reasoning.donor_stock_after_transfer}u left (&ge;{p.reasoning.donor_safety_stock})
                        </p>
                      </div>
                    </div>

                    <div className="mt-3 flex flex-wrap items-center gap-2 text-xs">
                      <span className="font-semibold text-slate-600">FEFO Batches:</span>
                      {p.batches.map((b) => (
                        <span
                          key={b.batch_id}
                          className="rounded border border-slate-200 bg-slate-50 px-2 py-0.5 font-mono text-slate-800"
                        >
                          {b.batch_id}: {b.quantity}u ({b.days_to_expiry}d exp)
                        </span>
                      ))}
                    </div>

                    {editingId === p.id && (
                      <div className="mt-4 rounded-lg border border-sky-300 bg-sky-50 p-3">
                        <p className="text-xs font-semibold text-sky-950">
                          Modify transfer quantity (re-validates donor safety stock, FEFO expiry &amp; vehicle capacity)
                        </p>
                        <div className="mt-2 flex flex-wrap items-end gap-3">
                          <div>
                            <label htmlFor={`mod-qty-${p.id}`} className="block text-xs text-slate-700">
                              New quantity
                            </label>
                            <input
                              id={`mod-qty-${p.id}`}
                              type="number"
                              min={1}
                              value={editQty}
                              onChange={(e) => setEditQty(e.target.value)}
                              className="mt-1 w-28 rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-sm text-slate-900"
                            />
                          </div>
                          <div className="min-w-[200px] flex-1">
                            <label htmlFor={`mod-reason-${p.id}`} className="block text-xs text-slate-700">
                              Reason (optional)
                            </label>
                            <input
                              id={`mod-reason-${p.id}`}
                              type="text"
                              value={editReason}
                              onChange={(e) => setEditReason(e.target.value)}
                              placeholder="e.g. Reserve extra safety buffer at donor"
                              className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-sm text-slate-900"
                            />
                          </div>
                          <button
                            type="button"
                            disabled={isBusy}
                            onClick={() => handleModifySubmit(p)}
                            className="min-h-[36px] rounded-lg bg-sky-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-sky-700 disabled:opacity-50"
                          >
                            Save &amp; Validate
                          </button>
                          <button
                            type="button"
                            onClick={() => setEditingId(null)}
                            className="min-h-[36px] rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700"
                          >
                            Cancel
                          </button>
                        </div>
                      </div>
                    )}

                    {rejectingId === p.id && (
                      <div className="mt-4 rounded-lg border border-red-300 bg-red-50 p-3">
                        <p className="text-xs font-semibold text-red-950">
                          Confirm rejection (procurement planner will recalculate net shortfall)
                        </p>
                        <div className="mt-2 flex flex-wrap items-end gap-3">
                          <div className="min-w-[220px] flex-1">
                            <label htmlFor={`rej-reason-${p.id}`} className="block text-xs text-red-900">
                              Rejection reason
                            </label>
                            <input
                              id={`rej-reason-${p.id}`}
                              type="text"
                              value={rejectReason}
                              onChange={(e) => setRejectReason(e.target.value)}
                              placeholder="e.g. Vehicle unavailable today"
                              className="mt-1 w-full rounded-lg border border-red-300 bg-white px-2.5 py-1.5 text-sm text-slate-900"
                            />
                          </div>
                          <button
                            type="button"
                            disabled={isBusy}
                            onClick={() => handleRejectSubmit(p)}
                            className="min-h-[36px] rounded-lg bg-red-700 px-3 py-1.5 text-xs font-semibold text-white hover:bg-red-800 disabled:opacity-50"
                          >
                            Confirm Reject
                          </button>
                          <button
                            type="button"
                            onClick={() => setRejectingId(null)}
                            className="min-h-[36px] rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700"
                          >
                            Cancel
                          </button>
                        </div>
                      </div>
                    )}

                    <div className="mt-4 border-t border-slate-100 pt-3">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <button
                          type="button"
                          aria-expanded={isWhyOpen}
                          onClick={() => setExpandedWhyId(isWhyOpen ? null : p.id)}
                          className="text-xs font-semibold text-sky-700 hover:underline"
                        >
                          {isWhyOpen ? "Hide 'Why this plan' & alternatives" : "Show 'Why this plan' & alternatives"}
                        </button>
                        <button
                          type="button"
                          onClick={() => {
                            setExpandedWhyId(p.id);
                            void handleLoadExplanation(p.id);
                          }}
                          className="inline-flex items-center gap-1 text-xs font-semibold text-slate-700 hover:text-sky-700"
                        >
                          <Sparkles className="h-3.5 w-3.5 text-sky-600" aria-hidden="true" />
                          {explainLoadingId === p.id ? "Explaining..." : "AI Decision Brief"}
                        </button>
                      </div>

                      {isWhyOpen && (
                        <div className="mt-3 space-y-3 rounded-lg border border-slate-200 bg-slate-50/70 p-3 text-xs">
                          <p className="font-medium text-slate-800">{p.reasoning.summary}</p>
                          {p.reasoning.notes && (
                            <p className="rounded bg-white px-2.5 py-1.5 text-slate-700 border border-slate-200">
                              <strong>Officer note:</strong> {p.reasoning.notes}
                            </p>
                          )}

                          <div>
                            <p className="font-semibold uppercase tracking-wide text-slate-500">
                              Alternatives Considered
                            </p>
                            <div className="mt-1.5 grid grid-cols-1 gap-2 md:grid-cols-3">
                              {p.reasoning.alternatives_considered.map((alt) => (
                                <div
                                  key={alt.option}
                                  className={`rounded-lg border p-2.5 ${
                                    alt.selected
                                      ? "border-emerald-300 bg-emerald-50/70"
                                      : "border-slate-200 bg-white"
                                  }`}
                                >
                                  <div className="flex items-center justify-between gap-1">
                                    <span className="font-semibold text-slate-900">{alt.option}</span>
                                    <span
                                      className={`rounded px-1.5 py-0.5 text-[10px] font-bold ${
                                        alt.selected
                                          ? "bg-emerald-700 text-white"
                                          : "bg-slate-200 text-slate-700"
                                      }`}
                                    >
                                      {alt.selected ? "SELECTED" : "REJECTED"}
                                    </span>
                                  </div>
                                  <p className="mt-1 text-slate-700">{alt.reason}</p>
                                  <p className="mt-1 text-[11px] text-slate-500">
                                    Est. ₹{alt.estimated_cost.toLocaleString()} · {alt.lead_time_days}d lead
                                  </p>
                                </div>
                              ))}
                            </div>
                          </div>

                          <div>
                            <p className="font-semibold uppercase tracking-wide text-slate-500">
                              Constraints Verified
                            </p>
                            <ul className="mt-1 grid grid-cols-1 gap-1 sm:grid-cols-2">
                              {p.reasoning.constraints_checked.map((c, idx) => (
                                <li key={idx} className="flex items-start gap-1.5 text-slate-700">
                                  <ShieldCheck className="mt-0.5 h-3.5 w-3.5 shrink-0 text-emerald-600" aria-hidden="true" />
                                  <span>{c}</span>
                                </li>
                              ))}
                            </ul>
                          </div>

                          {aiExp && (
                            <div className="rounded-lg border border-sky-200 bg-white p-3">
                              <div className="flex items-center justify-between gap-2">
                                <span className="inline-flex items-center gap-1.5 font-bold text-slate-900">
                                  <Bot className="h-4 w-4 text-sky-600" aria-hidden="true" />
                                  {aiExp.headline}
                                </span>
                                <span className="text-[11px] text-slate-500">
                                  {aiExp.source === "gemini" ? "Gemini Verified" : "Deterministic Grounded"}
                                </span>
                              </div>
                              <p className="mt-1.5 text-slate-700">{aiExp.recommended_action}</p>
                              <p className="mt-1 text-red-800">{aiExp.risk_if_ignored}</p>
                            </div>
                          )}
                        </div>
                      )}
                    </div>
                  </article>
                );
              })}
            </div>
          )}
        </>
      ) : (
        <div
          tabIndex={0}
          role="region"
          aria-labelledby="audit-caption"
          className="overflow-x-auto rounded-xl border border-slate-200 bg-white shadow-sm"
        >
          <table className="min-w-[780px] w-full border-collapse text-left text-sm">
            <caption id="audit-caption" className="px-4 py-3 text-left text-xs font-medium text-slate-600">
              Audit trail of scenario loads, optimizer runs, and authorized proposal decisions.
            </caption>
            <thead className="border-y border-slate-200 bg-slate-50 text-xs font-semibold uppercase tracking-wide text-slate-700">
              <tr>
                <th scope="col" className="px-4 py-2.5">Timestamp (UTC)</th>
                <th scope="col" className="px-4 py-2.5">Actor</th>
                <th scope="col" className="px-4 py-2.5">Action</th>
                <th scope="col" className="px-4 py-2.5">Target</th>
                <th scope="col" className="px-4 py-2.5">Transition</th>
                <th scope="col" className="px-4 py-2.5">Details</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 text-xs">
              {auditLogs.map((log) => (
                <tr key={log.id} className="hover:bg-slate-50">
                  <td className="px-4 py-3 font-mono text-slate-600">
                    {log.timestamp.replace("T", " ").slice(0, 19)}
                  </td>
                  <td className="px-4 py-3 font-medium text-slate-900">{log.actor}</td>
                  <td className="px-4 py-3 font-mono font-semibold text-sky-900">{log.action}</td>
                  <td className="px-4 py-3 font-mono text-slate-800">
                    {log.entity_type} · {log.entity_id}
                  </td>
                  <td className="px-4 py-3 text-slate-700">
                    {log.previous_status ? `${log.previous_status} → ` : ""}
                    {log.new_status ?? "—"}
                  </td>
                  <td className="max-w-xs truncate px-4 py-3 font-mono text-slate-600">
                    {JSON.stringify(log.details)}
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
