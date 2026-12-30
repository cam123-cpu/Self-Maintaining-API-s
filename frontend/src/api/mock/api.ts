import { isActive } from "../client.ts";
import { loadSample } from "../samples.ts";
import {
  type ChangeSpec,
  type ChangeView,
  type DecisionRequest,
  type DetectRequest,
  type Detection,
  type ArtifactIdentity,
  type ErrorBody,
  type EvalResponse,
  type PullRequestView,
  type ReleaseDetail,
  type ReleaseListResponse,
  type ReleaseSummary,
  type RepoListResponse,
  type RepoPatch,
  type RunCreateRequest,
  type RunDetail,
  type RunListResponse,
  type StageView,
  type StatusResponse,
} from "../types.ts";

/**
 * default  samples with one run in progress        empty    a new installation, offline and without a key
 * stopped  the kill switch is on                   error    every call fails
 * outdated data of an earlier version that has to be compared again, which then failed on a wrong file
 */
export const SCENARIOS = ["default", "empty", "stopped", "error", "outdated"] as const;
export type Scenario = (typeof SCENARIOS)[number];

export interface Reply {
  readonly status: number;
  readonly body: unknown;
}

const NOW = "2026-12-28T15:05:00Z";

const fail = (status: number, code: string, message: string): Reply => ({
  status,
  body: { error: { code, message } satisfies ErrorBody },
});
/** The words of backend/sma/db.py. */
const outdated = (): Reply =>
  fail(
    409,
    "release_outdated",
    "This release was saved before we checked which package and version its files are. " +
      "Compare the two versions again, then approve the changes again",
  );
/** The words of backend/sma/api/views.py. */
const outdatedRun = (id = ""): Reply =>
  fail(
    409,
    "release_outdated",
    "This run used a release that was saved before we checked which package and version its files are, " +
      `so it can only be listed. Nothing was deleted: if it wrote a patch, that is still in runs/${id} in the data folder. ` +
      "Compare the two versions again and start a new run to see a current result",
  );
const WRONG_FILE: Detection = {
  id: "det_wrongfile01",
  provider: "acmepay",
  from_version: "4.2.0",
  to_version: "5.0.1",
  status: "failed",
  created_at: NOW,
  release_id: null,
  error: {
    code: "artifact_identity",
    message: "the new file is not proved to be acmepay 5.0.1: it states the version '5.0.0', not '5.0.1'",
  },
};
const ok = (body: unknown, status = 200): Reply => ({ status, body });

function sdkRelease(): ReleaseDetail {
  const summary = loadSample<ReleaseListResponse>("release_list_response.items").releases[1];
  const release = loadSample<{
    changes: ChangeSpec[];
    from_identity: ArtifactIdentity;
    to_identity: ArtifactIdentity;
  }>("release.ts_sdk");
  if (!summary) throw new Error("the release list sample has no second release");
  return {
    summary,
    from_identity: release.from_identity,
    to_identity: release.to_identity,
    crosscheck_notes: [],
    changes: release.changes.map((change) => ({
      change,
      title: `${change.location.symbol?.name ?? "A symbol"} changed`,
      fixability: "codemod",
      approval: null,
    })),
  };
}

function waitsForDecision(view: ChangeView): boolean {
  return view.change.replacement !== null && view.change.basis !== "prose" && view.approval === null;
}

/** A small copy of the backend, in memory. It keeps the rules the screens depend on and nothing else. */
export class MockApi {
  private readonly scenario: Scenario;
  private readonly status: StatusResponse;
  private readonly detections: Detection[];
  private readonly outdated: ReleaseListResponse["outdated"];
  private readonly pulls: PullRequestView[];
  private readonly planned = new Map<string, RunDetail>();
  private killSwitch: StatusResponse["kill_switch"];
  private releases: ReleaseDetail[];
  private repos: RepoListResponse["repos"];
  private runs: RunDetail[];
  private created = 0;

  constructor(scenario: Scenario) {
    const empty = scenario === "empty";
    this.scenario = scenario;
    this.status = loadSample(empty ? "status_response.offline" : "status_response.ready");
    this.killSwitch = scenario === "stopped" ? this.status.kill_switch : { engaged: false, changed_at: null };
    this.releases = empty ? [] : [loadSample<ReleaseDetail>("release_detail.acmepay"), sdkRelease()];
    this.detections = empty
      ? []
      : [...loadSample<ReleaseListResponse>("release_list_response.items").detections];
    this.repos = empty ? [] : loadSample<RepoListResponse>("repo_list_response.items").repos;
    this.pulls = empty
      ? []
      : ["verified", "draft", "patch_only", "report_only", "rejected"].map((name) =>
          loadSample<PullRequestView>(`pull_request_view.${name}`),
        );
    this.runs = empty
      ? []
      : ["running", "verified", "draft", "patch_only", "report_only", "rejected", "tool_error"].map((name) =>
          loadSample<RunDetail>(`run_detail.${name}`),
        );
    this.outdated = [];
    if (scenario === "outdated") {
      this.outdated = loadSample<ReleaseListResponse>("release_list_response.outdated").outdated;
      this.releases = [];
      this.detections = [WRONG_FILE];
      const release_id = this.outdated[0]?.id ?? "";
      this.runs = this.runs
        .filter((detail) => !isActive(detail.run))
        .map((detail) => ({ ...detail, run: { ...detail.run, release_id } }));
    }
    if (this.killSwitch.engaged) this.stopRuns();
  }

  handle(method: string, path: string, hasClientHeader: boolean, body: unknown): Reply {
    if (this.scenario === "error") {
      return fail(500, "internal_error", "The database could not be opened");
    }
    if (method !== "GET" && !hasClientHeader) {
      return fail(403, "missing_client_header", "This request needs the X-SMA-Client header");
    }
    const [resource, id, action] = path.split("/").filter(Boolean).map(decodeURIComponent);
    switch (`${method} ${resource}${id ? "/:id" : ""}${action ? `/${action}` : ""}`) {
      case "GET status":
        this.advance();
        return ok(this.currentStatus());
      case "POST kill-switch":
        return this.setKillSwitch((body as { engaged: boolean }).engaged);
      case "GET releases":
        return ok({
          releases: this.releases.map((release) => release.summary),
          detections: this.detections,
          outdated: this.outdated,
        } satisfies ReleaseListResponse);
      case "POST releases/:id":
        return this.detect(body as DetectRequest);
      case "GET releases/:id":
        if (this.isOutdated(id)) return outdated();
        return this.find(this.releases.find((release) => release.summary.id === id));
      case "POST changes/:id/decision":
        return this.decide(id ?? "", body as DecisionRequest);
      case "GET repos":
        return ok({ repos: this.repos } satisfies RepoListResponse);
      case "PATCH repos/:id":
        return this.patchRepo(id ?? "", body as Partial<RepoPatch>);
      case "GET runs":
        return ok({ runs: this.runs.map((detail) => detail.run) } satisfies RunListResponse);
      case "POST runs":
        return this.createRun(body as RunCreateRequest);
      case "GET runs/:id":
        if (this.isRunOutdated(id)) return outdatedRun(id);
        return this.find(this.runs.find((detail) => detail.run.id === id));
      case "POST runs/:id/cancel":
        return this.cancel(id ?? "");
      case "GET runs/:id/pull-request":
        if (this.isRunOutdated(id)) return outdatedRun(id);
        return this.find(this.pulls.find((pull) => pull.run_id === id));
      case "GET evals":
        return ok(
          loadSample<EvalResponse>(this.scenario === "empty" ? "eval_response.empty" : "eval_response.items"),
        );
      default:
        return fail(404, "not_found", "There is nothing at this address");
    }
  }

  private isOutdated(releaseId: string | undefined): boolean {
    return this.outdated.some((release) => release.id === releaseId);
  }

  private isRunOutdated(runId: string | undefined): boolean {
    return this.isOutdated(this.runs.find((detail) => detail.run.id === runId)?.run.release_id);
  }

  private find(found: unknown): Reply {
    return found === undefined ? fail(404, "not_found", "There is nothing with this ID") : ok(found);
  }

  private currentStatus(): StatusResponse {
    return {
      ...this.status,
      kill_switch: this.killSwitch,
      active_run_id: this.runs.find((detail) => isActive(detail.run))?.run.id ?? null,
    };
  }

  private setKillSwitch(engaged: boolean): Reply {
    this.killSwitch = { engaged, changed_at: NOW };
    if (engaged) this.stopRuns();
    return ok(this.killSwitch);
  }

  private stopRuns(): void {
    this.planned.clear();
    this.runs = this.runs.map((detail) => (isActive(detail.run) ? cancelled(detail) : detail));
  }

  private detect(request: DetectRequest): Reply {
    const detection: Detection = {
      id: `det_mock${String(this.detections.length).padStart(6, "0")}`,
      ...request,
      status: "failed",
      created_at: NOW,
      release_id: null,
      error: { code: "unknown_provider", message: "The mock server cannot read provider files" },
    };
    this.detections.unshift(detection);
    return ok({ ...detection, status: "queued", error: null } satisfies Detection, 202);
  }

  private decide(changeId: string, request: DecisionRequest): Reply {
    const release = this.releases.find((item) => item.changes.some((view) => view.change.id === changeId));
    const view = release?.changes.find((item) => item.change.id === changeId);
    if (!release || !view) return this.find(undefined);
    if (request.fingerprint !== view.change.fingerprint) {
      return { status: 409, body: loadSample("error_response.stale_fingerprint") };
    }
    const inferred = view.change.replacement?.basis === "inferred";
    if (request.decision === "approve" && inferred && !request.confirm_replacement) {
      return fail(422, "invalid_request", "An inferred replacement needs a separate confirmation");
    }
    const decided: ChangeView = {
      ...view,
      approval: {
        change_id: changeId,
        fingerprint: request.fingerprint,
        decision: request.decision,
        replacement_confirmed: request.confirm_replacement,
        decided_at: NOW,
      },
    };
    const changes = release.changes.map((item) => (item === view ? decided : item));
    const summary: ReleaseSummary = {
      ...release.summary,
      awaiting_decision: changes.filter(waitsForDecision).length,
    };
    this.releases = this.releases.map((item) => (item === release ? { ...release, summary, changes } : item));
    return ok(decided);
  }

  private patchRepo(repoId: string, patch: Partial<RepoPatch>): Reply {
    const view = this.repos.find((item) => item.repo.id === repoId);
    if (!view) return this.find(undefined);
    const changed = {
      ...view,
      repo: {
        ...view.repo,
        allow_model: patch.allow_model ?? view.repo.allow_model,
        allow_unverified_draft: patch.allow_unverified_draft ?? view.repo.allow_unverified_draft,
      },
    };
    this.repos = this.repos.map((item) => (item === view ? changed : item));
    return ok(changed);
  }

  private createRun(request: RunCreateRequest): Reply {
    if (this.isOutdated(request.release_id)) return outdated();
    const repo = this.repos.find((view) => view.repo.id === request.repo_id);
    const release = this.releases.find((item) => item.summary.id === request.release_id);
    if (!repo || !release) return this.find(undefined);
    if (this.killSwitch.engaged) {
      return fail(409, "kill_switch_engaged", "Everything is stopped. Allow runs again first");
    }
    const same = (detail: RunDetail) =>
      detail.run.repo_id === request.repo_id && detail.run.release_id === request.release_id;
    if (this.runs.some((detail) => same(detail) && isActive(detail.run))) {
      return fail(409, "run_active", "A run for this repository and release is already in progress");
    }
    const finished = this.runs.find((detail) => same(detail) && detail.run.status === "finished");
    if (!finished) return fail(422, "invalid_request", "The samples have no result for this pair");

    this.created += 1;
    const id = `run_mock${String(this.created).padStart(4, "0")}`;
    const run = { ...finished.run, id, created_at: NOW };
    this.planned.set(id, { ...finished, run });
    const pull = this.pulls.find((item) => item.run_id === finished.run.id);
    if (pull) this.pulls.push({ ...pull, run_id: id });
    const queued: RunDetail = {
      ...loadSample<RunDetail>("run_detail.running"),
      run: {
        ...run,
        status: "queued",
        outcome: null,
        label: null,
        finished_at: null,
        sites_total: 0,
        sites_fixed: 0,
        cost_micro_usd: 0,
      },
      stages: finished.stages.map((stage) => pending(stage)),
      detected_version: null,
      scan_complete: null,
    };
    this.runs = [queued, ...this.runs];
    this.repos = this.repos.map((view) => (view === repo ? { ...view, last_run_id: id } : view));
    return ok(queued.run, 202);
  }

  private cancel(runId: string): Reply {
    const detail = this.runs.find((item) => item.run.id === runId);
    if (!detail) return this.find(undefined);
    if (!isActive(detail.run)) return fail(409, "invalid_request", "This run has already ended");
    this.planned.delete(runId);
    const ended = cancelled(detail);
    this.runs = this.runs.map((item) => (item === detail ? ended : item));
    return ok(ended.run);
  }

  /** A run started here moves one stage each time the status is read. The sample run stays where it is. */
  private advance(): void {
    this.runs = this.runs.map((detail) => {
      const final = this.planned.get(detail.run.id);
      if (!final) return detail;
      const next = detail.stages.findIndex((stage) => stage.status === "pending");
      if (next === -1) {
        this.planned.delete(detail.run.id);
        return final;
      }
      const stages = final.stages.map((stage, index) => {
        if (index < next) return stage;
        return index === next ? { ...pending(stage), status: "running" as const } : pending(stage);
      });
      return { ...detail, run: { ...detail.run, status: "running" }, stages };
    });
  }
}

function pending(stage: StageView): StageView {
  return {
    name: stage.name,
    status: "pending",
    started_at: null,
    finished_at: null,
    detail: null,
    artifact_sha256: null,
  };
}

function cancelled(detail: RunDetail): RunDetail {
  return {
    ...detail,
    run: { ...detail.run, status: "cancelled", finished_at: NOW },
    stages: detail.stages.map((stage) => (stage.status === "running" ? pending(stage) : stage)),
  };
}
