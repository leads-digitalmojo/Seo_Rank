"use client";

import { useParams } from "next/navigation";
import { useEffect } from "react";
import { AppHeader } from "@/components/app/app-header";
import { LAST_ORG_KEY } from "@/components/app/use-me";

export function OrgShell({ children }: { children: React.ReactNode }) {
  const { orgId } = useParams<{ orgId: string }>();
  useEffect(() => {
    localStorage.setItem(LAST_ORG_KEY, orgId);
  }, [orgId]);
  return (
    <>
      <AppHeader orgId={orgId} />
      <main className="mx-auto flex w-full max-w-5xl flex-1 flex-col gap-10 px-6 py-10">
        {children}
      </main>
    </>
  );
}
