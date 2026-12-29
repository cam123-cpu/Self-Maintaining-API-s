import { fireEvent, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { testApp } from "../../app/test-app.tsx";

const { open, intercept, requests } = testApp();

const repo = async (name: string) => within(await screen.findByRole("region", { name }));
const patches = () => requests().filter((call) => call.startsWith("PATCH"));
const settings = async (name: string) =>
  within((await repo(name)).getByRole("list")).getAllByRole("listitem").map((item) => item.textContent);

describe("repositories", () => {
  it("shows where the code is, the version with its source, and the last run", async () => {
    open("/repos");
    const shop = await repo("snack-shop-py");
    expect(shop.getByText("fixtures/repos/snack-shop-py")).toBeTruthy();
    expect(shop.getByText(/^2026-01-15/).closest("dd")?.textContent).toBe(
      "2026-01-15, from the request header in app/payments.py",
    );
    expect(shop.getByRole("link", { name: "Open the last run" }).getAttribute("href")).toBe("/runs/run_g7running");
    expect((await repo("ledger-py")).getByText("Not found in the code")).toBeTruthy();
    expect((await repo("reports-py")).getByText("acme-snacks/reports")).toBeTruthy();
  });

  it("offers no control for what only the command line may change", async () => {
    open("/repos");
    const buttons = (await repo("reports-py")).getAllByRole("button").map((button) => button.textContent);
    expect(buttons).toEqual(["Turn on AI fixes for reports-py", "Turn on Drafts without tests for reports-py"]);
  });

  it("turns AI on only after a warning about where the code goes", async () => {
    open("/repos");
    fireEvent.click(await screen.findByRole("button", { name: "Turn on AI fixes for snack-shop-py" }));
    const dialog = within(screen.getByRole("dialog", { name: "Allow AI fixes?" }));
    expect(dialog.getByText(/sent to Anthropic, which keeps them for 30 days/)).toBeTruthy();
    expect(patches()).toEqual([]);
    fireEvent.click(dialog.getByRole("button", { name: "Turn on" }));
    expect(await screen.findByRole("button", { name: "Turn off AI fixes for snack-shop-py" })).toBeTruthy();
    // One setting only: a stale page must not switch the other one.
    expect(patches()).toEqual(['PATCH /repos/repo_snack-shop-py {"allow_model":true}']);
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("changes nothing when the warning is cancelled", async () => {
    open("/repos");
    fireEvent.click(await screen.findByRole("button", { name: "Turn on Drafts without tests for ledger-py" }));
    const dialog = within(screen.getByRole("dialog", { name: "Allow drafts without tests?" }));
    expect(dialog.getByText(/access to your secrets/)).toBeTruthy();
    fireEvent.click(dialog.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(patches()).toEqual([]);
  });

  it("turns a setting off at once", async () => {
    open("/repos");
    fireEvent.click(await screen.findByRole("button", { name: "Turn off AI fixes for snack-shop-ts" }));
    expect(await screen.findByRole("button", { name: "Turn on AI fixes for snack-shop-ts" })).toBeTruthy();
    expect(patches()).toEqual(['PATCH /repos/repo_snack-shop-ts {"allow_model":false}']);
  });

  it("shows a refused change next to the setting and keeps the old state", async () => {
    intercept("PATCH /repos/repo_snack-shop-ts", () => ({
      status: 500,
      body: { error: { code: "internal_error", message: "Disk full" } },
    }));
    open("/repos");
    fireEvent.click(await screen.findByRole("button", { name: "Turn off AI fixes for snack-shop-ts" }));
    expect((await (await repo("snack-shop-ts")).findByRole("alert")).textContent).toContain("Disk full");
    expect((await settings("snack-shop-ts"))[0]).toMatch(/^AI fixesOn/);
  });

  it("says when AI is allowed but the server has no key", async () => {
    intercept("GET /status", (reply) => ({
      ...reply,
      body: { ...(reply.body as object), model: { available: false, model_id: "m", detail: "No API key" } },
    }));
    open("/repos");
    await screen.findByText("No AI fixes");
    expect((await settings("snack-shop-ts"))[0]).toContain("no effect now");
    expect((await settings("snack-shop-py"))[0]).not.toContain("no effect now");
  });

  it("has loading, empty and error states", async () => {
    const { unmount } = open("/repos", "empty");
    expect(await screen.findByText("Loading the repositories")).toBeTruthy();
    expect(await screen.findByText("No repository is registered")).toBeTruthy();
    unmount();
    open("/repos", "error");
    expect(await screen.findByText("Could not load the repositories")).toBeTruthy();
  });
});
