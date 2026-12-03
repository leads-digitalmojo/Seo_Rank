export type Role = "owner" | "admin" | "member" | "viewer";

export type OrgSummary = { id: string; name: string; slug: string; role: Role };
export type Me = {
  user: { id: string; email: string; full_name: string | null };
  organizations: OrgSummary[];
};
export type Org = OrgSummary & {
  monthly_budget_usd: string;
  spent_this_month_usd: string;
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

export const canManage = (role: Role | undefined) => role === "owner" || role === "admin";
