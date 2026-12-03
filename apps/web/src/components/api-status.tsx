"use client";

import { useQuery } from "@tanstack/react-query";
import { apiFetch, type Health } from "@/lib/api";

function Dot({ ok }: { ok: boolean | undefined }) {
  const color = ok === undefined ? "bg-muted-foreground/40" : ok ? "bg-emerald-500" : "bg-red-500";
  return <span aria-hidden className={`inline-block size-2 rounded-full ${color}`} />;
}

/** Shows whether the API, database and Redis are reachable (dev aid). */
export function ApiStatus() {
  const { data, isError, isPending } = useQuery({
    queryKey: ["health"],
    queryFn: () => apiFetch<Health>("/health"),
    refetchInterval: 15_000,
  });

  const rows: [string, boolean | undefined][] = [
    ["API", isPending ? undefined : !isError],
    ["Database", data?.db],
    ["Redis", data?.redis],
  ];

  return (
    <ul className="flex flex-wrap gap-x-6 gap-y-2 text-sm text-muted-foreground" aria-live="polite">
      {rows.map(([label, ok]) => (
        <li key={label} className="flex items-center gap-2">
          <Dot ok={ok} />
          <span>
            {label}
            <span className="sr-only">: {ok === undefined ? "checking" : ok ? "up" : "down"}</span>
          </span>
        </li>
      ))}
    </ul>
  );
}
