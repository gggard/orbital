"use client";

import { useEffect, useRef, useState } from "react";
import { ApiError, type RepoInspectIn, type RepoInspectOut, inspectRepo } from "@/lib/api";

export type Inspection =
  // nothing to check (no valid URL), or waiting for the typing to stop
  | { status: "idle" }
  | { status: "checking" }
  | { status: "done"; result: RepoInspectOut }
  // the check itself didn't happen (rate limited, offline...): never blocks
  // the deploy; `detail` is for the user, "" to say nothing
  | { status: "unavailable"; detail: string };

/** How long typing must pause before a repository is inspected. */
export const INSPECT_DELAY_MS = 600;

function failure(e: unknown): Inspection {
  if (e instanceof ApiError && e.status === 422) return { status: "unavailable", detail: e.message };
  if (e instanceof ApiError && e.status === 403) return { status: "unavailable", detail: "" };
  return { status: "unavailable", detail: "Couldn't check the repository right now." };
}

/**
 * Inspects `request` (POST /api/v1/repos/inspect) once it has stayed the same
 * for `delay` ms (0: at once, after a paste or on blur); null checks nothing.
 * A newer request cancels the one in flight, and a request already started
 * isn't sent again when only the delay changes.
 */
export function useRepoInspection(request: RepoInspectIn | null, delay = INSPECT_DELAY_MS): Inspection {
  const key = request ? JSON.stringify(request) : "";
  const [state, setState] = useState<{ key: string; inspection: Inspection }>({
    key: "",
    inspection: { status: "idle" },
  });
  // the request started last, and its cancellation
  const started = useRef<{ key: string; controller: AbortController } | null>(null);

  useEffect(() => {
    if (started.current && started.current.key !== key) {
      started.current.controller.abort();
      started.current = null;
    }
    if (!key || started.current) return;
    const timer = setTimeout(() => {
      const controller = new AbortController();
      started.current = { key, controller };
      setState({ key, inspection: { status: "checking" } });
      inspectRepo(JSON.parse(key) as RepoInspectIn, controller.signal).then(
        (result) => {
          if (!controller.signal.aborted) setState({ key, inspection: { status: "done", result } });
        },
        (e: unknown) => {
          if (!controller.signal.aborted) setState({ key, inspection: failure(e) });
        },
      );
    }, delay);
    return () => clearTimeout(timer);
  }, [key, delay]);

  // cancel what's in flight when the dialog goes away
  useEffect(() => () => started.current?.controller.abort(), []);

  return state.key === key && key ? state.inspection : { status: "idle" };
}
