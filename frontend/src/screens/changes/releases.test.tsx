import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { loadSample } from "../../api/samples.ts";
import type { ReleaseDetail, ReleaseListResponse } from "../../api/types.ts";
import { testApp } from "../../app/test-app.tsx";

const { open, intercept, requests } = testApp();
const RELEASE = "rel_b1f20dbc824d7c7d";
const OUTDATED = "rel_0000000000000000";
const SDK = "rel_50baac4378ec755a";

const table = async (name: string) => within(await screen.findByRole("table", { name }));

describe("releases", () => {
  it("counts changes by effect, how many can be fixed and how many wait", async () => {
    open("/changes");
    const [, api, sdk] = (await table("Releases")).getAllByRole("row");
    expect(api?.textContent).toContain("Breaking 4");
    expect(api?.textContent).toContain("Breaks some callers 3");
    expect(api?.textContent).toContain("4 of 8");
    expect(api?.textContent).toContain("None needed");
    expect(sdk?.textContent).toContain("2 waiting");
  });

  it("shows why a comparison failed", async () => {
    open("/changes");
    const failed = await table("Comparisons in progress or failed");
    expect(failed.getByText("Failed")).toBeTruthy();
    expect(failed.getByText("The new description uses a remote $ref")).toBeTruthy();
  });

  it("says that a file without the right identity was not compared, and why", async () => {
    open("/changes", "outdated");
    const failed = await table("Comparisons in progress or failed");
    expect(failed.getByText("Failed: file not identified")).toBeTruthy();
    expect(failed.getByText(/^the new file is not proved to be acmepay 5\.0\.1: it states/)).toBeTruthy();
    expect(failed.getByText(/^Nothing was compared and no release was saved/)).toBeTruthy();
  });

  it("does not blame the file when a comparison failed for another reason", async () => {
    open("/changes");
    const failed = await table("Comparisons in progress or failed");
    expect(failed.queryByText(/file not identified|Nothing was compared/)).toBeNull();
    expect(screen.queryByRole("table", { name: "Releases to compare again" })).toBeNull();
  });

  it("lists releases to compare again apart, without a link that cannot work", async () => {
    open("/changes", "outdated");
    const outdated = await table("Releases to compare again");
    expect(outdated.getByRole("rowheader").textContent).toBe("acmepay-api 2026-01-15 to 2026-10-01");
    expect(outdated.queryByRole("link")).toBeNull();
    expect(screen.getByText("No release can be used yet")).toBeTruthy();
    expect(screen.queryByText("No release has been read yet")).toBeNull();
  });

  it("drops a release from that list once its versions were compared again", async () => {
    intercept("GET /releases", (reply) => {
      const { outdated } = loadSample<ReleaseListResponse>("release_list_response.outdated");
      const body = reply.body as ReleaseListResponse;
      return { ...reply, body: { ...body, outdated: outdated.map((item) => ({ ...item, compared_again: true })) } };
    });
    open("/changes");
    await table("Releases");
    expect(screen.queryByRole("table", { name: "Releases to compare again" })).toBeNull();
    expect(screen.queryByText("No release can be used yet")).toBeNull();
  });

  it("starts a comparison and loads the list again", async () => {
    open("/changes");
    await table("Releases");
    fireEvent.change(screen.getByLabelText(/^Provider/), { target: { value: " acmepay " } });
    fireEvent.change(screen.getByLabelText("From version"), { target: { value: "1" } });
    fireEvent.change(screen.getByLabelText("To version"), { target: { value: "2" } });
    fireEvent.click(screen.getByRole("button", { name: "Compare" }));
    expect(await screen.findByText("acmepay 1 to 2")).toBeTruthy();
    expect(requests()).toContain(
      'POST /releases/detect {"provider":"acmepay","from_version":"1","to_version":"2"}',
    );
  });

  it("keeps the typed values when a comparison is refused", async () => {
    intercept("POST /releases/detect", () => ({
      status: 422,
      body: { error: { code: "invalid_request", message: "the two versions are equal" } },
    }));
    open("/changes");
    await table("Releases");
    for (const label of [/^Provider/, "From version", "To version"]) {
      fireEvent.change(screen.getByLabelText(label), { target: { value: "x" } });
    }
    fireEvent.click(screen.getByRole("button", { name: "Compare" }));
    expect((await screen.findByRole("alert")).textContent).toContain("the two versions are equal");
    expect(screen.getByLabelText<HTMLInputElement>("From version").value).toBe("x");
  });

  it("has loading, empty and error states", async () => {
    const { unmount } = open("/changes", "empty");
    expect(await screen.findByText("Loading the releases")).toBeTruthy();
    expect(await screen.findByText("No release has been read yet")).toBeTruthy();
    unmount();
    open("/changes", "error");
    expect(await screen.findByText("Could not load the releases")).toBeTruthy();
  });
});

describe("one release", () => {
  it("separates what waits, what is decided and what is left to a person", async () => {
    open(`/changes/${RELEASE}`);
    expect((await table("Decided")).getAllByRole("row")).toHaveLength(6);
    const manual = await table("For you to fix by hand");
    expect(manual.getByRole("link", { name: "Rate limits are now counted per key" })).toBeTruthy();
    expect(manual.queryByText("Automatic")).toBeNull();
    expect(screen.queryByRole("table", { name: "Waiting for your decision" })).toBeNull();
    expect(screen.getByText("1 Oct 2026")).toBeTruthy();
  });

  it("says that no changes were found without a claim that all is fine", async () => {
    intercept(`GET /releases/${RELEASE}`, (reply) => ({
      ...reply,
      body: { ...(reply.body as ReleaseDetail), changes: [] },
    }));
    open(`/changes/${RELEASE}`);
    expect(await screen.findByText("No changes were found")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Start run" })).toBeNull();
  });

  it("shows what each file states, and does not claim that the publisher was checked", async () => {
    open(`/changes/${SDK}`);
    const [, old, current] = (await table("The two files we compared")).getAllByRole("row");
    expect(old?.textContent).toMatch(/^Old fileacmepay4\.2\.0Stated by the file, in package\.json[0-9a-f]{64}$/);
    expect(current?.textContent).toMatch(/^New fileacmepay5\.0\.0Stated by the file, in package\.json[0-9a-f]{64}$/);
    expect(screen.getByText(/not a forged file: we did not check who published them\.$/)).toBeTruthy();
    expect(screen.queryByText(/our catalog lists/)).toBeNull();
  });

  it.each([
    ["wheel_metadata", "Stated by the file, in METADATA", /^Each file states its own name/],
    ["openapi_info", "Stated by the file, in info", /^Each file states its own name/],
    ["catalog_hash", "SHA-256 matches our catalog", /^These files do not state their version/],
  ] as const)("explains the proof %s", async (method, words, intro) => {
    intercept(`GET /releases/${RELEASE}`, (reply) => {
      const body = reply.body as ReleaseDetail;
      const [from_identity, to_identity] = [body.from_identity, body.to_identity].map((item) => ({ ...item, method }));
      return { ...reply, body: { ...body, from_identity, to_identity } };
    });
    open(`/changes/${RELEASE}`);
    expect((await table("The two files we compared")).getAllByText(words)).toHaveLength(2);
    expect(screen.getByText(intro).textContent).toContain("did not check who published them");
  });

  it.each([
    [`/changes/${OUTDATED}`, "Could not load this release"],
    [`/changes/${OUTDATED}/chg_1`, "Could not load this change"],
    ["/runs/run_a1verified", "Could not load this run"],
    ["/runs/run_a1verified/pull-request", "Could not load this pull request"],
  ])("sends the reader of %s to compare again", async (address, title) => {
    open(address, "outdated");
    const alert = within(await screen.findByRole("alert"));
    expect(alert.getByText(title)).toBeTruthy();
    expect(alert.getByText(/Compare the two versions again/)).toBeTruthy();
    expect(alert.getByRole("link", { name: "Go to Changes to compare again" }).getAttribute("href")).toBe("/changes");
    expect(alert.queryByRole("button", { name: "Try again" })).toBeNull();
  });

  it("says where the patch of a run is that can only be listed", async () => {
    open("/runs/run_a1verified", "outdated");
    expect((await screen.findByRole("alert")).textContent).toContain("still in runs/run_a1verified in the data folder");
  });

  it("shows an unknown release as an error", async () => {
    open("/changes/rel_missing");
    expect(await screen.findByText("Could not load this release")).toBeTruthy();
  });

  it("starts a run and opens it", async () => {
    open(`/changes/${RELEASE}`);
    fireEvent.change(await screen.findByLabelText("Repository"), { target: { value: "repo_ledger-py" } });
    fireEvent.click(screen.getByRole("button", { name: "Start run" }));
    await waitFor(() => expect(screen.queryByRole("button", { name: "Start run" })).toBeNull());
    expect(requests()).toContain(`POST /runs {"repo_id":"repo_ledger-py","release_id":"${RELEASE}"}`);
  });

  it("explains why a run did not start", async () => {
    open(`/changes/${RELEASE}`);
    fireEvent.change(await screen.findByLabelText("Repository"), { target: { value: "repo_snack-shop-py" } });
    fireEvent.click(screen.getByRole("button", { name: "Start run" }));
    expect((await screen.findByRole("alert")).textContent).toContain("already in progress");
  });

  it("explains that a release has to be compared again when a run is refused for it", async () => {
    intercept("POST /runs", () => ({
      status: 409,
      body: { error: { code: "release_outdated", message: "Compare the two versions again" } },
    }));
    open(`/changes/${RELEASE}`);
    fireEvent.change(await screen.findByLabelText("Repository"), { target: { value: "repo_ledger-py" } });
    fireEvent.click(screen.getByRole("button", { name: "Start run" }));
    const alert = within(await screen.findByRole("alert"));
    expect(alert.getByText("The run did not start")).toBeTruthy();
    expect(alert.getByRole("link", { name: "Go to Changes to compare again" })).toBeTruthy();
  });

  it("cannot start a run while everything is stopped, and warns about open decisions", async () => {
    open(`/changes/${SDK}`, "stopped");
    expect(await screen.findByText(/^2 changes still wait for your decision/)).toBeTruthy();
    const button = await screen.findByRole<HTMLButtonElement>("button", { name: "Start run" });
    expect(button.disabled).toBe(true);
    expect(screen.getByText(/^Everything is stopped\. Allow/)).toBeTruthy();
  });
});
