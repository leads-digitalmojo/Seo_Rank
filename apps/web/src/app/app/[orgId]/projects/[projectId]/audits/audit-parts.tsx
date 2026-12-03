"use client";

import type { AuditStatus, Severity } from "@/lib/types";

const STATUS_STYLE: Record<AuditStatus, string> = {
  queued: "bg-muted text-muted-foreground",
  running: "bg-blue-100 text-blue-800 dark:bg-blue-950 dark:text-blue-200",
  done: "bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-200",
  failed: "bg-red-100 text-red-800 dark:bg-red-950 dark:text-red-200",
  cancelled: "bg-muted text-muted-foreground",
};
const STATUS_LABEL: Record<AuditStatus, string> = {
  queued: "Waiting to start",
  running: "Crawling",
  done: "Done",
  failed: "Failed",
  cancelled: "Cancelled",
};

// The worker's progress steps (packages/core/audit/job.py): 0-80 crawling pages,
// 80-92 checking links to other sites, then page speed (if chosen) and scoring.
function runningLabel(progress: number): string {
  if (progress < 80) return "Crawling";
  if (progress < 92) return "Checking outside links";
  return "Page speed and scoring";
}

export function AuditStatusBadge({
  status,
  progress = 0,
}: {
  status: AuditStatus;
  progress?: number;
}) {
  const label = status === "running" ? runningLabel(progress) : STATUS_LABEL[status];
  return (
    <span
      className={`rounded-full px-2 py-0.5 text-xs font-medium ${STATUS_STYLE[status]}`}
    >
      {label}
    </span>
  );
}

const SEVERITY_STYLE: Record<Severity, string> = {
  error: "bg-red-100 text-red-800 dark:bg-red-950 dark:text-red-200",
  warning: "bg-amber-100 text-amber-900 dark:bg-amber-950 dark:text-amber-200",
  notice: "bg-sky-100 text-sky-900 dark:bg-sky-950 dark:text-sky-200",
};

export function SeverityBadge({ severity }: { severity: Severity }) {
  return (
    <span
      className={`rounded-full px-2 py-0.5 text-xs font-medium capitalize ${SEVERITY_STYLE[severity]}`}
    >
      {severity}
    </span>
  );
}

export function ProgressBar({
  value,
  className = "",
}: {
  value: number;
  className?: string;
}) {
  return (
    <div
      role="progressbar"
      aria-valuenow={value}
      aria-valuemin={0}
      aria-valuemax={100}
      className={`h-2 overflow-hidden rounded-full bg-muted ${className}`}
    >
      <div
        className="h-full bg-primary transition-[width]"
        style={{ width: `${value}%` }}
      />
    </div>
  );
}

/** Health score 0-100: green from 90, amber from 70, red below. */
export function ScoreBadge({
  score,
  large = false,
}: {
  score: string | null;
  large?: boolean;
}) {
  const size = large ? "size-20 text-2xl" : "size-10 text-sm";
  if (score == null)
    return (
      <span
        className={`grid ${size} shrink-0 place-items-center rounded-full border text-muted-foreground`}
      >
        –
      </span>
    );
  const n = Number(score);
  const tone =
    n >= 90
      ? "border-emerald-500 text-emerald-700 dark:text-emerald-300"
      : n >= 70
        ? "border-amber-500 text-amber-700 dark:text-amber-300"
        : "border-red-500 text-red-700 dark:text-red-300";
  return (
    <span
      className={`grid ${size} shrink-0 place-items-center rounded-full border-4 font-semibold tabular-nums ${tone}`}
      title="Health score out of 100"
    >
      {Math.round(n)}
    </span>
  );
}
