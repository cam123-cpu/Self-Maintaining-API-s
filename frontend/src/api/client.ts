import type {
  ChangeView,
  DecisionRequest,
  DetectRequest,
  Detection,
  ErrorBody,
  EvalResponse,
  KillSwitchState,
  PullRequestView,
  ReleaseDetail,
  ReleaseListResponse,
  RepoListResponse,
  RepoPatch,
  RunCreateRequest,
  RunDetail,
  RunListResponse,
  RunSummary,
  StatusResponse,
} from "./types.ts";

/**
 * Any failed call. `code` is the server's error code, or one of ours:
 * `unreachable` (no answer at all) and `bad_response` (an answer that is not the documented JSON).
 */
export class ApiError extends Error {
  readonly code: string;
  readonly status: number | null;

  constructor(code: string, message: string, status: number | null) {
    super(message);
    this.name = "ApiError";
    this.code = code;
    this.status = status;
  }
}

export function toApiError(error: unknown): ApiError {
  if (error instanceof ApiError) return error;
  return new ApiError("client_error", error instanceof Error ? error.message : String(error), null);
}

function readError(body: unknown): ErrorBody | null {
  if (typeof body !== "object" || body === null || !("error" in body)) return null;
  const error = body.error;
  if (typeof error !== "object" || error === null || !("code" in error) || !("message" in error)) return null;
  const { code, message } = error;
  return typeof code === "string" && typeof message === "string" ? { code, message } : null;
}

async function send(method: string, path: string, body?: unknown, signal?: AbortSignal): Promise<Response> {
  // The server refuses a write without this header: another site cannot add it without a CORS preflight.
  const headers: Record<string, string> = { Accept: "application/json", "X-SMA-Client": "dashboard" };
  const init: RequestInit = { method, headers, cache: "no-store" };
  if (signal) init.signal = signal;
  if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(body);
  }
  let response: Response;
  try {
    response = await fetch(`/api${path}`, init);
  } catch (error) {
    if (signal?.aborted) throw error;
    throw new ApiError(
      "unreachable",
      "The server did not answer. Check that `python -m sma serve` is running.",
      null,
    );
  }
  if (response.ok) return response;
  const known = readError(await response.json().catch(() => null));
  if (known) throw new ApiError(known.code, known.message, response.status);
  throw new ApiError(
    "bad_response",
    `The server answered ${response.status} without an explanation. Check that it is running.`,
    response.status,
  );
}

async function call<T>(method: string, path: string, body?: unknown, signal?: AbortSignal): Promise<T> {
  const response = await send(method, path, body, signal);
  try {
    return (await response.json()) as T;
  } catch (error) {
    if (signal?.aborted) throw error;
    throw new ApiError("bad_response", "The server's answer is not valid JSON.", response.status);
  }
}

const id = encodeURIComponent;

export const api = {
  getStatus: (signal?: AbortSignal) => call<StatusResponse>("GET", "/status", undefined, signal),
  setKillSwitch: (engaged: boolean) => call<KillSwitchState>("POST", "/kill-switch", { engaged }),

  listReleases: (signal?: AbortSignal) => call<ReleaseListResponse>("GET", "/releases", undefined, signal),
  getRelease: (releaseId: string, signal?: AbortSignal) =>
    call<ReleaseDetail>("GET", `/releases/${id(releaseId)}`, undefined, signal),
  detect: (request: DetectRequest) => call<Detection>("POST", "/releases/detect", request),
  decide: (changeId: string, request: DecisionRequest) =>
    call<ChangeView>("POST", `/changes/${id(changeId)}/decision`, request),

  listRepos: (signal?: AbortSignal) => call<RepoListResponse>("GET", "/repos", undefined, signal),
  // The contracts do not name the replies of these two writes, so callers load the new state again.
  patchRepo: async (repoId: string, patch: Partial<RepoPatch>): Promise<void> => {
    await send("PATCH", `/repos/${id(repoId)}`, patch);
  },
  cancelRun: async (runId: string): Promise<void> => {
    await send("POST", `/runs/${id(runId)}/cancel`);
  },

  createRun: (request: RunCreateRequest) => call<RunSummary>("POST", "/runs", request),
  listRuns: (signal?: AbortSignal) => call<RunListResponse>("GET", "/runs", undefined, signal),
  getRun: (runId: string, signal?: AbortSignal) =>
    call<RunDetail>("GET", `/runs/${id(runId)}`, undefined, signal),
  getPullRequest: (runId: string, signal?: AbortSignal) =>
    call<PullRequestView>("GET", `/runs/${id(runId)}/pull-request`, undefined, signal),

  getEvals: (signal?: AbortSignal) => call<EvalResponse>("GET", "/evals", undefined, signal),
};

/** The one test for "keep polling this run". */
export function isActive(run: RunSummary): boolean {
  return run.status === "queued" || run.status === "running";
}
