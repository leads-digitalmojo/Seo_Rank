"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useParams } from "next/navigation";
import { useState } from "react";
import { FormError } from "@/components/form-error";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { canManage, type Invitation, type Member, type Org, type Page, type Role } from "@/lib/types";
import { useApi } from "@/lib/use-api";

export function MembersView() {
  const { orgId } = useParams<{ orgId: string }>();
  const api = useApi();
  const org = useQuery({ queryKey: ["org", orgId], queryFn: () => api<Org>(`/orgs/${orgId}`) });
  const members = useQuery({
    queryKey: ["members", orgId],
    queryFn: () => api<Page<Member>>(`/orgs/${orgId}/members?limit=200`),
  });

  return (
    <>
      <h1 className="text-2xl font-semibold tracking-tight">Members</h1>
      <FormError error={org.error ?? members.error} />
      {canManage(org.data?.role) && <InviteForm orgId={orgId} myRole={org.data!.role} />}
      <ul className="divide-y rounded-xl border">
        {members.data?.items.map((m) => (
          <li key={m.user_id} className="flex items-center justify-between gap-4 px-5 py-3">
            <div className="flex flex-col">
              <span className="font-medium">{m.full_name ?? m.email}</span>
              {m.full_name && <span className="text-sm text-muted-foreground">{m.email}</span>}
            </div>
            <span className="text-sm text-muted-foreground">{m.role}</span>
          </li>
        ))}
      </ul>
    </>
  );
}

function InviteForm({ orgId, myRole }: { orgId: string; myRole: Role }) {
  const api = useApi();
  const queryClient = useQueryClient();
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<Role>("member");
  const roles: Role[] = myRole === "owner" ? ["viewer", "member", "admin", "owner"] : ["viewer", "member"];
  const invite = useMutation({
    mutationFn: () =>
      api<Invitation>(`/orgs/${orgId}/invitations`, {
        method: "POST",
        body: JSON.stringify({ email, role }),
      }),
    onSuccess: () => {
      setEmail("");
      void queryClient.invalidateQueries({ queryKey: ["members", orgId] });
    },
  });

  return (
    <section className="flex flex-col gap-4 rounded-xl border p-5">
      <h2 className="font-medium">Invite a teammate</h2>
      <form
        className="flex flex-wrap items-end gap-3"
        onSubmit={(e) => {
          e.preventDefault();
          invite.mutate();
        }}
      >
        <div className="flex min-w-60 flex-1 flex-col gap-2">
          <Label htmlFor="invite-email">Email</Label>
          <Input id="invite-email" type="email" required value={email} onChange={(e) => setEmail(e.target.value)} />
        </div>
        <div className="flex flex-col gap-2">
          <Label htmlFor="invite-role">Role</Label>
          <select
            id="invite-role"
            className="h-8 rounded-lg border bg-background px-2 text-sm"
            value={role}
            onChange={(e) => setRole(e.target.value as Role)}
          >
            {roles.map((r) => (
              <option key={r} value={r}>
                {r}
              </option>
            ))}
          </select>
        </div>
        <Button type="submit" disabled={invite.isPending}>
          {invite.isPending ? "Sending…" : "Send invite"}
        </Button>
      </form>
      <FormError error={invite.error} />
      {invite.data && (
        <div role="status" className="flex flex-col gap-1 text-sm">
          <p>
            {invite.data.email_sent
              ? `Invitation emailed to ${invite.data.email}.`
              : `Email is not set up yet, so nothing was sent. Share this link with ${invite.data.email}:`}
          </p>
          <code className="break-all rounded-md bg-muted px-2 py-1 text-xs">{invite.data.accept_url}</code>
        </div>
      )}
    </section>
  );
}
