"use client";

import {
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";
import { useProjectContext } from "@/components/app/project";
import { FormError } from "@/components/form-error";
import { Button } from "@/components/ui/button";
import {
  formatNumber,
  formatUsd,
  isActiveAudit,
  type Audit,
  type AuditIssue,
  type AuditIssueSummary,
  type AuditLighthouse,
  type AuditPageDetail,
  type AuditPageRow,
  type Page,
  type Severity,
} from "@/lib/types";
import { useApi } from "@/lib/use-api";
import {
  AuditStatusBadge,
  ProgressBar,
  ScoreBadge,
  SeverityBadge,
} from "../audit-parts";

type Tab = "issues" | "pages" | "speed";

export function AuditView() {
  const { orgId, projectId, auditId } = useParams<{
    orgId: string;
    projectId: string;
    auditId: string;
  }>();
  const api = useApi();
  const queryClient = useQueryClient();
  const { canRun } = useProjectContext(orgId, projectId);
  const [tab, setTab] = useState<Tab>("issues");
  const [pageId, setPageId] = useState<string | null>(null);
  const [pageFilter, setPageFilter] = useState<string | null>(null);

  const audit = useQuery({
    queryKey: ["audit", auditId],
    queryFn: () => api<Audit>(`/audits/${auditId}`),
    refetchInterval: (q) =>
      isActiveAudit(q.state.data?.status) ? 3000 : false,
  });
  const cancel = useMutation({
    mutationFn: () =>
      api<Audit>(`/audits/${auditId}/cancel`, { method: "POST" }),
    onSuccess: (a) => {
      queryClient.setQueryData(["audit", auditId], a);
      return queryClient.invalidateQueries({ queryKey: ["audits", projectId] });
    },
  });
  const a = audit.data;
  const finished = a && !isActiveAudit(a.status);

  const openPage = (id: string) => {
    setPageId(id);
    requestAnimationFrame(() =>
      document
        .getElementById("page-detail")
        ?.scrollIntoView({ behavior: "smooth", block: "start" }),
    );
  };

  return (
    <>
      <Link
        href={`/app/${orgId}/projects/${projectId}/audits`}
        className="text-sm text-muted-foreground hover:text-foreground"
      >
        ← All audits
      </Link>
      <FormError error={audit.error} />
      {a && (
        <section className="flex flex-col gap-4 rounded-xl border p-5">
          <div className="flex flex-wrap items-center gap-4">
            <ScoreBadge score={a.score} large />
            <div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-center gap-2">
                <h2 className="truncate text-lg font-semibold">
                  {a.start_url}
                </h2>
                <AuditStatusBadge status={a.status} progress={a.progress} />
              </div>
              <p className="text-sm text-muted-foreground">
                Started {new Date(a.created_at).toLocaleString()}
                {a.finished_at &&
                  ` · finished ${new Date(a.finished_at).toLocaleString()}`}{" "}
                · {formatNumber(a.pages_crawled)} of up to{" "}
                {formatNumber(a.max_pages)} pages
                {Number(a.cost_usd) > 0 && ` · cost ${formatUsd(a.cost_usd)}`}
              </p>
            </div>
            {canRun && isActiveAudit(a.status) && (
              <Button
                variant="outline"
                disabled={cancel.isPending}
                onClick={() => cancel.mutate()}
              >
                Cancel audit
              </Button>
            )}
          </div>
          {isActiveAudit(a.status) && (
            <div className="flex items-center gap-3 text-sm text-muted-foreground">
              <ProgressBar value={a.progress} className="flex-1" />
              {a.status === "queued"
                ? "Waiting for the crawler…"
                : `${a.progress}%`}
            </div>
          )}
          {a.error && (
            <p
              className={`text-sm ${a.status === "failed" ? "text-red-700 dark:text-red-300" : "text-muted-foreground"}`}
            >
              {a.error}
            </p>
          )}
          {a.status === "done" && (
            <div className="flex flex-wrap gap-6 text-sm">
              <Count
                label="Errors"
                value={a.errors}
                tone="text-red-700 dark:text-red-300"
              />
              <Count
                label="Warnings"
                value={a.warnings}
                tone="text-amber-700 dark:text-amber-300"
              />
              <Count
                label="Notices"
                value={a.notices}
                tone="text-sky-700 dark:text-sky-300"
              />
              {a.hit_page_limit && (
                <p className="self-center text-xs text-muted-foreground">
                  Stopped at the page limit, so some pages were not checked (and
                  orphan pages are not reported).
                </p>
              )}
            </div>
          )}
          <FormError error={cancel.error} />
        </section>
      )}

      {finished && a.status !== "failed" && (
        <>
          <nav className="flex gap-1 border-b" aria-label="Audit sections">
            {(
              [
                ["issues", "Issues"],
                ["pages", "Pages"],
                ...(a.lighthouse_pages > 0 ? [["speed", "Page speed"]] : []),
              ] as [Tab, string][]
            ).map(([key, label]) => (
              <button
                key={key}
                type="button"
                onClick={() => setTab(key)}
                aria-current={tab === key ? "page" : undefined}
                className={
                  "-mb-px border-b-2 px-3 py-2 text-sm " +
                  (tab === key
                    ? "border-primary font-medium text-foreground"
                    : "border-transparent text-muted-foreground hover:text-foreground")
                }
              >
                {label}
              </button>
            ))}
          </nav>
          {tab === "issues" && (
            <IssuesTab
              auditId={auditId}
              onPage={openPage}
              onShowPages={(code) => {
                setPageFilter(code);
                setTab("pages");
              }}
            />
          )}
          {tab === "pages" && (
            <PagesTab
              auditId={auditId}
              filter={pageFilter}
              onClearFilter={() => setPageFilter(null)}
              onPage={openPage}
            />
          )}
          {tab === "speed" && <SpeedTab auditId={auditId} onPage={openPage} />}
          {pageId && (
            <PageDetail
              auditId={auditId}
              pageId={pageId}
              onClose={() => setPageId(null)}
            />
          )}
        </>
      )}
    </>
  );
}

function Count({
  label,
  value,
  tone,
}: {
  label: string;
  value: number;
  tone: string;
}) {
  return (
    <div>
      <div className={`text-2xl font-semibold tabular-nums ${tone}`}>
        {formatNumber(value)}
      </div>
      <div className="text-xs text-muted-foreground">{label}</div>
    </div>
  );
}

const SEVERITIES: Severity[] = ["error", "warning", "notice"];

function IssuesTab({
  auditId,
  onPage,
  onShowPages,
}: {
  auditId: string;
  onPage: (id: string) => void;
  onShowPages: (code: string) => void;
}) {
  const api = useApi();
  const summary = useQuery({
    queryKey: ["audit-issue-summary", auditId],
    queryFn: () => api<AuditIssueSummary[]>(`/audits/${auditId}/issue-summary`),
  });
  const [open, setOpen] = useState<string | null>(null);
  if (summary.data && summary.data.length === 0)
    return <p className="text-sm text-muted-foreground">No issues found.</p>;
  return (
    <div className="flex flex-col gap-6">
      <FormError error={summary.error} />
      {SEVERITIES.map((severity) => {
        const rows = summary.data?.filter((s) => s.severity === severity) ?? [];
        if (rows.length === 0) return null;
        return (
          <section key={severity} className="flex flex-col gap-2">
            <h3 className="text-sm font-medium capitalize">{severity}s</h3>
            <ul className="divide-y rounded-xl border">
              {rows.map((row) => (
                <li key={row.code}>
                  <button
                    type="button"
                    className="flex w-full items-center gap-3 px-4 py-3 text-left text-sm hover:bg-muted/40"
                    aria-expanded={open === row.code}
                    onClick={() => setOpen(open === row.code ? null : row.code)}
                  >
                    <SeverityBadge severity={row.severity} />
                    <span className="flex-1 font-medium">{row.title}</span>
                    <span className="tabular-nums text-muted-foreground">
                      {formatNumber(row.count)}
                    </span>
                  </button>
                  {open === row.code && (
                    <IssueList
                      auditId={auditId}
                      summary={row}
                      onPage={onPage}
                      onShowPages={() => onShowPages(row.code)}
                    />
                  )}
                </li>
              ))}
            </ul>
          </section>
        );
      })}
    </div>
  );
}

function IssueList({
  auditId,
  summary,
  onPage,
  onShowPages,
}: {
  auditId: string;
  summary: AuditIssueSummary;
  onPage: (id: string) => void;
  onShowPages: () => void;
}) {
  const api = useApi();
  const issues = useInfiniteQuery({
    queryKey: ["audit-issues", auditId, summary.code],
    queryFn: ({ pageParam }) =>
      api<Page<AuditIssue>>(
        `/audits/${auditId}/issues?code=${summary.code}&limit=50` +
          (pageParam ? `&cursor=${encodeURIComponent(pageParam)}` : ""),
      ),
    initialPageParam: "",
    getNextPageParam: (last) => last.next_cursor ?? undefined,
  });
  const items = issues.data?.pages.flatMap((p) => p.items) ?? [];
  return (
    <div className="flex flex-col gap-2 border-t bg-muted/20 px-4 py-3 text-sm">
      <p className="text-muted-foreground">{summary.fix}</p>
      <FormError error={issues.error} />
      <ul className="flex flex-col gap-1">
        {items.map((issue) => (
          <li key={issue.id} className="flex flex-wrap items-baseline gap-x-2">
            {issue.page_id ? (
              <button
                type="button"
                className="truncate text-left underline-offset-2 hover:underline"
                onClick={() => onPage(issue.page_id!)}
              >
                {issue.page_url}
              </button>
            ) : (
              <span>Whole site</span>
            )}
            <IssueDetail detail={issue.detail} />
          </li>
        ))}
      </ul>
      <div className="flex gap-2">
        {issues.hasNextPage && (
          <Button
            size="sm"
            variant="outline"
            onClick={() => issues.fetchNextPage()}
            disabled={issues.isFetchingNextPage}
          >
            Show more
          </Button>
        )}
        <Button size="sm" variant="ghost" onClick={onShowPages}>
          See these pages in the page list
        </Button>
      </div>
    </div>
  );
}

/** The useful part of an issue's detail, in words. */
function IssueDetail({ detail }: { detail: Record<string, unknown> }) {
  const parts: string[] = [];
  if (typeof detail.to_url === "string") parts.push(`→ ${detail.to_url}`);
  if (typeof detail.status_code === "number")
    parts.push(`HTTP ${detail.status_code}`);
  if (typeof detail.error === "string" && detail.error)
    parts.push(detail.error);
  if (typeof detail.response_ms === "number")
    parts.push(`${formatNumber(detail.response_ms)} ms`);
  if (typeof detail.word_count === "number")
    parts.push(`${detail.word_count} words`);
  if (typeof detail.length === "number")
    parts.push(`${detail.length} characters`);
  if (typeof detail.count === "number") parts.push(`${detail.count}×`);
  if (typeof detail.canonical === "string")
    parts.push(`canonical: ${detail.canonical}`);
  if (Array.isArray(detail.hops)) parts.push(`${detail.hops.length} redirects`);
  if (Array.isArray(detail.other_urls) && detail.other_urls.length)
    parts.push(`also on ${(detail.other_urls as string[]).join(", ")}`);
  if (parts.length === 0) return null;
  return (
    <span className="text-xs text-muted-foreground">{parts.join(" · ")}</span>
  );
}

function PagesTab({
  auditId,
  filter,
  onClearFilter,
  onPage,
}: {
  auditId: string;
  filter: string | null;
  onClearFilter: () => void;
  onPage: (id: string) => void;
}) {
  const api = useApi();
  const pages = useInfiniteQuery({
    queryKey: ["audit-pages", auditId, filter],
    queryFn: ({ pageParam }) =>
      api<Page<AuditPageRow>>(
        `/audits/${auditId}/pages?limit=100` +
          (filter ? `&issue_code=${filter}` : "") +
          (pageParam ? `&cursor=${encodeURIComponent(pageParam)}` : ""),
      ),
    initialPageParam: "",
    getNextPageParam: (last) => last.next_cursor ?? undefined,
  });
  const items = pages.data?.pages.flatMap((p) => p.items) ?? [];
  return (
    <div className="flex flex-col gap-3">
      {filter && (
        <p className="flex items-center gap-2 text-sm text-muted-foreground">
          Showing pages with the issue{" "}
          <code className="rounded bg-muted px-1">{filter}</code>
          <Button size="sm" variant="ghost" onClick={onClearFilter}>
            Show all pages
          </Button>
        </p>
      )}
      <FormError error={pages.error} />
      <div className="overflow-x-auto rounded-xl border">
        <table className="w-full text-sm">
          <thead className="border-b bg-muted/40 text-left text-xs text-muted-foreground">
            <tr>
              <th className="px-4 py-2 font-medium">Page</th>
              <th className="px-4 py-2 font-medium">Status</th>
              <th className="px-4 py-2 text-right font-medium">Words</th>
              <th className="px-4 py-2 text-right font-medium">Response</th>
              <th className="px-4 py-2 text-right font-medium">Issues</th>
            </tr>
          </thead>
          <tbody className="divide-y">
            {items.map((p) => (
              <tr
                key={p.id}
                className="cursor-pointer hover:bg-muted/40"
                onClick={() => onPage(p.id)}
              >
                <td className="max-w-md px-4 py-2">
                  <div className="truncate font-medium">
                    {p.title ?? "(no title)"}
                  </div>
                  <div className="truncate text-xs text-muted-foreground">
                    {p.url}
                  </div>
                </td>
                <td className="px-4 py-2 tabular-nums">
                  {p.blocked_by_robots
                    ? "robots.txt"
                    : p.status_code === 0
                      ? "no answer"
                      : p.status_code}
                </td>
                <td className="px-4 py-2 text-right tabular-nums">
                  {p.is_html ? formatNumber(p.word_count) : "–"}
                </td>
                <td className="px-4 py-2 text-right tabular-nums">
                  {p.response_ms ? `${formatNumber(p.response_ms)} ms` : "–"}
                </td>
                <td className="px-4 py-2 text-right tabular-nums">
                  {p.issue_count}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {pages.hasNextPage && (
        <Button
          variant="outline"
          className="self-start"
          onClick={() => pages.fetchNextPage()}
          disabled={pages.isFetchingNextPage}
        >
          Show more pages
        </Button>
      )}
    </div>
  );
}

function SpeedTab({
  auditId,
  onPage,
}: {
  auditId: string;
  onPage: (id: string) => void;
}) {
  const api = useApi();
  const rows = useQuery({
    queryKey: ["audit-lighthouse", auditId],
    queryFn: () => api<AuditLighthouse[]>(`/audits/${auditId}/lighthouse`),
  });
  return (
    <div className="flex flex-col gap-3">
      <FormError error={rows.error} />
      {rows.data?.length === 0 && (
        <p className="text-sm text-muted-foreground">No page-speed scores.</p>
      )}
      <ul className="divide-y rounded-xl border">
        {rows.data?.map((r) => (
          <li
            key={r.page_id}
            className="flex flex-wrap items-center gap-4 px-4 py-3 text-sm"
          >
            <button
              type="button"
              className="min-w-0 flex-1 truncate text-left hover:underline"
              onClick={() => onPage(r.page_id)}
            >
              {r.url}
            </button>
            {r.error ? (
              <span className="text-xs text-muted-foreground">{r.error}</span>
            ) : (
              <LighthouseScores row={r} />
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}

function LighthouseScores({ row }: { row: AuditLighthouse }) {
  const scores: [string, number | null][] = [
    ["Performance", row.performance],
    ["SEO", row.seo],
    ["Accessibility", row.accessibility],
    ["Best practices", row.best_practices],
  ];
  return (
    <span className="flex flex-wrap gap-4">
      {scores.map(([label, value]) => (
        <span key={label} className="text-center">
          <span
            className={
              "block text-lg font-semibold tabular-nums " +
              (value == null
                ? "text-muted-foreground"
                : value >= 90
                  ? "text-emerald-700 dark:text-emerald-300"
                  : value >= 50
                    ? "text-amber-700 dark:text-amber-300"
                    : "text-red-700 dark:text-red-300")
            }
          >
            {value ?? "–"}
          </span>
          <span className="text-xs text-muted-foreground">{label}</span>
        </span>
      ))}
    </span>
  );
}

function PageDetail({
  auditId,
  pageId,
  onClose,
}: {
  auditId: string;
  pageId: string;
  onClose: () => void;
}) {
  const api = useApi();
  const page = useQuery({
    queryKey: ["audit-page", auditId, pageId],
    queryFn: () => api<AuditPageDetail>(`/audits/${auditId}/pages/${pageId}`),
  });
  const download = useMutation({
    mutationFn: (kind: "html" | "lighthouse") =>
      api<{ url: string }>(`/audits/${auditId}/pages/${pageId}/files/${kind}`),
    onSuccess: ({ url }) => window.open(url, "_blank", "noopener,noreferrer"),
  });
  const p = page.data;
  return (
    <section
      id="page-detail"
      className="flex flex-col gap-4 rounded-xl border p-5"
      aria-label="Page details"
    >
      <div className="flex items-start gap-3">
        <div className="min-w-0 flex-1">
          <h3 className="truncate font-semibold">
            {p?.title ?? p?.url ?? "Page"}
          </h3>
          {p && (
            <a
              href={p.url}
              target="_blank"
              rel="noreferrer noopener"
              className="block truncate text-sm text-muted-foreground hover:underline"
            >
              {p.url}
            </a>
          )}
        </div>
        <Button size="sm" variant="ghost" onClick={onClose}>
          Close
        </Button>
      </div>
      <FormError error={page.error ?? download.error} />
      {p && (
        <>
          <dl className="grid grid-cols-2 gap-x-6 gap-y-2 text-sm sm:grid-cols-4">
            <Fact
              label="Status"
              value={
                p.blocked_by_robots
                  ? "Blocked by robots.txt"
                  : String(p.status_code ?? "–")
              }
            />
            <Fact
              label="Response"
              value={`${formatNumber(p.response_ms)} ms`}
            />
            <Fact
              label="Size"
              value={`${formatNumber(Math.round(p.size_bytes / 1024))} KB`}
            />
            <Fact label="Words" value={formatNumber(p.word_count)} />
            <Fact label="H1 headings" value={String(p.h1_count)} />
            <Fact label="Links out" value={formatNumber(p.links_out)} />
            <Fact
              label="Linked from"
              value={`${formatNumber(p.inbound_links)} pages`}
            />
            <Fact label="Depth" value={`${p.depth} clicks from start`} />
            <Fact
              label="Indexable"
              value={p.noindex ? "No (noindex)" : "Yes"}
            />
            <Fact label="In sitemap" value={p.in_sitemap ? "Yes" : "No"} />
            <Fact
              label="Images without alt"
              value={String(p.images_missing_alt)}
            />
            <Fact label="Canonical" value={p.canonical ?? "none"} wide />
            <Fact
              label="Meta description"
              value={p.meta_description ?? "none"}
              wide
            />
            {p.redirects.length > 0 && (
              <Fact
                label="Redirects"
                value={[...p.redirects, p.final_url ?? ""].join(" → ")}
                wide
              />
            )}
            {p.fetch_error && <Fact label="Error" value={p.fetch_error} wide />}
          </dl>
          {p.issues.length > 0 && (
            <ul className="flex flex-col gap-1 text-sm">
              {p.issues.map((issue) => (
                <li
                  key={issue.id}
                  className="flex flex-wrap items-center gap-2"
                >
                  <SeverityBadge severity={issue.severity} />
                  {issue.title}
                  <IssueDetail detail={issue.detail} />
                </li>
              ))}
            </ul>
          )}
          {p.lighthouse && !p.lighthouse.error && (
            <LighthouseScores row={p.lighthouse} />
          )}
          <div className="flex flex-wrap gap-2">
            {p.has_html && (
              <Button
                size="sm"
                variant="outline"
                disabled={download.isPending}
                onClick={() => download.mutate("html")}
              >
                Download the HTML we saw
              </Button>
            )}
            {p.lighthouse?.has_report && (
              <Button
                size="sm"
                variant="outline"
                disabled={download.isPending}
                onClick={() => download.mutate("lighthouse")}
              >
                Download Lighthouse report
              </Button>
            )}
          </div>
        </>
      )}
    </section>
  );
}

function Fact({
  label,
  value,
  wide = false,
}: {
  label: string;
  value: string;
  wide?: boolean;
}) {
  return (
    <div className={wide ? "col-span-2 sm:col-span-4" : ""}>
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className="break-words">{value}</dd>
    </div>
  );
}
