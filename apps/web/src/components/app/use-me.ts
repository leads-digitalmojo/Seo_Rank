"use client";

import { useQuery } from "@tanstack/react-query";
import type { Me } from "@/lib/types";
import { useApi } from "@/lib/use-api";

export function useMe() {
  const api = useApi();
  return useQuery({ queryKey: ["me"], queryFn: () => api<Me>("/me") });
}

export const LAST_ORG_KEY = "dhrona:last-org";
