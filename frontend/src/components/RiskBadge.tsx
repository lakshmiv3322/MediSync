import {
  AlertOctagon,
  AlertTriangle,
  CheckCircle2,
  Clock,
  Edit3,
  Hourglass,
  ShieldAlert,
  XCircle,
} from "lucide-react";

type RiskLevel = "Critical" | "High" | "Medium" | "Low";
type ExpiryClass = "Will-Expire" | "At-Risk" | "Watch" | "Safe";
type ProposalStatus = "Pending" | "Approved" | "Rejected" | "Modified";

const RISK_STYLES: Record<RiskLevel, { classes: string; Icon: typeof AlertOctagon }> = {
  Critical: {
    classes: "bg-red-50 text-red-900 border-red-300 font-semibold",
    Icon: AlertOctagon,
  },
  High: {
    classes: "bg-amber-50 text-amber-900 border-amber-300 font-semibold",
    Icon: AlertTriangle,
  },
  Medium: {
    classes: "bg-sky-50 text-sky-900 border-sky-300 font-medium",
    Icon: Clock,
  },
  Low: {
    classes: "bg-emerald-50 text-emerald-900 border-emerald-300 font-medium",
    Icon: CheckCircle2,
  },
};

export function RiskBadge({ level }: { level: RiskLevel }) {
  const cfg = RISK_STYLES[level] ?? RISK_STYLES.Low;
  const Icon = cfg.Icon;
  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs ${cfg.classes}`}
    >
      <Icon className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
      <span>{level}</span>
    </span>
  );
}

const EXPIRY_STYLES: Record<ExpiryClass, { classes: string; Icon: typeof ShieldAlert }> = {
  "Will-Expire": {
    classes: "bg-red-50 text-red-900 border-red-300 font-semibold",
    Icon: AlertOctagon,
  },
  "At-Risk": {
    classes: "bg-amber-50 text-amber-900 border-amber-300 font-semibold",
    Icon: ShieldAlert,
  },
  Watch: {
    classes: "bg-sky-50 text-sky-900 border-sky-300 font-medium",
    Icon: Hourglass,
  },
  Safe: {
    classes: "bg-emerald-50 text-emerald-900 border-emerald-300 font-medium",
    Icon: CheckCircle2,
  },
};

export function ExpiryBadge({ classification }: { classification: ExpiryClass }) {
  const cfg = EXPIRY_STYLES[classification] ?? EXPIRY_STYLES.Safe;
  const Icon = cfg.Icon;
  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs ${cfg.classes}`}
    >
      <Icon className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
      <span>{classification}</span>
    </span>
  );
}

const STATUS_STYLES: Record<ProposalStatus, { classes: string; Icon: typeof Clock }> = {
  Pending: {
    classes: "bg-amber-50 text-amber-900 border-amber-300 font-semibold",
    Icon: Clock,
  },
  Modified: {
    classes: "bg-sky-50 text-sky-900 border-sky-300 font-semibold",
    Icon: Edit3,
  },
  Approved: {
    classes: "bg-emerald-50 text-emerald-900 border-emerald-300 font-semibold",
    Icon: CheckCircle2,
  },
  Rejected: {
    classes: "bg-slate-100 text-slate-700 border-slate-300 font-medium",
    Icon: XCircle,
  },
};

export function StatusBadge({ status }: { status: ProposalStatus }) {
  const cfg = STATUS_STYLES[status] ?? STATUS_STYLES.Pending;
  const Icon = cfg.Icon;
  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs ${cfg.classes}`}
    >
      <Icon className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
      <span>{status}</span>
    </span>
  );
}

export function TierBadge({ tier }: { tier: number }) {
  const label = tier === 1 ? "Tier 1 (Life-Saving)" : tier === 2 ? "Tier 2 (Important)" : "Tier 3 (Routine)";
  const style =
    tier === 1
      ? "bg-rose-50 text-rose-900 border-rose-200"
      : tier === 2
      ? "bg-amber-50 text-amber-900 border-amber-200"
      : "bg-slate-100 text-slate-700 border-slate-200";
  return (
    <span className={`inline-flex items-center rounded border px-2 py-0.5 text-xs font-medium ${style}`}>
      {label}
    </span>
  );
}
