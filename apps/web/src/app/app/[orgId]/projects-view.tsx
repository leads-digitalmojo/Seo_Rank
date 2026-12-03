"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";
import { MarketPicker } from "@/components/app/project";
import { FormError } from "@/components/form-error";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { canManage, type Location, type Org, type Page, type Project } from "@/lib/types";
import { useApi } from "@/lib/use-api";

export function ProjectsView() {
  const { orgId } = useParams<{ orgId: string }>();
  const api = useApi();
  const org = useQuery({ queryKey: ["org", orgId], queryFn: () => api<Org>(`/orgs/${orgId}`) });
  const projects = useQuery({
    queryKey: ["projects", orgId],
    queryFn: () => api<Page<Project>>(`/orgs/${orgId}/projects?limit=200`),
  });
  const [showForm, setShowForm] = useState(false);
  const manage = canManage(org.data?.role);

  return (
    <>
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div className="flex flex-col gap-1">
          <h1 className="text-2xl font-semibold tracking-tight">{org.data?.name ?? "Projects"}</h1>
          {org.data && (
            <p className="text-sm text-muted-foreground">
              Budget ${Number(org.data.monthly_budget_usd).toFixed(2)} a month · your role:{" "}
              {org.data.role}
            </p>
          )}
        </div>
        {manage && !showForm && <Button onClick={() => setShowForm(true)}>Add project</Button>}
      </div>

      <FormError error={org.error ?? projects.error} />
      {showForm && <CreateProject orgId={orgId} onDone={() => setShowForm(false)} />}

      {projects.isPending ? (
        <p className="text-sm text-muted-foreground">Loading projects…</p>
      ) : projects.data && projects.data.items.length === 0 ? (
        <div className="rounded-xl border border-dashed p-10 text-center">
          <p className="font-medium">No projects yet</p>
          <p className="mt-1 text-sm text-muted-foreground">
            {manage
              ? "Add a website to start researching keywords, tracking ranks and auditing pages."
              : "An owner or admin can add the first website."}
          </p>
        </div>
      ) : (
        <ul className="divide-y rounded-xl border">
          {projects.data?.items.map((p) => (
            <li key={p.id}>
              <Link
                href={`/app/${orgId}/projects/${p.id}/keywords`}
                className="flex flex-wrap items-center justify-between gap-2 px-5 py-4 hover:bg-muted/30"
              >
                <div className="flex flex-col">
                  <span className="font-medium">{p.name}</span>
                  <span className="text-sm text-muted-foreground">{p.domain}</span>
                </div>
                <span className="text-xs text-muted-foreground tabular-nums">
                  {p.country_code} · {p.language_code}
                </span>
              </Link>
            </li>
          ))}
        </ul>
      )}
    </>
  );
}

function CreateProject({ orgId, onDone }: { orgId: string; onDone: () => void }) {
  const api = useApi();
  const queryClient = useQueryClient();
  const [form, setForm] = useState({ name: "", domain: "", country_code: "IN", language_code: "en" });
  const locations = useQuery({
    queryKey: ["locations"],
    queryFn: () => api<Location[]>("/locations"),
    staleTime: Infinity,
  });
  const create = useMutation({
    mutationFn: () =>
      api<Project>(`/orgs/${orgId}/projects`, { method: "POST", body: JSON.stringify(form) }),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ["projects", orgId] });
      onDone();
    },
  });
  const field = (key: keyof typeof form) => ({
    value: form[key],
    onChange: (e: React.ChangeEvent<HTMLInputElement>) => setForm({ ...form, [key]: e.target.value }),
  });

  return (
    <form
      className="grid gap-4 rounded-xl border p-5 sm:grid-cols-2"
      onSubmit={(e) => {
        e.preventDefault();
        create.mutate();
      }}
    >
      <div className="flex flex-col gap-2">
        <Label htmlFor="p-name">Project name</Label>
        <Input id="p-name" required maxLength={120} {...field("name")} />
      </div>
      <div className="flex flex-col gap-2">
        <Label htmlFor="p-domain">Domain</Label>
        <Input id="p-domain" required placeholder="example.com" {...field("domain")} />
      </div>
      <div className="flex flex-col gap-2 sm:col-span-2">
        <span className="text-sm font-medium">Country and language</span>
        <MarketPicker
          idPrefix="p"
          locations={locations.data}
          country={form.country_code}
          language={form.language_code}
          onChange={(country_code, language_code) => setForm({ ...form, country_code, language_code })}
        />
      </div>
      <div className="flex items-center gap-3 sm:col-span-2">
        <Button type="submit" disabled={create.isPending}>
          {create.isPending ? "Adding…" : "Add project"}
        </Button>
        <Button type="button" variant="ghost" onClick={onDone}>
          Cancel
        </Button>
        <FormError error={create.error} />
      </div>
    </form>
  );
}
