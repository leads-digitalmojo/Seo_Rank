"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useState } from "react";
import {
  useDebounced,
  useProjectContext,
  useRefreshSpend,
} from "@/components/app/project";
import { FormError } from "@/components/form-error";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  formatNumber,
  formatUsd,
  isActiveAudit,
  type Audit,
  type AuditEstimate,
  type Page,
} from "@/lib/types";
import { useApi } from "@/lib/use-api";
import { AuditStatusBadge, ProgressBar, ScoreBadge } from "./audit-parts";

const PAGE_LIMITS = [50, 100, 250, 500, 1000, 2000, 5000];
const LIGHTHOUSE_PAGES = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10];

export function AuditsView() {
  const { orgId, projectId } = useParams<{
    orgId: string;
    projectId: string;
  }>();
  const api = useApi();
  const { canRun } = useProjectContext(orgId, projectId);
  const audits = useQuery({
    queryKey: ["audits", projectId],
    queryFn: () => api<Page<Audit>>(`/projects/${projectId}/audits?limit=50`),
    refetchInterval: (q) =>
      q.state.data?.items.some((a) => isActiveAudit(a.status)) ? 5000 : false,
  });

  return (
    <>
      <p className="text-sm text-muted-foreground">
        Crawls the site like a search engine (up to 2 pages a second, obeying
        robots.txt) and lists what to fix. Crawling is free; optional page-speed
        scores are paid.
      </p>
      {canRun && <StartAudit />}
      <FormError error={audits.error} />
      {audits.data && audits.data.items.length === 0 ? (
        <div className="rounded-xl border border-dashed p-10 text-center text-sm text-muted-foreground">
          No audits yet.
        </div>
      ) : (
        <ul className="divide-y rounded-xl border">
          {audits.data?.items.map((a) => (
            <li key={a.id}>
              <Link
                href={`/app/${orgId}/projects/${projectId}/audits/${a.id}`}
                className="flex flex-wrap items-center gap-x-4 gap-y-2 px-5 py-3 text-sm hover:bg-muted/40"
              >
                <ScoreBadge score={a.score} />
                <span className="min-w-0 flex-1">
                  <span className="block truncate font-medium">
                    {a.start_url}
                  </span>
                  <span className="text-xs text-muted-foreground">
                    {new Date(a.created_at).toLocaleString()} ·{" "}
                    {formatNumber(a.pages_crawled)} pages
                    {a.status === "done" &&
                      ` · ${a.errors} errors, ${a.warnings} warnings, ${a.notices} notices`}
                  </span>
                </span>
                {isActiveAudit(a.status) && (
                  <ProgressBar value={a.progress} className="w-32" />
                )}
                <AuditStatusBadge status={a.status} progress={a.progress} />
              </Link>
            </li>
          ))}
        </ul>
      )}
    </>
  );
}

function StartAudit() {
  const { orgId, projectId } = useParams<{
    orgId: string;
    projectId: string;
  }>();
  const api = useApi();
  const router = useRouter();
  const queryClient = useQueryClient();
  const refreshSpend = useRefreshSpend(orgId);
  const { project } = useProjectContext(orgId, projectId);
  const [startUrl, setStartUrl] = useState("");
  const [maxPages, setMaxPages] = useState(500);
  const [lighthouse, setLighthouse] = useState(false);
  const [lighthousePages, setLighthousePages] = useState(5);
  const body = {
    start_url: startUrl.trim() || null,
    max_pages: maxPages,
    lighthouse_pages: lighthouse ? lighthousePages : 0,
  };
  const debounced = useDebounced(body);
  const estimate = useQuery({
    queryKey: ["audit-estimate", projectId, debounced],
    queryFn: () =>
      api<AuditEstimate>(`/projects/${projectId}/audits?dry_run=true`, {
        method: "POST",
        body: JSON.stringify(debounced),
      }),
    retry: false,
  });
  const start = useMutation({
    mutationFn: () =>
      api<Audit>(`/projects/${projectId}/audits`, {
        method: "POST",
        body: JSON.stringify(body),
      }),
    onSuccess: async (audit) => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["audits", projectId] }),
        refreshSpend(),
      ]);
      router.push(`/app/${orgId}/projects/${projectId}/audits/${audit.id}`);
    },
  });
  const e = estimate.data;
  const fresh = JSON.stringify(debounced) === JSON.stringify(body);

  let note: string;
  if (estimate.isError) note = "";
  else if (!e || !fresh) note = "Checking…";
  else if (e.running) note = "An audit of this project is already running.";
  else if (!e.allowed)
    note = `Page speed costs about ${formatUsd(e.estimate_usd)}, but only ${formatUsd(e.remaining_usd)} of this month's budget is left.`;
  else if (Number(e.estimate_usd) === 0)
    note = `Free. Starts at ${e.start_url}`;
  else
    note = `Page speed for ${e.lighthouse_pages} pages costs about ${formatUsd(e.estimate_usd)}. ${formatUsd(e.remaining_usd)} left this month.`;

  return (
    <form
      className="flex flex-col gap-4 rounded-xl border p-5"
      onSubmit={(ev) => {
        ev.preventDefault();
        start.mutate();
      }}
    >
      <div className="grid gap-4 sm:grid-cols-[1fr_auto]">
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="audit-start">Start page</Label>
          <Input
            id="audit-start"
            placeholder={
              project.data ? `https://${project.data.domain}/` : "https://"
            }
            value={startUrl}
            onChange={(ev) => setStartUrl(ev.target.value)}
          />
        </div>
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="audit-pages">Pages, at most</Label>
          <select
            id="audit-pages"
            className="h-9 rounded-lg border border-input bg-transparent px-2 text-sm"
            value={maxPages}
            onChange={(ev) => setMaxPages(Number(ev.target.value))}
          >
            {PAGE_LIMITS.map((n) => (
              <option key={n} value={n}>
                {formatNumber(n)}
              </option>
            ))}
          </select>
        </div>
      </div>
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <input
          id="audit-lighthouse"
          type="checkbox"
          className="size-4"
          checked={lighthouse}
          onChange={(ev) => setLighthouse(ev.target.checked)}
        />
        <Label htmlFor="audit-lighthouse">
          Also score page speed (Lighthouse, paid) for
        </Label>
        <select
          aria-label="Pages to score"
          className="h-8 rounded-lg border border-input bg-transparent px-2 text-sm disabled:opacity-50"
          value={lighthousePages}
          disabled={!lighthouse}
          onChange={(ev) => setLighthousePages(Number(ev.target.value))}
        >
          {LIGHTHOUSE_PAGES.map((n) => (
            <option key={n} value={n}>
              {n} {n === 1 ? "page" : "pages"}
            </option>
          ))}
        </select>
        <span className="text-xs text-muted-foreground">
          the start page first, then the closest pages
        </span>
      </div>
      <div className="flex flex-wrap items-center gap-3">
        <Button
          type="submit"
          disabled={start.isPending || !e || !fresh || !e.allowed}
        >
          {start.isPending ? "Starting…" : "Start audit"}
        </Button>
        <span className="text-sm text-muted-foreground" aria-live="polite">
          {note}
        </span>
      </div>
      <FormError error={estimate.error ?? start.error} />
    </form>
  );
}
