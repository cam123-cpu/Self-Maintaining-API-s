import { describe, expect, it } from "vitest";
import { loadSample } from "../samples.ts";
import type {
  ReleaseDetail,
  ReleaseListResponse,
  RunDetail,
  RunListResponse,
  RunSummary,
  StatusResponse,
} from "../types.ts";
import { MockApi } from "./api.ts";

const PAIR = loadSample("run_create_request.shop");
const read = <T>(mock: MockApi, path: string) => mock.handle("GET", path, false, null).body as T;

describe("mock API", () => {
  it("refuses a write without the client header", () => {
    const mock = new MockApi("default");
    expect(mock.handle("POST", "/kill-switch", false, { engaged: true }).status).toBe(403);
    expect(read<StatusResponse>(mock, "/status").kill_switch.engaged).toBe(false);
  });

  it("runs a new run stage by stage to a finished result", () => {
    const mock = new MockApi("default");
    expect(mock.handle("POST", "/runs", true, PAIR)).toMatchObject({ body: { error: { code: "run_active" } } });
    mock.handle("POST", "/runs/run_g7running/cancel", true, null);
    const { id } = mock.handle("POST", "/runs", true, PAIR).body as RunSummary;
    const seen = new Set<string>();
    for (let poll = 0; poll < 8; poll += 1) {
      seen.add(read<RunDetail>(mock, `/runs/${id}`).run.status);
      mock.handle("GET", "/status", false, null);
    }
    expect([...seen]).toEqual(["queued", "running"]);
    expect(read<RunDetail>(mock, `/runs/${id}`).run).toMatchObject({ id, status: "finished", label: "verified" });
    expect(read(mock, `/runs/${id}/pull-request`)).toMatchObject({ run_id: id, kind: "pull_request" });
    expect(read<StatusResponse>(mock, "/status").active_run_id).toBeNull();
  });

  it("stops active runs with the kill switch and then refuses new ones", () => {
    const mock = new MockApi("default");
    mock.handle("POST", "/kill-switch", true, { engaged: true });
    expect(read<RunDetail>(mock, "/runs/run_g7running").run.status).toBe("cancelled");
    expect(mock.handle("POST", "/runs", true, PAIR)).toMatchObject({
      status: 409,
      body: { error: { code: "kill_switch_engaged" } },
    });
  });

  it("records a decision, but not for an old version of the change", () => {
    const mock = new MockApi("default");
    const sdk = "/releases/rel_50baac4378ec755a";
    const change = read<ReleaseDetail>(mock, sdk).changes[0]?.change;
    const decide = (fingerprint: string) =>
      mock.handle("POST", `/changes/${change?.id}/decision`, true, {
        decision: "approve",
        fingerprint,
        confirm_replacement: false,
      });
    expect(decide("0".repeat(64)).status).toBe(409);
    expect(read<ReleaseDetail>(mock, sdk).summary.awaiting_decision).toBe(2);
    expect(decide(change?.fingerprint ?? "").status).toBe(200);
    expect(read<ReleaseDetail>(mock, sdk).summary.awaiting_decision).toBe(1);
  });

  it("needs a separate confirmation for an inferred replacement", () => {
    const mock = new MockApi("default");
    const request = { ...loadSample<object>("decision_request.approve"), confirm_replacement: false };
    expect(mock.handle("POST", "/changes/chg_3f8f293d60e72222/decision", true, request).status).toBe(422);
  });

  it("keeps outdated releases in the list and refuses everything else about them", () => {
    const mock = new MockApi("outdated");
    const { releases, outdated } = read<ReleaseListResponse>(mock, "/releases");
    expect(releases).toEqual([]);
    expect(read<RunListResponse>(mock, "/runs").runs).toHaveLength(6);
    for (const path of [`/releases/${outdated[0]?.id}`, "/runs/run_a1verified", "/runs/run_a1verified/pull-request"]) {
      expect(mock.handle("GET", path, false, null), path).toMatchObject({
        status: 409,
        body: { error: { code: "release_outdated" } },
      });
    }
    const request = { repo_id: "repo_ledger-py", release_id: outdated[0]?.id };
    expect(mock.handle("POST", "/runs", true, request).status).toBe(409);
  });

  it("has an empty and a failing scenario", () => {
    expect(read(new MockApi("empty"), "/runs")).toEqual({ runs: [] });
    expect(read(new MockApi("empty"), "/evals")).toEqual({ latest: null });
    expect(new MockApi("error").handle("GET", "/status", false, null).status).toBe(500);
    expect(new MockApi("default").handle("GET", "/nothing", false, null).status).toBe(404);
  });
});
