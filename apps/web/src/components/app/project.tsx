"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { FormError } from "@/components/form-error";
import { Button } from "@/components/ui/button";
import {
  canRunPaid,
  formatUsd,
  type Location,
  type Org,
  type PaidEstimate,
  type Project,
  type TrackKeywordsResult,
} from "@/lib/types";
import { useApi } from "@/lib/use-api";

/** The project, its org (for the caller's role) and the supported markets. */
export function useProjectContext(orgId: string, projectId: string) {
  const api = useApi();
  const org = useQuery({ queryKey: ["org", orgId], queryFn: () => api<Org>(`/orgs/${orgId}`) });
  const project = useQuery({
    queryKey: ["project", projectId],
    queryFn: () => api<Project>(`/projects/${projectId}`),
  });
  const locations = useQuery({
    queryKey: ["locations"],
    queryFn: () => api<Location[]>("/locations"),
    staleTime: Infinity,
  });
  return { org, project, locations, canRun: canRunPaid(org.data?.role) };
}

/** `value`, but only after it has stopped changing for `ms` (to avoid an estimate per keystroke). */
export function useDebounced<T>(value: T, ms = 400): T {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => setDebounced(value), ms);
    return () => clearTimeout(timer);
  }, [value, ms]);
  return debounced;
}

/** After a paid call: refresh the budget banner and the usage page. */
export function useRefreshSpend(orgId: string) {
  const queryClient = useQueryClient();
  return () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: ["org", orgId] }),
      queryClient.invalidateQueries({ queryKey: ["usage-summary", orgId] }),
      queryClient.invalidateQueries({ queryKey: ["usage-events", orgId] }),
    ]);
}

/** Country and language pickers limited to markets DataForSEO Labs covers. */
export function MarketPicker({
  locations,
  country,
  language,
  onChange,
  idPrefix,
}: {
  locations: Location[] | undefined;
  country: string;
  language: string;
  onChange: (country: string, language: string) => void;
  idPrefix: string;
}) {
  const languages = locations?.find((l) => l.country_code === country)?.languages ?? [language];
  const select =
    "h-9 rounded-lg border border-input bg-transparent px-2 text-sm outline-none focus-visible:ring-3 focus-visible:ring-ring/50";
  return (
    <div className="flex gap-2">
      <label className="sr-only" htmlFor={`${idPrefix}-country`}>
        Country
      </label>
      <select
        id={`${idPrefix}-country`}
        className={select}
        value={country}
        onChange={(e) => {
          const next = locations?.find((l) => l.country_code === e.target.value);
          onChange(e.target.value, next?.languages.includes(language) ? language : (next?.languages[0] ?? language));
        }}
      >
        {!locations?.some((l) => l.country_code === country) && (
          <option value={country}>{country} (no keyword data)</option>
        )}
        {locations?.map((l) => (
          <option key={l.country_code} value={l.country_code}>
            {l.name}
          </option>
        ))}
      </select>
      <label className="sr-only" htmlFor={`${idPrefix}-language`}>
        Language
      </label>
      <select
        id={`${idPrefix}-language`}
        className={select}
        value={language}
        onChange={(e) => onChange(country, e.target.value)}
      >
        {!languages.includes(language) && <option value={language}>{language}</option>}
        {languages.map((code) => (
          <option key={code} value={code}>
            {code}
          </option>
        ))}
      </select>
    </div>
  );
}

/**
 * The cost of the next run (from ?dry_run=true) and the button that starts it.
 * The button stays disabled until the estimate is known and fits the budget,
 * and while a run is in progress (so a double click cannot pay twice).
 */
export function PaidRunBar({
  estimate,
  estimateError,
  running,
  label,
  disabledReason,
}: {
  estimate: PaidEstimate | undefined;
  estimateError: unknown;
  running: boolean;
  label: string;
  disabledReason?: string | null;
}) {
  const blocked = estimate != null && !estimate.allowed;
  const disabled = running || !estimate || blocked || !!disabledReason;
  return (
    <div className="flex flex-wrap items-center gap-3">
      <Button type="submit" disabled={disabled}>
        {running ? "Running…" : estimate?.cached ? `${label} (saved result)` : label}
      </Button>
      <span className="text-sm text-muted-foreground" aria-live="polite">
        {disabledReason
          ? disabledReason
          : estimateError
            ? null
            : !estimate
              ? "Working out the cost…"
              : estimate.cached
                ? "Already fetched in the last 24 hours: no charge."
                : blocked
                  ? `Costs about ${formatUsd(estimate.estimate_usd)}, but only ${formatUsd(estimate.remaining_usd)} of this month's budget is left.`
                  : `Costs about ${formatUsd(estimate.estimate_usd)}. ${formatUsd(estimate.remaining_usd)} left this month.`}
      </span>
      <FormError error={estimateError} />
    </div>
  );
}

/** Shown after a run: what it actually cost, or that it was free. */
export function CostNote({ cached, cost }: { cached: boolean; cost: string }) {
  return cached ? (
    <span className="rounded-full bg-emerald-100 px-2 py-0.5 text-xs font-medium text-emerald-800 dark:bg-emerald-950 dark:text-emerald-200">
      Saved result, no charge
    </span>
  ) : (
    <span className="text-xs text-muted-foreground">Cost {formatUsd(cost)}</span>
  );
}

/** "Track selected" for result tables. Adding is free; rank checks (M4) are paid. */
export function TrackSelected({
  projectId,
  keywords,
  country,
  language,
  onDone,
}: {
  projectId: string;
  keywords: string[];
  country: string;
  language: string;
  onDone: () => void;
}) {
  const api = useApi();
  const queryClient = useQueryClient();
  const [message, setMessage] = useState<string | null>(null);
  const track = useMutation({
    mutationFn: () =>
      api<TrackKeywordsResult>(`/projects/${projectId}/tracked-keywords`, {
        method: "POST",
        body: JSON.stringify({ keywords, country_code: country, language_code: language }),
      }),
    onSuccess: async (result) => {
      setMessage(
        `${result.added} added to tracking` +
          (result.already_tracked ? `, ${result.already_tracked} already tracked.` : "."),
      );
      await queryClient.invalidateQueries({ queryKey: ["tracked", projectId] });
      onDone();
    },
  });
  return (
    <div className="flex flex-wrap items-center gap-3">
      <Button
        variant="outline"
        size="sm"
        disabled={keywords.length === 0 || track.isPending}
        onClick={() => {
          setMessage(null);
          track.mutate();
        }}
      >
        {track.isPending ? "Adding…" : `Track selected (${keywords.length})`}
      </Button>
      {message && <span className="text-sm text-muted-foreground">{message}</span>}
      <FormError error={track.error} />
    </div>
  );
}

/** Keyword difficulty 0-100 as a small coloured number. */
export function Difficulty({ value }: { value: number | null }) {
  if (value == null) return <span className="text-muted-foreground">–</span>;
  const tone =
    value < 30
      ? "text-emerald-700 dark:text-emerald-400"
      : value < 60
        ? "text-amber-700 dark:text-amber-400"
        : "text-red-700 dark:text-red-400";
  return <span className={`font-medium tabular-nums ${tone}`}>{value}</span>;
}

/** Twelve months of search volume as a tiny bar chart (oldest on the left). */
export function Trend({ months }: { months: { search_volume: number | null }[] }) {
  const values = [...months].reverse().map((m) => m.search_volume ?? 0);
  const max = Math.max(...values, 1);
  if (values.length === 0) return <span className="text-muted-foreground">–</span>;
  return (
    <span className="inline-flex h-5 items-end gap-px" aria-label="Monthly search volume trend">
      {values.map((v, i) => (
        <span
          key={i}
          className="w-1 rounded-sm bg-primary/60"
          style={{ height: `${Math.max(8, (v / max) * 100)}%` }}
        />
      ))}
    </span>
  );
}
