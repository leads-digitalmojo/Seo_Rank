"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";
import { AppHeader } from "@/components/app/app-header";
import { LAST_ORG_KEY, useMe } from "@/components/app/use-me";
import { FormError } from "@/components/form-error";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import type { Org } from "@/lib/types";
import { useApi } from "@/lib/use-api";

/** /app: go to the last-used org, or create the first one. */
export function AppHome() {
  const router = useRouter();
  const wantsNew = useSearchParams().get("new") === "1";
  const { data: me, error, isPending } = useMe();

  useEffect(() => {
    if (!me || wantsNew || me.organizations.length === 0) return;
    const last = localStorage.getItem(LAST_ORG_KEY);
    const target = me.organizations.find((o) => o.id === last) ?? me.organizations[0];
    router.replace(`/app/${target.id}`);
  }, [me, wantsNew, router]);

  const showCreate = me && (wantsNew || me.organizations.length === 0);

  return (
    <>
      <AppHeader />
      <main className="mx-auto flex w-full max-w-5xl flex-1 flex-col px-6 py-12">
        {isPending && <p className="text-sm text-muted-foreground">Loading…</p>}
        <FormError error={error} />
        {showCreate && <CreateOrg first={me.organizations.length === 0} />}
      </main>
    </>
  );
}

function CreateOrg({ first }: { first: boolean }) {
  const api = useApi();
  const router = useRouter();
  const queryClient = useQueryClient();
  const [name, setName] = useState("");
  const create = useMutation({
    mutationFn: () => api<Org>("/orgs", { method: "POST", body: JSON.stringify({ name }) }),
    onSuccess: async (org) => {
      await queryClient.invalidateQueries({ queryKey: ["me"] });
      router.replace(`/app/${org.id}`);
    },
  });

  return (
    <section className="flex max-w-md flex-col gap-6">
      <div className="flex flex-col gap-2">
        <h1 className="text-2xl font-semibold tracking-tight">
          {first ? "Create your organization" : "New organization"}
        </h1>
        <p className="text-sm text-muted-foreground">
          Projects, teammates and the monthly budget belong to an organization.
        </p>
      </div>
      <form
        className="flex flex-col gap-4"
        onSubmit={(e) => {
          e.preventDefault();
          create.mutate();
        }}
      >
        <div className="flex flex-col gap-2">
          <Label htmlFor="org-name">Name</Label>
          <Input id="org-name" required maxLength={120} value={name} onChange={(e) => setName(e.target.value)} />
        </div>
        <FormError error={create.error} />
        <Button type="submit" size="lg" disabled={create.isPending} className="self-start">
          {create.isPending ? "Creating…" : "Create organization"}
        </Button>
      </form>
    </section>
  );
}
