import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { ReleaseDetail } from "../../api/types.ts";
import { testApp } from "../../app/test-app.tsx";

const { open, intercept, requests } = testApp();
const RELEASE = "rel_e69584b03bb9f04c";
const SDK = "rel_a1b298da1b096ecb";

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

  it("cannot start a run while everything is stopped, and warns about open decisions", async () => {
    open(`/changes/${SDK}`, "stopped");
    expect(await screen.findByText(/^2 changes still wait for your decision/)).toBeTruthy();
    const button = await screen.findByRole<HTMLButtonElement>("button", { name: "Start run" });
    expect(button.disabled).toBe(true);
    expect(screen.getByText(/^Everything is stopped\. Allow/)).toBeTruthy();
  });
});
