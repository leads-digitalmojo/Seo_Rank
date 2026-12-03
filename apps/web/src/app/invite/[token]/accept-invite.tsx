"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useParams, useRouter } from "next/navigation";
import { FormError } from "@/components/form-error";
import { Button } from "@/components/ui/button";
import { useApi } from "@/lib/use-api";

export function AcceptInvite() {
  const { token } = useParams<{ token: string }>();
  const api = useApi();
  const router = useRouter();
  const queryClient = useQueryClient();
  const accept = useMutation({
    mutationFn: () =>
      api<{ org_id: string; role: string }>(`/invitations/${encodeURIComponent(token)}/accept`, {
        method: "POST",
      }),
    onSuccess: async ({ org_id }) => {
      await queryClient.invalidateQueries({ queryKey: ["me"] });
      router.replace(`/app/${org_id}`);
    },
  });

  return (
    <>
      <div className="flex flex-col gap-2">
        <p className="text-sm font-medium text-muted-foreground">Dhrona SEO</p>
        <h1 className="text-2xl font-semibold tracking-tight">You&apos;ve been invited</h1>
        <p className="text-sm text-muted-foreground">
          Accept to join the organization. You must be signed in with the email address the
          invitation was sent to.
        </p>
      </div>
      <FormError error={accept.error} />
      <Button size="lg" onClick={() => accept.mutate()} disabled={accept.isPending}>
        {accept.isPending ? "Joining…" : "Accept invitation"}
      </Button>
    </>
  );
}
