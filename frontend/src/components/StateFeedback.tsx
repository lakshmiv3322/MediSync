import { AlertCircle, Inbox, Loader2, RefreshCw } from "lucide-react";
import type { ReactNode } from "react";

export function LoadingState({ label = "Loading supply intelligence..." }: { label?: string }) {
  return (
    <div className="flex flex-col items-center justify-center rounded-xl border border-slate-200 bg-white p-12 text-center shadow-sm">
      <Loader2 className="h-8 w-8 animate-spin text-sky-600" aria-hidden="true" />
      <p className="mt-3 text-sm font-medium text-slate-700">{label}</p>
    </div>
  );
}

export function ErrorState({
  message,
  onRetry,
}: {
  message: string;
  onRetry?: () => void;
}) {
  return (
    <div
      role="alert"
      className="flex flex-col items-start justify-between gap-4 rounded-xl border border-red-300 bg-red-50 p-5 text-red-900 sm:flex-row sm:items-center"
    >
      <div className="flex items-start gap-3">
        <AlertCircle className="mt-0.5 h-5 w-5 shrink-0 text-red-700" aria-hidden="true" />
        <div>
          <p className="text-sm font-semibold">Unable to complete request</p>
          <p className="mt-0.5 text-sm text-red-800">{message}</p>
        </div>
      </div>
      {onRetry && (
        <button
          type="button"
          onClick={onRetry}
          className="inline-flex min-h-[36px] items-center gap-1.5 rounded-lg border border-red-300 bg-white px-3 py-1.5 text-sm font-medium text-red-800 hover:bg-red-100"
        >
          <RefreshCw className="h-4 w-4" aria-hidden="true" />
          Retry
        </button>
      )}
    </div>
  );
}

export function EmptyState({
  title,
  description,
  action,
}: {
  title: string;
  description: string;
  action?: ReactNode;
}) {
  return (
    <div className="flex flex-col items-center justify-center rounded-xl border border-dashed border-slate-300 bg-white p-10 text-center">
      <Inbox className="h-9 w-9 text-slate-400" aria-hidden="true" />
      <h3 className="mt-3 text-sm font-semibold text-slate-900">{title}</h3>
      <p className="mt-1 max-w-md text-sm text-slate-600">{description}</p>
      {action && <div className="mt-4">{action}</div>}
    </div>
  );
}

export function KpiCard({
  label,
  value,
  subtext,
  tone = "neutral",
  icon,
}: {
  label: string;
  value: string | number;
  subtext?: string;
  tone?: "critical" | "warning" | "positive" | "info" | "neutral";
  icon?: ReactNode;
}) {
  const toneBorder =
    tone === "critical"
      ? "border-l-4 border-l-red-600"
      : tone === "warning"
      ? "border-l-4 border-l-amber-500"
      : tone === "positive"
      ? "border-l-4 border-l-emerald-600"
      : tone === "info"
      ? "border-l-4 border-l-sky-600"
      : "border-l-4 border-l-slate-400";

  return (
    <div
      className={`rounded-xl border border-slate-200 bg-white p-4 shadow-sm ${toneBorder}`}
    >
      <div className="flex items-center justify-between gap-2">
        <p className="text-xs font-semibold uppercase tracking-wide text-slate-600">{label}</p>
        {icon}
      </div>
      <p className="mt-2 text-2xl font-bold tracking-tight text-slate-900">{value}</p>
      {subtext && <p className="mt-1 text-xs text-slate-600">{subtext}</p>}
    </div>
  );
}
