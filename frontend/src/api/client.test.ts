import { beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, api } from "./client.ts";
import { loadSample } from "./samples.ts";
import type { StatusResponse } from "./types.ts";

const fetchMock = vi.fn<typeof fetch>();

beforeEach(() => {
  fetchMock.mockReset();
  vi.stubGlobal("fetch", fetchMock);
});

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });

describe("api", () => {
  it("returns the body and passes the abort signal on", async () => {
    const sample = loadSample<StatusResponse>("status_response.ready");
    fetchMock.mockResolvedValue(json(sample));
    const { signal } = new AbortController();
    expect(await api.getStatus(signal)).toEqual(sample);
    expect(fetchMock).toHaveBeenCalledWith("/api/status", expect.objectContaining({ method: "GET", signal }));
  });

  it.each([
    ["decide", () => api.decide("chg_1", loadSample("decision_request.approve")), "POST", "/api/changes/chg_1/decision"],
    ["patchRepo", () => api.patchRepo("repo_a", { allow_model: true }), "PATCH", "/api/repos/repo_a"],
    ["createRun", () => api.createRun(loadSample("run_create_request.shop")), "POST", "/api/runs"],
    ["cancelRun", () => api.cancelRun("run_a"), "POST", "/api/runs/run_a/cancel"],
    ["detect", () => api.detect(loadSample("detect_request.acmepay")), "POST", "/api/releases/detect"],
    ["setKillSwitch", () => api.setKillSwitch(true), "POST", "/api/kill-switch"],
  ])("%s sends the client header", async (_name, write, method, url) => {
    fetchMock.mockResolvedValue(json({}));
    await write();
    const [address, init] = fetchMock.mock.calls[0] ?? [];
    expect(address).toBe(url);
    expect(init?.method).toBe(method);
    expect(new Headers(init?.headers).get("X-SMA-Client")).toBeTruthy();
  });

  it("escapes an ID from the address bar, so it cannot reach another route", async () => {
    fetchMock.mockResolvedValue(json({}));
    await api.getRun("../kill-switch?x");
    expect(fetchMock.mock.calls[0]?.[0]).toBe("/api/runs/..%2Fkill-switch%3Fx");
  });

  it("keeps the server's error code", async () => {
    fetchMock.mockResolvedValue(json(loadSample("error_response.stale_fingerprint"), 409));
    const error = await api.setKillSwitch(true).catch((caught: unknown) => caught);
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ code: "stale_fingerprint", status: 409, message: /Review it again/ });
  });

  it.each([
    ["an error page", new Response("<h1>Bad gateway</h1>", { status: 502 }), 502],
    ["an error in another format", json({ detail: "Not Found" }, 404), 404],
    ["a page instead of JSON", new Response("<!doctype html>", { status: 200 }), 200],
  ])("reports %s as bad_response", async (_name, response, status) => {
    fetchMock.mockResolvedValue(response);
    await expect(api.listRuns()).rejects.toMatchObject({ code: "bad_response", status });
  });

  it("reports no answer as unreachable", async () => {
    fetchMock.mockRejectedValue(new TypeError("Failed to fetch"));
    await expect(api.listRuns()).rejects.toMatchObject({ code: "unreachable", status: null });
  });
});
