"use client";

import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useParams } from "next/navigation";
import { useState } from "react";
import { FormError } from "@/components/form-error";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { API_BASE_URL } from "@/lib/config";
import { getSupabase } from "@/lib/supabase/client";
import {
  formatUsd,
  type Org,
  type Page,
  type UsageBucket,
  type UsageEvent,
  type UsageSummary,
} from "@/lib/types";
import { useApi } from "@/lib/use-api";

const STATUS_LABEL: Record<UsageEvent["status"], string> = {
  reserved: "In progress",
  settled: "Charged",
  failed: "Failed, not charged",
  failed_billable: "Failed, charged",
  refunded: "Refunded",
};

export function UsageView() {
  const { orgId } = useParams<{ orgId: string }>();
  const api = useApi();
  const org = useQuery({ queryKey: ["org", orgId], queryFn: () => api<Org>(`/orgs/${orgId}`) });
  const summary = useQuery({
    queryKey: ["usage-summary", orgId],
    queryFn: () => api<UsageSummary>(`/orgs/${orgId}/usage/summary`),
  });
  const month = summary.data
    ? new Date(summary.data.month + "T00:00:00Z").toLocaleDateString(undefined, {
        month: "long",
        year: "numeric",
        timeZone: "UTC",
      })
    : "";

  return (
    <>
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">Usage</h1>
          <p className="text-sm text-muted-foreground">
            Paid SEO data and AI calls for this organization{month && `, ${month} (UTC)`}.
          </p>
        </div>
        <ExportButton orgId={orgId} />
      </div>
      <FormError error={org.error ?? summary.error} />
      {summary.data && <BudgetCard summary={summary.data} />}
      {org.data?.role === "owner" && <BudgetForm org={org.data} />}
      {summary.data && (
        <div className="grid gap-6 md:grid-cols-2">
          <Breakdown title="By feature" buckets={summary.data.by_feature} />
          <Breakdown title="By provider" buckets={summary.data.by_provider} />
          <Breakdown
            title="By day"
            buckets={summary.data.by_day}
            className="md:col-span-2"
            emptyText="No spend this month yet."
          />
        </div>
      )}
      <EventsTable orgId={orgId} />
    </>
  );
}

function BudgetCard({ summary }: { summary: UsageSummary }) {
  const budget = Number(summary.budget_usd);
  const spent = Number(summary.spent_usd);
  const reserved = Number(summary.reserved_usd);
  const pct = (n: number) => (budget > 0 ? Math.min(100, (n / budget) * 100) : 100);
  return (
    <section className="flex flex-col gap-3 rounded-xl border p-5" aria-label="Monthly budget">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <p className="text-3xl font-semibold tabular-nums">{formatUsd(spent)}</p>
        <p className="text-sm text-muted-foreground">
          of {formatUsd(budget)} budget
          {reserved > 0 && ` · ${formatUsd(reserved)} held for calls in progress`}
        </p>
      </div>
      <div
        className="flex h-2 overflow-hidden rounded-full bg-muted"
        role="progressbar"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={Math.round(pct(spent + reserved))}
        aria-label="Budget used"
      >
        <div
          className={summary.budget_warning ? "bg-amber-500" : "bg-primary"}
          style={{ width: `${pct(spent)}%` }}
        />
        <div className="bg-primary/40" style={{ width: `${pct(spent + reserved) - pct(spent)}%` }} />
      </div>
      <p className="text-xs text-muted-foreground">
        Owners are emailed at 80% and when one day uses a quarter of the budget. Paid tools stop
        at 100%.
      </p>
    </section>
  );
}

function BudgetForm({ org }: { org: Org }) {
  const api = useApi();
  const queryClient = useQueryClient();
  const [value, setValue] = useState(Number(org.monthly_budget_usd).toString());
  const save = useMutation({
    mutationFn: () =>
      api<Org>(`/orgs/${org.id}`, {
        method: "PATCH",
        body: JSON.stringify({ monthly_budget_usd: Number(value).toFixed(2) }),
      }),
    onSuccess: (updated) => {
      queryClient.setQueryData(["org", org.id], updated);
      void queryClient.invalidateQueries({ queryKey: ["usage-summary", org.id] });
    },
  });
  return (
    <form
      className="flex flex-wrap items-end gap-3"
      onSubmit={(e) => {
        e.preventDefault();
        save.mutate();
      }}
    >
      <div className="flex flex-col gap-1.5">
        <Label htmlFor="budget">Monthly budget (USD)</Label>
        <Input
          id="budget"
          type="number"
          inputMode="decimal"
          min={0}
          max={100000}
          step="0.01"
          required
          className="w-40"
          value={value}
          onChange={(e) => setValue(e.target.value)}
        />
      </div>
      <Button type="submit" variant="outline" disabled={save.isPending}>
        {save.isPending ? "Saving…" : "Save budget"}
      </Button>
      {save.isSuccess && <span className="text-sm text-muted-foreground">Saved.</span>}
      <FormError error={save.error} />
    </form>
  );
}

function Breakdown({
  title,
  buckets,
  className = "",
  emptyText = "Nothing yet.",
}: {
  title: string;
  buckets: UsageBucket[];
  className?: string;
  emptyText?: string;
}) {
  const max = Math.max(...buckets.map((b) => Number(b.usd)), 0);
  return (
    <section className={`flex flex-col gap-3 rounded-xl border p-5 ${className}`}>
      <h2 className="text-sm font-medium">{title}</h2>
      {buckets.length === 0 ? (
        <p className="text-sm text-muted-foreground">{emptyText}</p>
      ) : (
        <ul className="flex flex-col gap-2">
          {buckets.map((b) => (
            <li key={b.key} className="grid grid-cols-[minmax(0,10rem)_1fr_auto] items-center gap-3">
              <span className="truncate text-sm">{label(b.key)}</span>
              <span className="h-2 rounded-full bg-muted">
                <span
                  className="block h-2 rounded-full bg-primary"
                  style={{ width: `${max > 0 ? (Number(b.usd) / max) * 100 : 0}%` }}
                />
              </span>
              <span className="text-sm tabular-nums text-muted-foreground">
                {formatUsd(b.usd)} · {b.calls}
              </span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function label(key: string) {
  if (!key) return "No project";
  return key.replaceAll("_", " ");
}

function EventsTable({ orgId }: { orgId: string }) {
  const api = useApi();
  const [provider, setProvider] = useState("");
  const events = useInfiniteQuery({
    queryKey: ["usage-events", orgId, provider],
    initialPageParam: "",
    queryFn: ({ pageParam }) => {
      const params = new URLSearchParams({ limit: "50" });
      if (pageParam) params.set("cursor", pageParam);
      if (provider) params.set("provider", provider);
      return api<Page<UsageEvent>>(`/orgs/${orgId}/usage?${params}`);
    },
    getNextPageParam: (last) => last.next_cursor ?? undefined,
  });
  const rows = events.data?.pages.flatMap((p) => p.items) ?? [];

  return (
    <section className="flex flex-col gap-3">
      <div className="flex items-center justify-between gap-3">
        <h2 className="text-lg font-semibold">Calls</h2>
        <label className="flex items-center gap-2 text-sm">
          <span className="text-muted-foreground">Provider</span>
          <select
            className="h-8 rounded-lg border bg-background px-2 text-sm"
            value={provider}
            onChange={(e) => setProvider(e.target.value)}
          >
            <option value="">All</option>
            <option value="dataforseo">DataForSEO</option>
            <option value="anthropic">Anthropic</option>
          </select>
        </label>
      </div>
      <FormError error={events.error} />
      <div className="overflow-x-auto rounded-xl border">
        <table className="w-full text-sm">
          <thead className="bg-muted/50 text-left text-muted-foreground">
            <tr>
              <th className="px-4 py-2 font-medium">When</th>
              <th className="px-4 py-2 font-medium">User</th>
              <th className="px-4 py-2 font-medium">Feature</th>
              <th className="px-4 py-2 font-medium">Provider</th>
              <th className="px-4 py-2 font-medium">Status</th>
              <th className="px-4 py-2 text-right font-medium">Cost</th>
            </tr>
          </thead>
          <tbody className="divide-y">
            {rows.map((e) => (
              <tr key={e.id}>
                <td className="px-4 py-2 whitespace-nowrap">
                  {new Date(e.created_at).toLocaleString()}
                </td>
                <td className="max-w-48 truncate px-4 py-2">{e.user_email ?? "System"}</td>
                <td className="px-4 py-2">{label(e.feature)}</td>
                <td className="px-4 py-2">{e.provider}</td>
                <td className="px-4 py-2" title={e.error ?? undefined}>
                  {STATUS_LABEL[e.status]}
                </td>
                <td className="px-4 py-2 text-right tabular-nums">
                  {formatUsd(e.actual_usd ?? e.estimated_usd)}
                </td>
              </tr>
            ))}
            {rows.length === 0 && !events.isPending && (
              <tr>
                <td colSpan={6} className="px-4 py-6 text-center text-muted-foreground">
                  No paid calls yet.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
      {events.hasNextPage && (
        <Button
          variant="outline"
          className="self-center"
          disabled={events.isFetchingNextPage}
          onClick={() => void events.fetchNextPage()}
        >
          {events.isFetchingNextPage ? "Loading…" : "Load more"}
        </Button>
      )}
    </section>
  );
}

/** The CSV needs the auth header, so fetch it and save it as a file. */
function ExportButton({ orgId }: { orgId: string }) {
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  async function download() {
    setBusy(true);
    setError(null);
    try {
      const { data } = await getSupabase().auth.getSession();
      const res = await fetch(`${API_BASE_URL}/orgs/${orgId}/usage/export.csv`, {
        headers: { Authorization: `Bearer ${data.session?.access_token ?? ""}` },
      });
      if (!res.ok) throw new Error("Export failed. Try again.");
      const url = URL.createObjectURL(await res.blob());
      const link = document.createElement("a");
      link.href = url;
      link.download = `usage-${new Date().toISOString().slice(0, 10)}.csv`;
      link.click();
      URL.revokeObjectURL(url);
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="flex flex-col items-end gap-1">
      <Button variant="outline" onClick={() => void download()} disabled={busy}>
        {busy ? "Exporting…" : "Export CSV"}
      </Button>
      <FormError error={error} />
    </div>
  );
}
