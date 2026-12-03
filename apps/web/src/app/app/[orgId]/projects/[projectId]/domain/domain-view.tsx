"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useParams } from "next/navigation";
import { useState } from "react";
import {
  CostNote,
  Difficulty,
  MarketPicker,
  PaidRunBar,
  TrackSelected,
  useDebounced,
  useProjectContext,
  useRefreshSpend,
} from "@/components/app/project";
import { FormError } from "@/components/form-error";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  formatNumber,
  formatUsd,
  type DomainOverview,
  type DomainOverviewSummary,
  type Page,
  type PaidEstimate,
} from "@/lib/types";
import { useApi } from "@/lib/use-api";

const TOP_LIMITS = [0, 50, 100, 200, 500];
const POSITION_BUCKETS: [string, string][] = [
  ["pos_1", "#1"],
  ["pos_2_3", "2–3"],
  ["pos_4_10", "4–10"],
  ["pos_11_20", "11–20"],
  ["pos_21_30", "21–30"],
  ["pos_31_40", "31–40"],
  ["pos_41_50", "41–50"],
  ["pos_51_60", "51–60"],
  ["pos_61_70", "61–70"],
  ["pos_71_80", "71–80"],
  ["pos_81_90", "81–90"],
  ["pos_91_100", "91–100"],
];

export function DomainView() {
  const { orgId, projectId } = useParams<{ orgId: string; projectId: string }>();
  const api = useApi();
  const queryClient = useQueryClient();
  const refreshSpend = useRefreshSpend(orgId);
  const { project, locations, canRun } = useProjectContext(orgId, projectId);

  const [domain, setDomain] = useState<string | null>(null);
  const [topLimit, setTopLimit] = useState(100);
  const [market, setMarket] = useState<{ country: string; language: string } | null>(null);
  const [overview, setOverview] = useState<DomainOverview | null>(null);

  const target = domain ?? project.data?.domain ?? "";
  const country = market?.country ?? project.data?.country_code ?? "";
  const language = market?.language ?? project.data?.language_code ?? "";
  const body = {
    domain: target.trim(),
    country_code: country,
    language_code: language,
    top_limit: topLimit,
  };
  const debouncedBody = useDebounced(body);
  const estimate = useQuery({
    queryKey: ["domain-estimate", projectId, debouncedBody],
    queryFn: () =>
      api<PaidEstimate>(`/projects/${projectId}/domain-overview?dry_run=true`, {
        method: "POST",
        body: JSON.stringify(debouncedBody),
      }),
    enabled: canRun && !!debouncedBody.domain && !!debouncedBody.country_code,
    retry: false,
  });
  const upToDate = JSON.stringify(body) === JSON.stringify(debouncedBody);

  const fetchOverview = useMutation({
    mutationFn: () =>
      api<DomainOverview>(`/projects/${projectId}/domain-overview`, {
        method: "POST",
        body: JSON.stringify(body),
      }),
    onSuccess: async (result) => {
      setOverview(result);
      await Promise.all([
        refreshSpend(),
        queryClient.invalidateQueries({ queryKey: ["domain-overviews", projectId] }),
        queryClient.invalidateQueries({ queryKey: ["domain-estimate", projectId] }),
      ]);
    },
  });

  return (
    <>
      {canRun ? (
        <form
          className="flex flex-col gap-4 rounded-xl border p-5"
          onSubmit={(e) => {
            e.preventDefault();
            if (!fetchOverview.isPending) fetchOverview.mutate();
          }}
        >
          <div className="flex flex-col gap-2">
            <Label htmlFor="domain">Domain</Label>
            <Input
              id="domain"
              required
              maxLength={253}
              placeholder="example.com"
              value={target}
              onChange={(e) => setDomain(e.target.value)}
            />
            <p className="text-xs text-muted-foreground">
              Your project or a competitor. Covers the whole domain, including subdomains.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-4">
            <MarketPicker
              idPrefix="domain"
              locations={locations.data}
              country={country}
              language={language}
              onChange={(c, l) => setMarket({ country: c, language: l })}
            />
            <label className="flex items-center gap-2 text-sm">
              Top keywords
              <select
                className="h-9 rounded-lg border border-input bg-transparent px-2 text-sm"
                value={topLimit}
                onChange={(e) => setTopLimit(Number(e.target.value))}
              >
                {TOP_LIMITS.map((n) => (
                  <option key={n} value={n}>
                    {n === 0 ? "none (totals only)" : n}
                  </option>
                ))}
              </select>
            </label>
          </div>
          <PaidRunBar
            label="Get overview"
            estimate={upToDate ? estimate.data : undefined}
            estimateError={estimate.error}
            running={fetchOverview.isPending}
            disabledReason={body.domain ? null : "Enter a domain to see the cost."}
          />
          <FormError error={fetchOverview.error} />
        </form>
      ) : (
        <p className="rounded-xl border border-dashed p-5 text-sm text-muted-foreground">
          Your role can view past overviews but not fetch new ones (they cost money).
        </p>
      )}

      {overview && (
        <OverviewResult key={overview.id} overview={overview} projectId={projectId} canTrack={canRun} />
      )}
      <PastOverviews projectId={projectId} activeId={overview?.id} onOpen={setOverview} />
    </>
  );
}

function pagePath(url: string | null): string {
  if (!url) return "–";
  try {
    return new URL(url).pathname;
  } catch {
    return url;
  }
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex flex-col gap-1 rounded-xl border p-4">
      <span className="text-xs text-muted-foreground">{label}</span>
      <span className="text-2xl font-semibold tabular-nums">{value}</span>
    </div>
  );
}

function OverviewResult({
  overview,
  projectId,
  canTrack,
}: {
  overview: DomainOverview;
  projectId: string;
  canTrack: boolean;
}) {
  const d = overview.data;
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const maxBucket = Math.max(1, ...POSITION_BUCKETS.map(([key]) => d.positions[key] ?? 0));

  return (
    <section className="flex flex-col gap-4">
      <div className="flex flex-wrap items-baseline gap-3">
        <h2 className="text-lg font-semibold">{overview.domain}</h2>
        <span className="text-sm text-muted-foreground">
          {overview.country_code} · {overview.language_code} ·{" "}
          {new Date(overview.fetched_at).toLocaleString()}
        </span>
        <CostNote cached={overview.cached} cost={overview.cost_usd} />
      </div>
      {d.note && <p className="text-sm text-amber-700 dark:text-amber-400">{d.note}</p>}
      {!d.has_data ? (
        <p className="rounded-xl border border-dashed p-6 text-center text-sm text-muted-foreground">
          DataForSEO found no organic rankings for this domain in this market.
        </p>
      ) : (
        <>
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <Stat label="Organic traffic / month (est.)" value={formatNumber(d.organic_traffic)} />
            <Stat label="Organic keywords" value={formatNumber(d.organic_keywords)} />
            <Stat label="Paid traffic / month (est.)" value={formatNumber(d.paid_traffic)} />
            <Stat label="Paid keywords" value={formatNumber(d.paid_keywords)} />
          </div>
          <div className="rounded-xl border p-4">
            <h3 className="mb-3 text-sm font-medium">Keywords by Google position</h3>
            <ul className="flex flex-col gap-1.5">
              {POSITION_BUCKETS.map(([key, label]) => {
                const count = d.positions[key] ?? 0;
                return (
                  <li key={key} className="grid grid-cols-[4rem_1fr_4rem] items-center gap-3 text-sm">
                    <span className="text-muted-foreground">{label}</span>
                    <span className="h-2 rounded-full bg-muted">
                      <span
                        className="block h-2 rounded-full bg-primary/70"
                        style={{ width: `${(count / maxBucket) * 100}%` }}
                      />
                    </span>
                    <span className="text-right tabular-nums">{formatNumber(count)}</span>
                  </li>
                );
              })}
            </ul>
          </div>
          {d.top_keywords.length > 0 && (
            <div className="flex flex-col gap-3">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <h3 className="text-sm font-medium">Top keywords by traffic</h3>
                {canTrack && (
                  <TrackSelected
                    projectId={projectId}
                    keywords={[...selected]}
                    country={overview.country_code}
                    language={overview.language_code}
                    onDone={() => setSelected(new Set())}
                  />
                )}
              </div>
              <div className="overflow-x-auto rounded-xl border">
                <table className="w-full text-sm">
                  <thead className="bg-muted/50 text-left text-xs text-muted-foreground">
                    <tr>
                      {canTrack && <th className="w-8 px-3 py-2" />}
                      <th className="px-3 py-2 font-medium">Keyword</th>
                      <th className="px-3 py-2 text-right font-medium">Position</th>
                      <th className="px-3 py-2 text-right font-medium">Volume</th>
                      <th className="px-3 py-2 text-right font-medium">Traffic</th>
                      <th className="px-3 py-2 text-right font-medium">Difficulty</th>
                      <th className="px-3 py-2 font-medium">Page</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y">
                    {d.top_keywords.map((k) => (
                      <tr key={k.keyword} className="hover:bg-muted/30">
                        {canTrack && (
                          <td className="px-3 py-2">
                            <input
                              type="checkbox"
                              aria-label={`Select ${k.keyword}`}
                              checked={selected.has(k.keyword)}
                              onChange={() => {
                                const next = new Set(selected);
                                if (next.has(k.keyword)) next.delete(k.keyword);
                                else next.add(k.keyword);
                                setSelected(next);
                              }}
                            />
                          </td>
                        )}
                        <td className="px-3 py-2 font-medium">{k.keyword}</td>
                        <td className="px-3 py-2 text-right tabular-nums">{k.position ?? "–"}</td>
                        <td className="px-3 py-2 text-right tabular-nums">{formatNumber(k.search_volume)}</td>
                        <td className="px-3 py-2 text-right tabular-nums">{formatNumber(k.traffic)}</td>
                        <td className="px-3 py-2 text-right">
                          <Difficulty value={k.difficulty} />
                        </td>
                        <td className="max-w-64 truncate px-3 py-2 text-muted-foreground" title={k.url ?? ""}>
                          {pagePath(k.url)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </>
      )}
    </section>
  );
}

function PastOverviews({
  projectId,
  activeId,
  onOpen,
}: {
  projectId: string;
  activeId: string | undefined;
  onOpen: (overview: DomainOverview) => void;
}) {
  const api = useApi();
  const list = useQuery({
    queryKey: ["domain-overviews", projectId],
    queryFn: () => api<Page<DomainOverviewSummary>>(`/projects/${projectId}/domain-overviews?limit=50`),
  });
  const open = useMutation({
    mutationFn: (id: string) => api<DomainOverview>(`/domain-overviews/${id}`),
    onSuccess: onOpen,
  });
  if (!list.data?.items.length) return <FormError error={list.error} />;
  return (
    <section className="flex flex-col gap-3">
      <h2 className="text-lg font-semibold">Past overviews</h2>
      <ul className="divide-y rounded-xl border">
        {list.data.items.map((o) => (
          <li key={o.id}>
            <button
              type="button"
              disabled={open.isPending}
              onClick={() => open.mutate(o.id)}
              className={
                "flex w-full flex-wrap items-center justify-between gap-2 px-5 py-3 text-left text-sm hover:bg-muted/30 " +
                (o.id === activeId ? "bg-muted/40" : "")
              }
            >
              <span className="font-medium">{o.domain}</span>
              <span className="text-xs text-muted-foreground tabular-nums">
                {o.country_code} · {o.language_code} · {formatUsd(o.cost_usd)} ·{" "}
                {new Date(o.fetched_at).toLocaleString()}
              </span>
            </button>
          </li>
        ))}
      </ul>
      <FormError error={open.error} />
    </section>
  );
}
