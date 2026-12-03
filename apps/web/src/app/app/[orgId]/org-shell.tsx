"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect } from "react";
import { AppHeader } from "@/components/app/app-header";
import { LAST_ORG_KEY } from "@/components/app/use-me";
import { formatUsd, type Org } from "@/lib/types";
import { useApi } from "@/lib/use-api";

export function OrgShell({ children }: { children: React.ReactNode }) {
  const { orgId } = useParams<{ orgId: string }>();
  useEffect(() => {
    localStorage.setItem(LAST_ORG_KEY, orgId);
  }, [orgId]);
  return (
    <>
      <AppHeader orgId={orgId} />
      <BudgetBanner orgId={orgId} />
      <main className="mx-auto flex w-full max-w-5xl flex-1 flex-col gap-10 px-6 py-10">
        {children}
      </main>
    </>
  );
}

/** docs/08: warn at 80% of the monthly budget; paid tools stop at 100%. */
function BudgetBanner({ orgId }: { orgId: string }) {
  const api = useApi();
  const { data: org } = useQuery({
    queryKey: ["org", orgId],
    queryFn: () => api<Org>(`/orgs/${orgId}`),
  });
  if (!org?.budget_warning) return null;
  const used = Number(org.spent_this_month_usd) + Number(org.reserved_this_month_usd);
  const budget = Number(org.monthly_budget_usd);
  const full = used >= budget;
  return (
    <div
      role="status"
      className={
        full
          ? "border-b border-destructive/30 bg-destructive/10 text-destructive"
          : "border-b border-amber-300 bg-amber-50 text-amber-900 dark:border-amber-800 dark:bg-amber-950 dark:text-amber-200"
      }
    >
      <p className="mx-auto w-full max-w-5xl px-6 py-2 text-sm">
        {full ? "This month's budget is used up: paid tools are paused. " : ""}
        {formatUsd(used)} of the {formatUsd(budget)} monthly budget is used.{" "}
        <Link href={`/app/${orgId}/usage`} className="font-medium underline underline-offset-2">
          {org.role === "owner" ? "View usage or raise the budget" : "View usage"}
        </Link>
      </p>
    </div>
  );
}
