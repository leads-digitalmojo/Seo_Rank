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
  Trend,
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
  type Page,
  type PaidEstimate,
  type ResearchRun,
  type ResearchRunSummary,
} from "@/lib/types";
import { useApi } from "@/lib/use-api";

const LIMITS = [50, 100, 200, 500, 1000];

export function KeywordsView() {
  const { orgId, projectId } = useParams<{ orgId: string; projectId: string }>();
  const api = useApi();
  const queryClient = useQueryClient();
  const refreshSpend = useRefreshSpend(orgId);
  const { project, locations, canRun } = useProjectContext(orgId, projectId);

  const [seed, setSeed] = useState("");
  const [limit, setLimit] = useState(100);
  const [market, setMarket] = useState<{ country: string; language: string } | null>(null);
  const [exactVolume, setExactVolume] = useState(false);
  const [run, setRun] = useState<ResearchRun | null>(null);

  const country = market?.country ?? project.data?.country_code ?? "";
  const language = market?.language ?? project.data?.language_code ?? "";
  const body = {
    seed: seed.trim(),
    limit,
    country_code: country,
    language_code: language,
    exact_volume: exactVolume,
  };
  const debouncedBody = useDebounced(body);
  const estimate = useQuery({
    queryKey: ["research-estimate", projectId, debouncedBody],
    queryFn: () =>
      api<PaidEstimate>(`/projects/${projectId}/keywords/research?dry_run=true`, {
        method: "POST",
        body: JSON.stringify(debouncedBody),
      }),
    enabled: canRun && !!debouncedBody.seed && !!debouncedBody.country_code,
    retry: false,
  });
  const upToDate = JSON.stringify(body) === JSON.stringify(debouncedBody);

  const research = useMutation({
    mutationFn: () =>
      api<ResearchRun>(`/projects/${projectId}/keywords/research`, {
        method: "POST",
        body: JSON.stringify(body),
      }),
    onSuccess: async (result) => {
      setRun(result);
      await Promise.all([
        refreshSpend(),
        queryClient.invalidateQueries({ queryKey: ["research-runs", projectId] }),
        queryClient.invalidateQueries({ queryKey: ["research-estimate", projectId] }),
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
            if (!research.isPending) research.mutate();
          }}
        >
          <div className="flex flex-col gap-2">
            <Label htmlFor="seed">Seed keyword</Label>
            <Input
              id="seed"
              required
              maxLength={200}
              placeholder="for example: running shoes"
              value={seed}
              onChange={(e) => setSeed(e.target.value)}
            />
          </div>
          <div className="flex flex-wrap items-center gap-4">
            <MarketPicker
              idPrefix="research"
              locations={locations.data}
              country={country}
              language={language}
              onChange={(c, l) => setMarket({ country: c, language: l })}
            />
            <label className="flex items-center gap-2 text-sm">
              Results
              <select
                className="h-9 rounded-lg border border-input bg-transparent px-2 text-sm"
                value={limit}
                onChange={(e) => setLimit(Number(e.target.value))}
              >
                {LIMITS.map((n) => (
                  <option key={n} value={n}>
                    {n}
                  </option>
                ))}
              </select>
            </label>
            <label className="flex items-center gap-2 text-sm">
              <input
                type="checkbox"
                checked={exactVolume}
                onChange={(e) => setExactVolume(e.target.checked)}
              />
              Add Google Ads volume (one extra request, costs more)
            </label>
          </div>
          <PaidRunBar
            label="Find keywords"
            estimate={upToDate ? estimate.data : undefined}
            estimateError={estimate.error}
            running={research.isPending}
            disabledReason={body.seed ? null : "Enter a seed keyword to see the cost."}
          />
          <FormError error={research.error} />
        </form>
      ) : (
        <p className="rounded-xl border border-dashed p-5 text-sm text-muted-foreground">
          Your role can view past research but not run new searches (they cost money).
        </p>
      )}

      {run && <RunResults key={run.id} run={run} projectId={projectId} canTrack={canRun} />}
      <PastRuns projectId={projectId} activeId={run?.id} onOpen={setRun} />
    </>
  );
}

function RunResults({
  run,
  projectId,
  canTrack,
}: {
  run: ResearchRun;
  projectId: string;
  canTrack: boolean;
}) {
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const toggle = (keyword: string) => {
    const next = new Set(selected);
    if (next.has(keyword)) next.delete(keyword);
    else next.add(keyword);
    setSelected(next);
  };
  const allSelected = run.results.length > 0 && selected.size === run.results.length;

  return (
    <section className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-baseline gap-3">
          <h2 className="text-lg font-semibold">“{run.seed}”</h2>
          <span className="text-sm text-muted-foreground">
            {run.result_count} ideas
            {run.total_count != null && ` of ${formatNumber(run.total_count)}`} · {run.country_code}{" "}
            · {run.language_code} · {new Date(run.created_at).toLocaleString()}
          </span>
          <CostNote cached={run.cached} cost={run.cost_usd} />
        </div>
        {canTrack && (
          <TrackSelected
            projectId={projectId}
            keywords={[...selected]}
            country={run.country_code}
            language={run.language_code}
            onDone={() => setSelected(new Set())}
          />
        )}
      </div>
      {run.note && <p className="text-sm text-amber-700 dark:text-amber-400">{run.note}</p>}
      {run.results.length === 0 ? (
        <p className="rounded-xl border border-dashed p-6 text-center text-sm text-muted-foreground">
          DataForSEO has no keyword ideas for this seed in this market. Try a broader seed.
        </p>
      ) : (
        <div className="overflow-x-auto rounded-xl border">
          <table className="w-full text-sm">
            <thead className="bg-muted/50 text-left text-xs text-muted-foreground">
              <tr>
                {canTrack && (
                  <th className="w-8 px-3 py-2">
                    <input
                      type="checkbox"
                      aria-label="Select all"
                      checked={allSelected}
                      onChange={() =>
                        setSelected(allSelected ? new Set() : new Set(run.results.map((r) => r.keyword)))
                      }
                    />
                  </th>
                )}
                <th className="px-3 py-2 font-medium">Keyword</th>
                <th className="px-3 py-2 text-right font-medium">Volume</th>
                {run.exact_volume && <th className="px-3 py-2 text-right font-medium">Google Ads</th>}
                <th className="px-3 py-2 font-medium">Trend</th>
                <th className="px-3 py-2 text-right font-medium">Difficulty</th>
                <th className="px-3 py-2 text-right font-medium">CPC</th>
                <th className="px-3 py-2 font-medium">Competition</th>
                <th className="px-3 py-2 font-medium">Intent</th>
              </tr>
            </thead>
            <tbody className="divide-y">
              {run.results.map((r) => (
                <tr key={r.keyword} className="hover:bg-muted/30">
                  {canTrack && (
                    <td className="px-3 py-2">
                      <input
                        type="checkbox"
                        aria-label={`Select ${r.keyword}`}
                        checked={selected.has(r.keyword)}
                        onChange={() => toggle(r.keyword)}
                      />
                    </td>
                  )}
                  <td className="px-3 py-2 font-medium">{r.keyword}</td>
                  <td className="px-3 py-2 text-right tabular-nums">{formatNumber(r.search_volume)}</td>
                  {run.exact_volume && (
                    <td className="px-3 py-2 text-right tabular-nums">
                      {formatNumber(r.ads_search_volume)}
                    </td>
                  )}
                  <td className="px-3 py-2">
                    <Trend months={r.trend} />
                  </td>
                  <td className="px-3 py-2 text-right">
                    <Difficulty value={r.difficulty} />
                  </td>
                  <td className="px-3 py-2 text-right tabular-nums">
                    {r.cpc == null ? "–" : `$${r.cpc.toFixed(2)}`}
                  </td>
                  <td className="px-3 py-2 text-muted-foreground">
                    {r.competition_level?.toLowerCase() ?? "–"}
                  </td>
                  <td className="px-3 py-2 text-muted-foreground">{r.intent ?? "–"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

function PastRuns({
  projectId,
  activeId,
  onOpen,
}: {
  projectId: string;
  activeId: string | undefined;
  onOpen: (run: ResearchRun) => void;
}) {
  const api = useApi();
  const runs = useQuery({
    queryKey: ["research-runs", projectId],
    queryFn: () => api<Page<ResearchRunSummary>>(`/projects/${projectId}/keywords/research?limit=50`),
  });
  const open = useMutation({
    mutationFn: (id: string) => api<ResearchRun>(`/keyword-research/${id}`),
    onSuccess: onOpen,
  });
  if (!runs.data?.items.length) return <FormError error={runs.error} />;
  return (
    <section className="flex flex-col gap-3">
      <h2 className="text-lg font-semibold">Past research</h2>
      <ul className="divide-y rounded-xl border">
        {runs.data.items.map((r) => (
          <li key={r.id}>
            <button
              type="button"
              disabled={open.isPending}
              onClick={() => open.mutate(r.id)}
              className={
                "flex w-full flex-wrap items-center justify-between gap-2 px-5 py-3 text-left text-sm hover:bg-muted/30 " +
                (r.id === activeId ? "bg-muted/40" : "")
              }
            >
              <span className="font-medium">{r.seed}</span>
              <span className="text-xs text-muted-foreground tabular-nums">
                {r.result_count} ideas · {r.country_code} · {r.language_code}
                {r.exact_volume && " · Google Ads volume"} · {formatUsd(r.cost_usd)} ·{" "}
                {new Date(r.created_at).toLocaleString()}
              </span>
            </button>
          </li>
        ))}
      </ul>
      <FormError error={open.error} />
    </section>
  );
}
