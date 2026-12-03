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

export type UsageStatus = "reserved" | "settled" | "failed" | "failed_billable" | "refunded";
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

export const canManage = (role: Role | undefined) => role === "owner" || role === "admin";
