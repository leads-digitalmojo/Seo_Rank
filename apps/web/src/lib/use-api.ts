"use client";

import { useCallback } from "react";
import { apiFetch } from "@/lib/api";
import { getSupabase } from "@/lib/supabase/client";

/** Returns a fetcher that sends the signed-in user's Supabase access token to the API. */
export function useApi() {
  return useCallback(async <T,>(path: string, init: RequestInit = {}): Promise<T> => {
    const { data } = await getSupabase().auth.getSession();
    const token = data.session?.access_token;
    return apiFetch<T>(path, { ...init, token });
  }, []);
}
