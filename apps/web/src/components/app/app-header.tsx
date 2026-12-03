"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useQueryClient } from "@tanstack/react-query";
import { Button } from "@/components/ui/button";
import { getSupabase } from "@/lib/supabase/client";
import { LAST_ORG_KEY, useMe } from "./use-me";

/** Top bar: org switcher, members link and sign out. The active org lives in the URL. */
export function AppHeader({ orgId }: { orgId?: string }) {
  const router = useRouter();
  const queryClient = useQueryClient();
  const { data: me } = useMe();

  async function signOut() {
    await getSupabase().auth.signOut();
    queryClient.clear();
    localStorage.removeItem(LAST_ORG_KEY);
    router.replace("/login");
    router.refresh();
  }

  return (
    <header className="border-b">
      <div className="mx-auto flex h-14 w-full max-w-5xl items-center gap-4 px-6">
        <Link href="/app" className="text-sm font-semibold">
          Dhrona SEO
        </Link>
        {me && orgId && (
          <>
            <label htmlFor="org-switcher" className="sr-only">
              Organization
            </label>
            <select
              id="org-switcher"
              className="h-8 rounded-lg border bg-background px-2 text-sm"
              value={orgId}
              onChange={(e) => {
                const value = e.target.value;
                if (value === "__new") router.push("/app?new=1");
                else router.push(`/app/${value}`);
              }}
            >
              {me.organizations.map((o) => (
                <option key={o.id} value={o.id}>
                  {o.name}
                </option>
              ))}
              <option value="__new">+ New organization</option>
            </select>
            <nav className="flex gap-4 text-sm text-muted-foreground">
              <Link href={`/app/${orgId}`} className="hover:text-foreground">
                Projects
              </Link>
              <Link href={`/app/${orgId}/members`} className="hover:text-foreground">
                Members
              </Link>
              <Link href={`/app/${orgId}/usage`} className="hover:text-foreground">
                Usage
              </Link>
            </nav>
          </>
        )}
        <div className="ml-auto flex items-center gap-3">
          {me && <span className="hidden text-sm text-muted-foreground sm:inline">{me.user.email}</span>}
          <Button variant="ghost" size="sm" onClick={signOut}>
            Sign out
          </Button>
        </div>
      </div>
    </header>
  );
}
