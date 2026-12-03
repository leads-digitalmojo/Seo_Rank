"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useParams } from "next/navigation";
import { useState } from "react";
import { MarketPicker, useProjectContext } from "@/components/app/project";
import { FormError } from "@/components/form-error";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import type { Page, TrackedKeyword, TrackKeywordsResult } from "@/lib/types";
import { useApi } from "@/lib/use-api";

export function TrackingView() {
  const { orgId, projectId } = useParams<{ orgId: string; projectId: string }>();
  const api = useApi();
  const { canRun } = useProjectContext(orgId, projectId);
  const tracked = useQuery({
    queryKey: ["tracked", projectId],
    queryFn: () => api<Page<TrackedKeyword>>(`/projects/${projectId}/tracked-keywords?limit=200`),
  });

  return (
    <>
      <p className="text-sm text-muted-foreground">
        Keywords this project follows. Daily rank checks start with rank tracking (next
        milestone); each check will be a paid call.
      </p>
      {canRun && <AddKeywords />}
      <FormError error={tracked.error} />
      {tracked.data && tracked.data.items.length === 0 ? (
        <div className="rounded-xl border border-dashed p-10 text-center text-sm text-muted-foreground">
          No tracked keywords yet. Add some here, or select them in keyword research.
        </div>
      ) : (
        <ul className="divide-y rounded-xl border">
          {tracked.data?.items.map((k) => (
            <TrackedRow key={k.id} keyword={k} canStop={canRun} />
          ))}
        </ul>
      )}
      {tracked.data?.next_cursor && (
        <p className="text-xs text-muted-foreground">Showing the newest 200.</p>
      )}
    </>
  );
}

function TrackedRow({ keyword, canStop }: { keyword: TrackedKeyword; canStop: boolean }) {
  const api = useApi();
  const queryClient = useQueryClient();
  const stop = useMutation({
    mutationFn: () => api<void>(`/tracked-keywords/${keyword.id}`, { method: "DELETE" }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["tracked", keyword.project_id] }),
  });
  return (
    <li className="flex flex-wrap items-center justify-between gap-2 px-5 py-3 text-sm">
      <span className="font-medium">{keyword.keyword}</span>
      <span className="flex items-center gap-3 text-xs text-muted-foreground">
        {keyword.country_code} · {keyword.language_code} · {keyword.device}
        {canStop && (
          <Button variant="ghost" size="sm" disabled={stop.isPending} onClick={() => stop.mutate()}>
            Stop tracking
          </Button>
        )}
      </span>
      <FormError error={stop.error} />
    </li>
  );
}

function AddKeywords() {
  const { orgId, projectId } = useParams<{ orgId: string; projectId: string }>();
  const api = useApi();
  const queryClient = useQueryClient();
  const { project, locations } = useProjectContext(orgId, projectId);
  const [text, setText] = useState("");
  const [market, setMarket] = useState<{ country: string; language: string } | null>(null);
  const [device, setDevice] = useState<"desktop" | "mobile">("desktop");
  const [message, setMessage] = useState<string | null>(null);
  const country = market?.country ?? project.data?.country_code ?? "";
  const language = market?.language ?? project.data?.language_code ?? "";
  const keywords = text
    .split("\n")
    .map((k) => k.trim())
    .filter(Boolean);

  const add = useMutation({
    mutationFn: () =>
      api<TrackKeywordsResult>(`/projects/${projectId}/tracked-keywords`, {
        method: "POST",
        body: JSON.stringify({ keywords, country_code: country, language_code: language, device }),
      }),
    onSuccess: async (result) => {
      setText("");
      setMessage(
        `${result.added} added` +
          (result.already_tracked ? `, ${result.already_tracked} already tracked.` : "."),
      );
      await queryClient.invalidateQueries({ queryKey: ["tracked", projectId] });
    },
  });

  return (
    <form
      className="flex flex-col gap-3 rounded-xl border p-5"
      onSubmit={(e) => {
        e.preventDefault();
        setMessage(null);
        add.mutate();
      }}
    >
      <Label htmlFor="track-keywords">Keywords to track (one per line, up to 100)</Label>
      <textarea
        id="track-keywords"
        rows={4}
        className="rounded-lg border border-input bg-transparent px-3 py-2 text-sm outline-none focus-visible:ring-3 focus-visible:ring-ring/50"
        value={text}
        onChange={(e) => setText(e.target.value)}
      />
      <div className="flex flex-wrap items-center gap-3">
        <MarketPicker
          idPrefix="track"
          locations={locations.data}
          country={country}
          language={language}
          onChange={(c, l) => setMarket({ country: c, language: l })}
        />
        <select
          aria-label="Device"
          className="h-9 rounded-lg border border-input bg-transparent px-2 text-sm"
          value={device}
          onChange={(e) => setDevice(e.target.value as "desktop" | "mobile")}
        >
          <option value="desktop">Desktop</option>
          <option value="mobile">Mobile</option>
        </select>
        <Button type="submit" disabled={add.isPending || keywords.length === 0 || keywords.length > 100}>
          {add.isPending ? "Adding…" : "Add"}
        </Button>
        {message && <span className="text-sm text-muted-foreground">{message}</span>}
      </div>
      <FormError error={add.error} />
    </form>
  );
}
