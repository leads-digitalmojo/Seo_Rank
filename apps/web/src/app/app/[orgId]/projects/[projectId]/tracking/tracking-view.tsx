"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useParams } from "next/navigation";
import { useState } from "react";
import {
  MarketPicker,
  useProjectContext,
  useRefreshSpend,
} from "@/components/app/project";
import { FormError } from "@/components/form-error";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import {
  canManage,
  formatUsd,
  type Page,
  type Project,
  type RankCheck,
  type RankCheckEstimate,
  type RankHistoryPoint,
  type TrackedKeywordRow,
  type TrackKeywordsResult,
} from "@/lib/types";
import { useApi } from "@/lib/use-api";

const DEPTHS = [10, 20, 30, 40, 50, 60, 70, 80, 90, 100];
const POLL_MS = 30_000;

export function TrackingView() {
  const { orgId, projectId } = useParams<{
    orgId: string;
    projectId: string;
  }>();
  const api = useApi();
  const { canRun } = useProjectContext(orgId, projectId);
  const tracked = useQuery({
    queryKey: ["tracked", projectId],
    queryFn: () =>
      api<Page<TrackedKeywordRow>>(
        `/projects/${projectId}/tracked-keywords?limit=200`,
      ),
    // While a check is running, look again every 30 seconds.
    refetchInterval: (q) =>
      q.state.data?.items.some((k) => k.pending) ? POLL_MS : false,
  });

  return (
    <>
      <p className="text-sm text-muted-foreground">
        Positions in Google for the keywords this project follows. Every keyword
        is checked once a day (around 02:00 UTC); each check is a paid call.
      </p>
      <RankCheckBar />
      {canRun && <AddKeywords />}
      <FormError error={tracked.error} />
      {tracked.data && tracked.data.items.length === 0 ? (
        <div className="rounded-xl border border-dashed p-10 text-center text-sm text-muted-foreground">
          No tracked keywords yet. Add some here, or select them in keyword
          research.
        </div>
      ) : (
        <div className="overflow-x-auto rounded-xl border">
          <table className="w-full text-sm">
            <thead className="border-b bg-muted/40 text-left text-xs text-muted-foreground">
              <tr>
                <th className="px-4 py-2 font-medium">Keyword</th>
                <th className="px-4 py-2 font-medium">Position</th>
                <th className="px-4 py-2 font-medium">Change</th>
                <th className="px-4 py-2 font-medium">Ranking page</th>
                <th className="px-4 py-2 font-medium">Last checked</th>
                <th className="px-4 py-2" />
              </tr>
            </thead>
            <tbody className="divide-y">
              {tracked.data?.items.map((k) => (
                <TrackedRow key={k.id} keyword={k} canStop={canRun} />
              ))}
            </tbody>
          </table>
        </div>
      )}
      {tracked.data?.next_cursor && (
        <p className="text-xs text-muted-foreground">Showing the newest 200.</p>
      )}
      <PastChecks />
    </>
  );
}

/** "Check now" with its cost, and the depth setting for owners and admins. */
function RankCheckBar() {
  const { orgId, projectId } = useParams<{
    orgId: string;
    projectId: string;
  }>();
  const api = useApi();
  const queryClient = useQueryClient();
  const refreshSpend = useRefreshSpend(orgId);
  const { org, project, canRun } = useProjectContext(orgId, projectId);
  const estimate = useQuery({
    queryKey: ["rank-estimate", projectId],
    queryFn: () =>
      api<RankCheckEstimate>(
        `/projects/${projectId}/rank-checks?dry_run=true`,
        { method: "POST" },
      ),
    enabled: canRun,
    refetchInterval: (q) => (q.state.data?.running ? POLL_MS : false),
  });
  const refresh = () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: ["rank-estimate", projectId] }),
      queryClient.invalidateQueries({ queryKey: ["tracked", projectId] }),
      queryClient.invalidateQueries({ queryKey: ["rank-checks", projectId] }),
    ]);
  const run = useMutation({
    mutationFn: () =>
      api<RankCheck>(`/projects/${projectId}/rank-checks`, { method: "POST" }),
    onSuccess: () => Promise.all([refresh(), refreshSpend()]),
  });
  const setDepth = useMutation({
    mutationFn: (depth: number) =>
      api<Project>(`/projects/${projectId}`, {
        method: "PATCH",
        body: JSON.stringify({ rank_depth: depth }),
      }),
    onSuccess: (updated) => {
      queryClient.setQueryData(["project", projectId], updated);
      return refresh();
    },
  });

  const e = estimate.data;
  const depth = project.data?.rank_depth ?? e?.depth;
  let note: string | null = null;
  if (e) {
    if (e.running)
      note =
        "A check is running. Results usually arrive within 10 to 30 minutes.";
    else if (e.keyword_count === 0) note = "Track some keywords first.";
    else if (!e.allowed)
      note = `Costs about ${formatUsd(e.estimate_usd)}, but only ${formatUsd(e.remaining_usd)} of this month's budget is left.`;
    else
      note = `Checks ${e.keyword_count} keyword${e.keyword_count === 1 ? "" : "s"} for about ${formatUsd(e.estimate_usd)}. ${formatUsd(e.remaining_usd)} left this month.`;
  }

  return (
    <div className="flex flex-col gap-3 rounded-xl border p-5">
      <div className="flex flex-wrap items-center gap-3">
        {canRun && (
          <Button
            disabled={!e || !e.allowed || run.isPending}
            onClick={() => run.mutate()}
          >
            {run.isPending ? "Starting…" : "Check now"}
          </Button>
        )}
        <span className="text-sm text-muted-foreground" aria-live="polite">
          {canRun ? (note ?? "Working out the cost…") : null}
        </span>
      </div>
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <Label htmlFor="rank-depth">Look for the site in Google&apos;s</Label>
        {canManage(org.data?.role) ? (
          <select
            id="rank-depth"
            className="h-9 rounded-lg border border-input bg-transparent px-2 text-sm"
            value={depth ?? 30}
            disabled={setDepth.isPending || !project.data}
            onChange={(ev) => setDepth.mutate(Number(ev.target.value))}
          >
            {DEPTHS.map((d) => (
              <option key={d} value={d}>
                top {d}
              </option>
            ))}
          </select>
        ) : (
          <span id="rank-depth" className="font-medium">
            top {depth ?? "…"}
          </span>
        )}
        <span className="text-xs text-muted-foreground">
          Deeper checks cost more per keyword. A site outside this range shows
          as &quot;not in top {depth ?? "…"}&quot;.
        </span>
      </div>
      <FormError error={estimate.error ?? run.error ?? setDepth.error} />
    </div>
  );
}

function TrackedRow({
  keyword,
  canStop,
}: {
  keyword: TrackedKeywordRow;
  canStop: boolean;
}) {
  const api = useApi();
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);
  const stop = useMutation({
    mutationFn: () =>
      api<void>(`/tracked-keywords/${keyword.id}`, { method: "DELETE" }),
    onSuccess: () =>
      Promise.all([
        queryClient.invalidateQueries({
          queryKey: ["tracked", keyword.project_id],
        }),
        queryClient.invalidateQueries({
          queryKey: ["rank-estimate", keyword.project_id],
        }),
      ]),
  });
  return (
    <>
      <tr className="align-top">
        <td className="px-4 py-3">
          <div className="font-medium">{keyword.keyword}</div>
          <div className="text-xs text-muted-foreground">
            {keyword.country_code} · {keyword.language_code} · {keyword.device}
          </div>
        </td>
        <td className="px-4 py-3 tabular-nums">
          <Position row={keyword} />
        </td>
        <td className="px-4 py-3 tabular-nums">
          <Change
            now={keyword.position}
            before={keyword.previous_position}
            checked={!!keyword.checked_at}
          />
        </td>
        <td className="max-w-xs px-4 py-3">
          {keyword.url ? (
            <a
              href={keyword.url}
              target="_blank"
              rel="noreferrer noopener"
              className="block truncate text-xs underline-offset-2 hover:underline"
              title={keyword.url}
            >
              {keyword.url.replace(/^https?:\/\//, "")}
            </a>
          ) : (
            <span className="text-xs text-muted-foreground">-</span>
          )}
        </td>
        <td className="px-4 py-3 text-xs text-muted-foreground">
          {keyword.checked_at
            ? new Date(keyword.checked_at).toLocaleString()
            : "Never"}
        </td>
        <td className="px-4 py-3 text-right whitespace-nowrap">
          <Button
            variant="ghost"
            size="sm"
            onClick={() => setOpen((o) => !o)}
            aria-expanded={open}
          >
            {open ? "Hide history" : "History"}
          </Button>
          {canStop && (
            <Button
              variant="ghost"
              size="sm"
              disabled={stop.isPending}
              onClick={() => stop.mutate()}
            >
              Stop tracking
            </Button>
          )}
          <FormError error={stop.error} />
        </td>
      </tr>
      {open && (
        <tr>
          <td colSpan={6} className="bg-muted/20 px-4 py-4">
            <History trackedId={keyword.id} />
          </td>
        </tr>
      )}
    </>
  );
}

function Position({ row }: { row: TrackedKeywordRow }) {
  if (row.pending && !row.checked_at)
    return <span className="text-muted-foreground">Checking…</span>;
  if (!row.checked_at)
    return <span className="text-muted-foreground">Not checked yet</span>;
  return (
    <span className="flex items-center gap-2">
      {row.position != null ? (
        <span className="font-semibold">{row.position}</span>
      ) : (
        <span className="text-muted-foreground">Not in top {row.depth}</span>
      )}
      {row.pending && (
        <span className="text-xs text-muted-foreground">(checking again…)</span>
      )}
    </span>
  );
}

/** Positive = moved up (a smaller position number is better). */
function Change({
  now,
  before,
  checked,
}: {
  now: number | null;
  before: number | null;
  checked: boolean;
}) {
  if (!checked) return null;
  if (now != null && before == null)
    return (
      <span className="text-xs text-emerald-700 dark:text-emerald-400">
        New
      </span>
    );
  if (now == null && before != null)
    return <span className="text-xs text-red-700 dark:text-red-400">Lost</span>;
  if (now == null || before == null)
    return <span className="text-xs text-muted-foreground">-</span>;
  const diff = before - now;
  if (diff === 0)
    return <span className="text-xs text-muted-foreground">No change</span>;
  return diff > 0 ? (
    <span className="text-xs font-medium text-emerald-700 dark:text-emerald-400">
      ▲ {diff}
    </span>
  ) : (
    <span className="text-xs font-medium text-red-700 dark:text-red-400">
      ▼ {-diff}
    </span>
  );
}

function History({ trackedId }: { trackedId: string }) {
  const api = useApi();
  const [days, setDays] = useState(30);
  const history = useQuery({
    queryKey: ["rank-history", trackedId, days],
    queryFn: () =>
      api<RankHistoryPoint[]>(
        `/tracked-keywords/${trackedId}/history?days=${days}`,
      ),
  });
  return (
    <div className="flex flex-col gap-3">
      <div className="flex items-center gap-2 text-xs">
        {[30, 90, 365].map((d) => (
          <Button
            key={d}
            size="sm"
            variant={d === days ? "secondary" : "ghost"}
            onClick={() => setDays(d)}
          >
            {d} days
          </Button>
        ))}
      </div>
      <FormError error={history.error} />
      {history.data && history.data.length === 0 && (
        <p className="text-sm text-muted-foreground">
          No checks in this period yet.
        </p>
      )}
      {history.data && history.data.length > 0 && (
        <RankChart points={history.data} />
      )}
    </div>
  );
}

/**
 * Position over time. Position 1 is at the top; checks where the site was
 * outside the checked depth are drawn as hollow dots on the bottom line.
 */
function RankChart({ points }: { points: RankHistoryPoint[] }) {
  const W = 640;
  const H = 180;
  const pad = { left: 32, right: 12, top: 10, bottom: 22 };
  const floor = Math.max(...points.map((p) => p.depth), 10) + 1; // "not ranked" line
  const times = points.map((p) => new Date(p.checked_at).getTime());
  const t0 = Math.min(...times);
  const t1 = Math.max(...times);
  const x = (t: number) =>
    pad.left +
    (t1 === t0
      ? (W - pad.left - pad.right) / 2
      : ((t - t0) / (t1 - t0)) * (W - pad.left - pad.right));
  const y = (pos: number) =>
    pad.top + ((pos - 1) / (floor - 1)) * (H - pad.top - pad.bottom);
  const ticks = [1, 10, 20, 50, 100].filter((t) => t < floor);

  // Break the line where the site was not ranked.
  const segments: string[] = [];
  let current: string[] = [];
  points.forEach((p, i) => {
    if (p.position == null) {
      if (current.length) segments.push(current.join(" "));
      current = [];
    } else {
      current.push(
        `${current.length ? "L" : "M"}${x(times[i]).toFixed(1)},${y(p.position).toFixed(1)}`,
      );
    }
  });
  if (current.length) segments.push(current.join(" "));

  return (
    <svg
      viewBox={`0 0 ${W} ${H}`}
      className="w-full max-w-2xl text-foreground"
      role="img"
      aria-label={`Rank history: ${points.length} checks, latest ${points.at(-1)?.position ?? "not ranked"}`}
    >
      {ticks.map((t) => (
        <g key={t}>
          <line
            x1={pad.left}
            x2={W - pad.right}
            y1={y(t)}
            y2={y(t)}
            className="stroke-muted"
            strokeWidth={1}
          />
          <text
            x={pad.left - 6}
            y={y(t) + 3}
            textAnchor="end"
            className="fill-muted-foreground text-[10px]"
          >
            {t}
          </text>
        </g>
      ))}
      <text
        x={pad.left - 6}
        y={y(floor) + 3}
        textAnchor="end"
        className="fill-muted-foreground text-[10px]"
      >
        –
      </text>
      <line
        x1={pad.left}
        x2={W - pad.right}
        y1={y(floor)}
        y2={y(floor)}
        className="stroke-muted"
        strokeDasharray="3 3"
      />
      {segments.map((d) => (
        <path key={d} d={d} fill="none" stroke="currentColor" strokeWidth={2} />
      ))}
      {points.map((p, i) => (
        <circle
          key={p.checked_at}
          cx={x(times[i])}
          cy={y(p.position ?? floor)}
          r={3.5}
          className={
            p.position == null
              ? "fill-background stroke-muted-foreground"
              : "fill-foreground"
          }
        >
          <title>
            {new Date(p.checked_at).toLocaleDateString()}:{" "}
            {p.position != null
              ? `position ${p.position}`
              : `not in top ${p.depth}`}
          </title>
        </circle>
      ))}
      <text
        x={pad.left}
        y={H - 6}
        className="fill-muted-foreground text-[10px]"
      >
        {new Date(t0).toLocaleDateString()}
      </text>
      <text
        x={W - pad.right}
        y={H - 6}
        textAnchor="end"
        className="fill-muted-foreground text-[10px]"
      >
        {new Date(t1).toLocaleDateString()}
      </text>
    </svg>
  );
}

function PastChecks() {
  const { projectId } = useParams<{ projectId: string }>();
  const api = useApi();
  const list = useQuery({
    queryKey: ["rank-checks", projectId],
    queryFn: () =>
      api<Page<RankCheck>>(`/projects/${projectId}/rank-checks?limit=10`),
    refetchInterval: (q) =>
      q.state.data?.items.some((c) => c.status === "running") ? POLL_MS : false,
  });
  if (!list.data || list.data.items.length === 0) return null;
  return (
    <section className="flex flex-col gap-2">
      <h2 className="text-sm font-medium">Recent checks</h2>
      <ul className="divide-y rounded-xl border text-sm">
        {list.data.items.map((c) => (
          <li
            key={c.id}
            className="flex flex-wrap items-center justify-between gap-2 px-4 py-2"
          >
            <span>
              {new Date(c.submitted_at).toLocaleString()} ·{" "}
              {c.trigger === "manual" ? "Check now" : "Daily"} ·{" "}
              {c.keyword_count} keywords · top {c.depth}
            </span>
            <span className="flex items-center gap-3 text-xs text-muted-foreground">
              {c.status === "running"
                ? "Running"
                : c.status === "failed"
                  ? `Failed${c.error ? `: ${c.error}` : ""}`
                  : "Done"}
              <span>Cost {formatUsd(c.cost_usd)}</span>
            </span>
          </li>
        ))}
      </ul>
      <FormError error={list.error} />
    </section>
  );
}

function AddKeywords() {
  const { orgId, projectId } = useParams<{
    orgId: string;
    projectId: string;
  }>();
  const api = useApi();
  const queryClient = useQueryClient();
  const { project, locations } = useProjectContext(orgId, projectId);
  const [text, setText] = useState("");
  const [market, setMarket] = useState<{
    country: string;
    language: string;
  } | null>(null);
  const [device, setDevice] = useState<"desktop" | "mobile">("desktop");
  const [message, setMessage] = useState<string | null>(null);
  const country = market?.country ?? project.data?.country_code ?? "";
  const language = market?.language ?? project.data?.language_code ?? "";
  const keywords = text
    .split("\n")
    .map((k) => k.trim())
    .filter(Boolean);

  const add = useMutation({
    mutationFn: () =>
      api<TrackKeywordsResult>(`/projects/${projectId}/tracked-keywords`, {
        method: "POST",
        body: JSON.stringify({
          keywords,
          country_code: country,
          language_code: language,
          device,
        }),
      }),
    onSuccess: async (result) => {
      setText("");
      setMessage(
        `${result.added} added` +
          (result.already_tracked
            ? `, ${result.already_tracked} already tracked.`
            : "."),
      );
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["tracked", projectId] }),
        queryClient.invalidateQueries({
          queryKey: ["rank-estimate", projectId],
        }),
      ]);
    },
  });

  return (
    <form
      className="flex flex-col gap-3 rounded-xl border p-5"
      onSubmit={(e) => {
        e.preventDefault();
        setMessage(null);
        add.mutate();
      }}
    >
      <Label htmlFor="track-keywords">
        Keywords to track (one per line, up to 100)
      </Label>
      <textarea
        id="track-keywords"
        rows={4}
        className="rounded-lg border border-input bg-transparent px-3 py-2 text-sm outline-none focus-visible:ring-3 focus-visible:ring-ring/50"
        value={text}
        onChange={(e) => setText(e.target.value)}
      />
      <div className="flex flex-wrap items-center gap-3">
        <MarketPicker
          idPrefix="track"
          locations={locations.data}
          country={country}
          language={language}
          onChange={(c, l) => setMarket({ country: c, language: l })}
        />
        <select
          aria-label="Device"
          className="h-9 rounded-lg border border-input bg-transparent px-2 text-sm"
          value={device}
          onChange={(e) => setDevice(e.target.value as "desktop" | "mobile")}
        >
          <option value="desktop">Desktop</option>
          <option value="mobile">Mobile</option>
        </select>
        <Button
          type="submit"
          disabled={
            add.isPending || keywords.length === 0 || keywords.length > 100
          }
        >
          {add.isPending ? "Adding…" : "Add"}
        </Button>
        {message && (
          <span className="text-sm text-muted-foreground">{message}</span>
        )}
      </div>
      <FormError error={add.error} />
    </form>
  );
}
