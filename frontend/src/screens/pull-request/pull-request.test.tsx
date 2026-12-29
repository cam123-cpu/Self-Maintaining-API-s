import { screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { loadSample } from "../../api/samples.ts";
import type { Delivery, PullRequestView } from "../../api/types.ts";
import { openScreen } from "../run/testing.tsx";

const ADDRESS = "/runs/run_b2draftai/pull-request";
const draft = () => loadSample<PullRequestView>("pull_request_view.draft");

describe("pull request", () => {
  it("is marked as a dry run and shows every character of the description", async () => {
    openScreen(ADDRESS);
    expect(await screen.findByText("Dry run")).toBeTruthy();
    expect(screen.getByText("Nothing was sent to GitHub. This is exactly what would be sent.")).toBeTruthy();
    expect(screen.getByRole("region", { name: "Pull request description" }).textContent).toBe(draft().body);
    expect(screen.getByText("Update AcmePay API usage for 2026-10-01")).toBeTruthy();
    expect(screen.getByText("A draft, which cannot be merged until someone marks it ready")).toBeTruthy();
    expect(screen.getByRole("region", { name: "Changes in src/checkout.ts" })).toBeTruthy();
  });

  it.each<[Delivery["state"], string]>([
    ["planned", "Not sent yet"],
    ["branch_pushed", "Partly sent"],
    ["open", "Open on GitHub"],
    ["merged", "Merged by a person"],
    ["closed_by_human", "Closed by a person"],
    ["blocked", "Blocked"],
  ])("in GitHub mode shows the state %s and never says dry run", async (state, title) => {
    const delivery = { ...loadSample<Delivery>("delivery.open"), state };
    openScreen(ADDRESS, {
      replies: { "GET /runs/run_b2draftai/pull-request": { ...draft(), dry_run: false, delivery } },
    });
    const main = within(await screen.findByRole("main"));
    expect(await main.findByText(title)).toBeTruthy();
    expect(main.queryByText("Dry run")).toBeNull();
    expect(main.getByRole("link", { name: /^See it on GitHub/ }).getAttribute("href")).toBe(delivery.url);
  });

  it("says why there is none, and warns about a refused patch", async () => {
    openScreen("/runs/run_e5rejected/pull-request");
    expect(await screen.findByText("No pull request for this run")).toBeTruthy();
    expect(screen.getByText("A required check failed: new_contract")).toBeTruthy();
    expect(screen.getByText("Refused. Do not use this patch.")).toBeTruthy();
    expect(within(screen.getByRole("main")).queryByText("Dry run")).toBeNull();
  });

  it("shows the report when a run has one instead", async () => {
    const view = { ...loadSample<PullRequestView>("pull_request_view.report_only"), body: "- Choose a text" };
    openScreen("/runs/run_d4reportonly/pull-request", {
      replies: { "GET /runs/run_d4reportonly/pull-request": view },
    });
    expect((await screen.findAllByRole("region", { name: "Report" }))[0]?.textContent).toContain(
      "- Choose a text",
    );
  });

  it("does not ask for a pull request while the run is active", async () => {
    const requests = openScreen("/runs/run_g7running/pull-request");
    expect(await screen.findByText("The run has not finished")).toBeTruthy();
    expect(requests).not.toContain("GET /runs/run_g7running/pull-request");
  });

  it("treats a missing pull request as none, not as an error", async () => {
    openScreen("/runs/run_f6toolerror/pull-request");
    expect(await screen.findByText("No pull request")).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("shows a server failure as an error", async () => {
    openScreen(ADDRESS, {
      replies: {
        "GET /runs/run_b2draftai/pull-request": () => ({
          status: 500,
          body: { error: { code: "internal_error", message: "The artifact is missing" } },
        }),
      },
    });
    expect(await screen.findByText("Could not load this pull request")).toBeTruthy();
    expect(screen.getByText("The artifact is missing")).toBeTruthy();
  });
});
