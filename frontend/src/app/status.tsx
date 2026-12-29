import { createContext, type ReactNode, useContext, useEffect, useRef } from "react";
import { useLocation } from "react-router";
import { api } from "../api/client.ts";
import type { StatusResponse } from "../api/types.ts";
import { type Resource, useResource } from "../api/use-resource.ts";

const StatusContext = createContext<Resource<StatusResponse> | null>(null);

/** Loads the server status for the whole app: on each new address, and each second while a run is active. */
export function StatusProvider({ children }: { readonly children: ReactNode }) {
  const status = useResource("status", api.getStatus, (data) => data.active_run_id !== null);
  const { pathname } = useLocation();
  const loadedFor = useRef(pathname);
  const { reload } = status;

  useEffect(() => {
    if (loadedFor.current === pathname) return;
    loadedFor.current = pathname;
    reload();
  }, [pathname, reload]);

  return <StatusContext value={status}>{children}</StatusContext>;
}

export function useStatus(): Resource<StatusResponse> {
  const status = useContext(StatusContext);
  if (status === null) throw new Error("useStatus needs a StatusProvider above it");
  return status;
}
