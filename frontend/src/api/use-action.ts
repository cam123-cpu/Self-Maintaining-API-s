import { useEffect, useRef, useState } from "react";
import { type ApiError, toApiError } from "./client.ts";

export interface Action<Args extends readonly unknown[]> {
  /** Resolves to true on success. Never throws: a failure is in `error`. Ignored while `pending`. */
  readonly run: (...args: Args) => Promise<boolean>;
  readonly pending: boolean;
  readonly error: ApiError | null;
  readonly clearError: () => void;
}

/** State of one write, for a button or a dialog. */
export function useAction<Args extends readonly unknown[]>(
  perform: (...args: Args) => Promise<unknown>,
): Action<Args> {
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  // State updates too late to stop a double click.
  const busy = useRef(false);
  const mounted = useRef(true);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  async function run(...args: Args): Promise<boolean> {
    if (busy.current) return false;
    busy.current = true;
    setPending(true);
    setError(null);
    try {
      await perform(...args);
      return true;
    } catch (caught) {
      if (mounted.current) setError(toApiError(caught));
      return false;
    } finally {
      busy.current = false;
      if (mounted.current) setPending(false);
    }
  }

  return { run, pending, error, clearError: () => setError(null) };
}
