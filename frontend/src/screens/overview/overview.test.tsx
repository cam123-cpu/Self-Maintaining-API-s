import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { loadSample } from "../../api/samples.ts";
import type { ReleaseListResponse, RunListResponse } from "../../api/types.ts";
import { testApp } from "../../app/test-app.tsx";

const { open, intercept, use } = testApp();

const rowsOf = async (name: string) =>
  within(await screen.findByRole("table", { name })).getAllByRole("row").slice(1);

describe("overview", () => {
  it("lists only the changes that wait, with a link to decide", async () => {
    open("/");
    const rows = await rowsOf("Changes waiting for your decision");
    expect(rows.map((row) => within(row).getByRole("link").getAttribute("href"))).toEqual([
      "/changes/rel_50baac4378ec755a/chg_a4620563c969baac",
      "/changes/rel_50baac4378ec755a/chg_14f44069458c8f79",
    ]);
    expect(rows[0]?.textContent).toContain("acmepay 4.2.0 to 5.0.0");
  });

  it("says how many more wait when not all fit", async () => {
    intercept("GET /releases", (reply) => {
      const body = reply.body as ReleaseListResponse;
      const releases = body.releases.map((item) => ({ ...item, awaiting_decision: item.awaiting_decision && 9 }));
      return { ...reply, body: { ...body, releases } };
    });
    open("/");
    expect(await screen.findByRole("link", { name: "7 more changes to decide" })).toBeTruthy();
  });

  it("does not call saved releases that must be compared again nothing", async () => {
    open("/", "outdated");
    expect(await screen.findByText("No release can be used yet")).toBeTruthy();
    expect(screen.getByText(/^1 saved release must be compared again before you can use it/)).toBeTruthy();
    expect(screen.queryByText("No release has been read yet")).toBeNull();
  });

  it.each([true, false])("names releases to compare again next to usable ones (changes wait: %s)", async (wait) => {
    intercept("GET /releases", (reply) => {
      const body = reply.body as ReleaseListResponse;
      const old = { ...body.releases[0]!, id: "rel_0000000000000000" };
      const { id, provider, package: name, from_version, to_version, created_at } = old;
      const item = { id, provider, package: name, from_version, to_version, created_at, compared_again: false };
      const releases = wait ? body.releases : body.releases.map((release) => ({ ...release, awaiting_decision: 0 }));
      const done = { ...item, id: "rel_0000000000000002", compared_again: true };
      const outdated = [item, { ...item, id: "rel_0000000000000001" }, done];
      return { ...reply, body: { ...body, releases, outdated } satisfies ReleaseListResponse };
    });
    open("/");
    expect(await screen.findByText(/^2 saved releases must be compared again before you can use them/)).toBeTruthy();
    expect(screen.queryByText("Nothing waits for you") === null).toBe(wait);
  });

  it("does not ask again once the versions were compared again", async () => {
    intercept("GET /releases", (reply) => {
      const outdated = loadSample<ReleaseListResponse>("release_list_response.outdated").outdated;
      const body = reply.body as ReleaseListResponse;
      return { ...reply, body: { ...body, outdated: outdated.map((item) => ({ ...item, compared_again: true })) } };
    });
    open("/");
    expect((await rowsOf("Changes waiting for your decision")).length).toBeGreaterThan(0);
    expect(screen.queryByText(/must be compared again/)).toBeNull();
  });

  it("puts the active run first and shows the rest on request", async () => {
    open("/");
    let rows = await rowsOf("Recent runs");
    expect(rows).toHaveLength(5);
    expect(rows[0]?.textContent).toContain("Running");
    fireEvent.click(screen.getByRole("button", { name: "Show all 7 runs" }));
    rows = await rowsOf("Recent runs");
    expect(rows).toHaveLength(7);
  });

  it("does not show the zero of a failed run as a result", async () => {
    intercept("GET /runs", (reply) => ({
      ...reply,
      body: { runs: (reply.body as RunListResponse).runs.filter((run) => run.status === "tool_error") },
    }));
    open("/");
    const [row] = await rowsOf("Recent runs");
    expect(row?.textContent).toContain("Tool error");
    expect(row?.textContent).toContain("Not known");
    expect(row?.textContent).not.toMatch(/0 of 0|None found/);
  });

  it("does not count a refused fix as a fixed place", async () => {
    intercept("GET /runs", (reply) => ({
      ...reply,
      body: { runs: (reply.body as RunListResponse).runs.filter((run) => run.outcome === "rejected") },
    }));
    open("/");
    const [row] = await rowsOf("Recent runs");
    expect(row?.textContent).toContain("None, the fix was refused");
    expect(row?.textContent).not.toMatch(/\d of \d/);
  });

  it("explains what is off on a new installation, and what to do first", async () => {
    open("/", "empty");
    expect(await screen.findByText("No release has been read yet")).toBeTruthy();
    expect(await screen.findByText("No run yet")).toBeTruthy();
    const states = (await rowsOf("What is on and off")).map((row) => row.textContent);
    expect(states).toContainEqual(expect.stringMatching(/^AI fixesOffNo API key/));
    expect(states).toContainEqual(expect.stringMatching(/^Pull requestsDry run/));
    expect(states).toContainEqual(expect.stringMatching(/^oasdiffNot available/));
  });

  it("says that nothing waits only when releases exist", async () => {
    intercept("GET /releases", (reply) => {
      const body = reply.body as ReleaseListResponse;
      return { ...reply, body: { ...body, releases: body.releases.slice(0, 1) } };
    });
    open("/");
    expect(await screen.findByText("Nothing waits for you")).toBeTruthy();
  });

  it("shows each part loading, then failing, and recovers one part alone", async () => {
    let release = () => {};
    const held = new Promise<void>((resolve) => (release = resolve));
    for (const call of ["GET /runs", "GET /releases"]) intercept(call, (reply) => held.then(() => reply));
    open("/", "error");
    expect(await screen.findByText("Loading the runs")).toBeTruthy();
    expect(await screen.findByText("Loading the waiting changes")).toBeTruthy();
    release();
    const title = await screen.findByText("Could not load the runs");
    expect(await screen.findByText("Could not load the waiting changes")).toBeTruthy();
    use("default");
    const notice = title.closest<HTMLElement>('[role="alert"]');
    if (!notice) throw new Error("no notice");
    fireEvent.click(within(notice).getByRole("button", { name: "Try again" }));
    expect(await rowsOf("Recent runs")).toHaveLength(5);
    await waitFor(() => expect(screen.queryByText("Could not load the runs")).toBeNull());
    expect(screen.getByText("Could not load the waiting changes")).toBeTruthy();
  });
});
