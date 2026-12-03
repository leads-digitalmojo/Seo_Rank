export type Role = "owner" | "admin" | "member" | "viewer";

export type OrgSummary = { id: string; name: string; slug: string; role: Role };
export type Me = {
  user: { id: string; email: string; full_name: string | null };
  organizations: OrgSummary[];
};
export type Org = OrgSummary & {
  monthly_budget_usd: string;
  spent_this_month_usd: string;
  reserved_this_month_usd: string;
  /** 80% or more of this month's budget is used or held. */
  budget_warning: boolean;
  created_at: string;
};
export type Page<T> = { items: T[]; next_cursor: string | null };
export type Project = {
  id: string;
  org_id: string;
  name: string;
  domain: string;
  country_code: string;
  language_code: string;
  /** How deep rank checks look: 10 = page 1 ... 100 = top 100. */
  rank_depth: number;
  created_at: string;
  archived_at: string | null;
};
export type Member = {
  user_id: string;
  email: string;
  full_name: string | null;
  role: Role;
  joined_at: string;
};
export type Invitation = {
  id: string;
  email: string;
  role: Role;
  expires_at: string;
  email_sent: boolean;
  accept_url: string;
};

export type UsageStatus =
  "reserved" | "settled" | "failed" | "failed_billable" | "refunded";
export type UsageEvent = {
  id: string;
  created_at: string;
  settled_at: string | null;
  user_id: string | null;
  user_email: string | null;
  project_id: string | null;
  provider: string;
  endpoint: string;
  feature: string;
  status: UsageStatus;
  estimated_usd: string;
  actual_usd: string | null;
  error: string | null;
};
export type UsageBucket = { key: string; usd: string; calls: number };
export type UsageSummary = {
  month: string;
  budget_usd: string;
  spent_usd: string;
  reserved_usd: string;
  budget_warning: boolean;
  by_feature: UsageBucket[];
  by_provider: UsageBucket[];
  by_project: UsageBucket[];
  by_day: UsageBucket[];
};

/**
 * "$12.40" from a dollar up, "$0.0124" under a dollar, and up to 8 decimals for tiny
 * AI calls ("$0.0000038") so they never show as "$0.0000". Amounts arrive as decimal strings.
 */
export function formatUsd(value: string | number | null | undefined): string {
  const n = Number(value ?? 0);
  const abs = Math.abs(n);
  if (abs === 0 || abs >= 1) return "$" + n.toFixed(2);
  if (abs >= 0.0001) return "$" + n.toFixed(4);
  return "$" + n.toFixed(8).replace(/0+$/, "");
}

export const canManage = (role: Role | undefined) =>
  role === "owner" || role === "admin";
/** docs/09: viewers can read results but not run paid tools. */
export const canRunPaid = (role: Role | undefined) =>
  role === "owner" || role === "admin" || role === "member";

// ---------------------------------------------------------------- M3: research

export type Location = {
  country_code: string;
  name: string;
  languages: string[];
};

/** Answer to ?dry_run=true. Money values are decimal strings. */
export type PaidEstimate = {
  estimate_usd: string;
  cached: boolean;
  cached_id: string | null;
  remaining_usd: string;
  allowed: boolean;
};

export type MonthlyVolume = {
  year: number;
  month: number;
  search_volume: number | null;
};

export type ResearchResult = {
  keyword: string;
  search_volume: number | null;
  ads_search_volume: number | null;
  cpc: number | null;
  competition: number | null;
  competition_level: string | null;
  difficulty: number | null;
  intent: string | null;
  trend: MonthlyVolume[];
};

export type ResearchRunSummary = {
  id: string;
  project_id: string;
  seed: string;
  country_code: string;
  language_code: string;
  result_limit: number;
  exact_volume: boolean;
  status: string;
  total_count: number | null;
  result_count: number;
  cost_usd: string;
  created_at: string;
};
export type ResearchRun = ResearchRunSummary & {
  cached: boolean;
  note: string | null;
  results: ResearchResult[];
};

export type DomainKeyword = {
  keyword: string;
  position: number | null;
  url: string | null;
  search_volume: number | null;
  traffic: number | null;
  cpc: number | null;
  difficulty: number | null;
};
export type DomainOverviewData = {
  domain: string;
  organic_traffic: number | null;
  organic_keywords: number | null;
  paid_traffic: number | null;
  paid_keywords: number | null;
  positions: Record<string, number>;
  top_keywords: DomainKeyword[];
  has_data: boolean;
  note: string | null;
  top_limit: number;
};
export type DomainOverviewSummary = {
  id: string;
  project_id: string;
  domain: string;
  country_code: string;
  language_code: string;
  cost_usd: string;
  fetched_at: string;
};
export type DomainOverview = DomainOverviewSummary & {
  data: DomainOverviewData;
  cached: boolean;
};

export type TrackedKeyword = {
  id: string;
  project_id: string;
  keyword: string;
  country_code: string;
  language_code: string;
  device: "desktop" | "mobile";
  created_at: string;
};
/** A tracked keyword with its latest rank. position null = not in the top `depth` (or never checked). */
export type TrackedKeywordRow = TrackedKeyword & {
  position: number | null;
  previous_position: number | null;
  checked_at: string | null;
  url: string | null;
  depth: number | null;
  pending: boolean;
};
export type RankHistoryPoint = {
  checked_at: string;
  position: number | null;
  url: string | null;
  depth: number;
};
export type RankCheck = {
  id: string;
  project_id: string;
  status: "running" | "done" | "failed";
  trigger: "scheduled" | "manual";
  depth: number;
  keyword_count: number;
  cost_usd: string;
  error: string | null;
  submitted_at: string;
  completed_at: string | null;
};
export type RankCheckEstimate = {
  keyword_count: number;
  depth: number;
  estimate_usd: string;
  remaining_usd: string;
  allowed: boolean;
  running: boolean;
};

export type TrackKeywordsResult = {
  added: number;
  already_tracked: number;
  items: TrackedKeyword[];
};

export const formatNumber = (n: number | null | undefined) =>
  n == null ? "–" : Math.round(n).toLocaleString();

// ---------- Site audit (M5) ----------

export type AuditStatus =
  "queued" | "running" | "done" | "failed" | "cancelled";
export type Severity = "error" | "warning" | "notice";

export type Audit = {
  id: string;
  project_id: string;
  start_url: string;
  max_pages: number;
  lighthouse_pages: number;
  status: AuditStatus;
  progress: number;
  pages_crawled: number;
  hit_page_limit: boolean;
  score: string | null;
  errors: number;
  warnings: number;
  notices: number;
  cost_usd: string;
  error: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
};

export type AuditEstimate = {
  start_url: string;
  max_pages: number;
  lighthouse_pages: number;
  estimate_usd: string;
  remaining_usd: string;
  allowed: boolean;
  running: boolean;
};

export type AuditIssueSummary = {
  code: string;
  severity: Severity;
  title: string;
  fix: string;
  count: number;
};

export type AuditIssue = {
  id: string;
  code: string;
  severity: Severity;
  title: string;
  page_id: string | null;
  page_url: string | null;
  detail: Record<string, unknown>;
};

export type AuditPageRow = {
  id: string;
  url: string;
  status_code: number | null;
  title: string | null;
  word_count: number;
  response_ms: number;
  depth: number;
  is_html: boolean;
  blocked_by_robots: boolean;
  issue_count: number;
};

export type AuditLighthouse = {
  page_id: string;
  url: string;
  performance: number | null;
  seo: number | null;
  accessibility: number | null;
  best_practices: number | null;
  cost_usd: string;
  error: string | null;
  has_report: boolean;
};

export type AuditPageDetail = AuditPageRow & {
  final_url: string | null;
  fetch_error: string | null;
  redirects: string[];
  content_type: string | null;
  meta_description: string | null;
  h1_count: number;
  canonical: string | null;
  noindex: boolean;
  size_bytes: number;
  images_missing_alt: number;
  mixed_content: number;
  javascript_shell: boolean;
  in_sitemap: boolean;
  links_out: number;
  inbound_links: number;
  has_html: boolean;
  issues: AuditIssue[];
  lighthouse: AuditLighthouse | null;
};

export const isActiveAudit = (status: AuditStatus | undefined) =>
  status === "queued" || status === "running";
