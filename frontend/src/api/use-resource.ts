import { useCallback, useEffect, useEffectEvent, useRef, useState } from "react";
import { type ApiError, toApiError } from "./client.ts";

export const POLL_INTERVAL_MS = 1000;

/**
 * `ready` keeps the last good data when a later refresh fails, and then `error` is set too:
 * show the data, and say that it may be out of date.
 */
export type Resource<T> = { readonly reload: () => void } & (
  | { readonly status: "loading"; readonly data: null; readonly error: null }
  | { readonly status: "error"; readonly data: null; readonly error: ApiError }
  | { readonly status: "ready"; readonly data: T; readonly error: ApiError | null }
);

interface Settled<T> {
  readonly key: string;
  readonly data: T | null;
  readonly error: ApiError | null;
}

/**
 * Load something from the API, and load it again each second while `pollWhile(data)` is true.
 *
 * `key` names what is loaded, such as the run ID. A new key starts from `loading`, so data of one run never
 * shows under the address of another. Unmounting cancels the request and the timer.
 *
 *   const run = useResource(runId, (signal) => api.getRun(runId, signal), (data) => isActive(data.run));
 */
export function useResource<T>(
  key: string,
  load: (signal: AbortSignal) => Promise<T>,
  pollWhile: (data: T) => boolean = () => false,
): Resource<T> {
  const [settled, setSettled] = useState<Settled<T> | null>(null);
  const [version, setVersion] = useState(0);
  const latest = useRef<Settled<T> | null>(null);
  const onLoad = useEffectEvent(load);
  const shouldPoll = useEffectEvent(pollWhile);

  useEffect(() => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;

    const settle = (next: Settled<T>) => {
      latest.current = next;
      setSettled(next);
      // One failed poll must not end polling: the run is still active on the server.
      if (next.data !== null && shouldPoll(next.data)) timer = setTimeout(refresh, POLL_INTERVAL_MS);
    };
    const refresh = async () => {
      try {
        const data = await onLoad(controller.signal);
        if (!controller.signal.aborted) settle({ key, data, error: null });
      } catch (error) {
        if (controller.signal.aborted) return;
        const kept = latest.current?.key === key ? latest.current.data : null;
        settle({ key, data: kept, error: toApiError(error) });
      }
    };

    void refresh();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [key, version]);

  const reload = useCallback(() => setVersion((current) => current + 1), []);
  if (settled === null || settled.key !== key) return { status: "loading", data: null, error: null, reload };
  if (settled.data !== null) return { status: "ready", data: settled.data, error: settled.error, reload };
  if (settled.error !== null) return { status: "error", data: null, error: settled.error, reload };
  return { status: "loading", data: null, error: null, reload };
}
