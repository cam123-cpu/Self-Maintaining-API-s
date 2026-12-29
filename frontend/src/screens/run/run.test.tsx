import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { loadSample } from "../../api/samples.ts";
import { CHECK_NAMES, type Check, type RunDetail } from "../../api/types.ts";
import { openScreen } from "./testing.tsx";
import { blocking, consequence } from "./words.ts";

const sample = (name: string) => loadSample<RunDetail>(`run_detail.${name}`);

/** Opens a finished sample with some fields replaced. */
function openWith(name: string, changes: Partial<RunDetail>) {
  const detail = { ...sample(name), ...changes };
  openScreen(`/runs/${detail.run.id}`, { replies: { [`GET /runs/${detail.run.id}`]: detail } });
}

const section = async (name: string) => within(await screen.findByRole("region", { name }));
const row = (name: string) => within(screen.getByRole("rowheader", { name }).closest("tr") as HTMLElement);

describe("affected code", () => {
  it("separates fixed code from code left alone, and says who wrote each fix", async () => {
    openScreen("/runs/run_b2draftai");
    const code = await section("Affected code");
    expect(code.getByRole("heading", { name: "Fixed: 2" })).toBeTruthy();
    expect(code.getByRole("heading", { name: "Left alone: 2" })).toBeTruthy();
    expect(code.queryByRole("heading", { name: /Needs a model/ })).toBeNull();
    expect(code.getAllByText("AI-written")).toHaveLength(1);
    expect(code.getAllByText("Written by a rule")).toHaveLength(1);
    expect(code.getByText("The provider removed risk_score and names no replacement")).toBeTruthy();
    expect(code.getByRole("region", { name: "Unchanged code at line 24" }).textContent).toContain("risk_score");
    expect(code.queryByRole("alert")).toBeNull();
  });

  it("warns that an incomplete search may have missed code, and lists the files", async () => {
    openScreen("/runs/run_d4reportonly");
    expect(await screen.findByText("The search was incomplete")).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Needs a model: 1" })).toBeTruthy();
    expect(screen.getByRole("rowheader", { name: "reports/legacy.py" })).toBeTruthy();
    expect(screen.getByText("Could not be parsed")).toBeTruthy();
  });

  it("leads with the real reason, and does not call a file it never reads unparsable", async () => {
    const detail = "It names this API or package, and this kind of file is not read";
    openWith("report_only", { skipped: [{ path: "web/Pay.vue", code: "parse_error", detail }] });
    await screen.findByRole("rowheader", { name: "web/Pay.vue" });
    expect(row("web/Pay.vue").getAllByRole("cell").map((cell) => cell.textContent)).toEqual([
      detail,
      "This kind of file is not read",
    ]);
    expect(screen.queryByText("Could not be parsed")).toBeNull();
  });

  it("never says that nothing was found when files were missed", async () => {
    const { run } = sample("report_only");
    openWith("report_only", { sites: [], run: { ...run, sites_total: 0 } });
    expect(await screen.findByText("None found in the files that could be searched")).toBeTruthy();
    expect(screen.queryByText("No affected code was found")).toBeNull();
  });

  it("does not call an edit fixed when it was refused", async () => {
    openScreen("/runs/run_e5rejected");
    const code = await section("Affected code");
    expect(code.getByRole("heading", { name: "Fix written, then refused: 1" })).toBeTruthy();
    expect(code.queryByRole("heading", { name: /^Fixed/ })).toBeNull();
  });

  it.each([
    [true, "Yes"],
    [false, "No"],
    [null, "Not run"],
  ])("shows a test that reached the code: %s as %s", async (executed, word) => {
    const { verification } = sample("draft");
    if (!verification) throw new Error("the sample has no checks");
    const sites = verification.sites.map((site) => ({ ...site, executed }));
    openWith("draft", { verification: { ...verification, sites } });
    const code = await section("Affected code");
    const answers = code.getAllByText("Run by a test").map((term) => term.nextElementSibling?.textContent);
    expect(answers).toEqual([word, word]);
  });
});

describe("result", () => {
  it("says that a dry run sent nothing, and links to the pull request", async () => {
    openScreen("/runs/run_b2draftai");
    expect(await screen.findByText("Dry run, nothing was sent")).toBeTruthy();
    const link = screen.getByRole("link", { name: "See the pull request" });
    expect(link.getAttribute("href")).toBe("/runs/run_b2draftai/pull-request");
  });

  it("does not claim a dry run when the pull request went to GitHub", async () => {
    const { delivery } = sample("draft");
    if (!delivery) throw new Error("the sample has no delivery");
    openWith("draft", { delivery: { ...delivery, mode: "github", state: "open" } });
    await screen.findByText("Partly verified");
    expect(screen.queryByText("Dry run, nothing was sent")).toBeNull();
  });

  it("says that a run which was stopped had already sent its branch", async () => {
    const { delivery, run } = sample("draft");
    if (!delivery) throw new Error("the sample has no delivery");
    const detail = "The change is on branch sma/0123456789abcdef, without a pull request";
    openWith("draft", {
      run: { ...run, status: "cancelled", outcome: null, label: null },
      delivery: { ...delivery, mode: "github", state: "branch_pushed", detail },
    });
    const notice = (await screen.findByText("Something was already sent to GitHub")).parentElement;
    expect(notice?.textContent).toContain(detail);
  });

  it("names the check that refused the fix", async () => {
    openScreen("/runs/run_e5rejected");
    const notice = (await screen.findByText("Why it was refused")).parentElement as HTMLElement;
    expect(within(notice).getAllByRole("listitem").map((item) => item.textContent)).toEqual([
      "Did not pass: New code matches the new API. POST /payment-links has no request field expiresAt",
    ]);
    expect((await section("Patch")).getByText("Refused. Do not use this patch.")).toBeTruthy();
  });

  it("puts the required upgrade before the facts", async () => {
    openScreen("/runs/run_c3patchonly");
    const notice = (await screen.findByText("Before you merge")).parentElement;
    expect(notice?.textContent).toContain("Merge this together with the move to AcmePay API version 2026-10-01");
    expect(screen.getByRole("link", { name: "See why there is no pull request" })).toBeTruthy();
  });

  it("shows a tool error as an error and draws no conclusion from it", async () => {
    openScreen("/runs/run_f6toolerror");
    const alert = within(await screen.findByRole("alert"));
    expect(alert.getByText("The run failed, so it says nothing about this repository")).toBeTruthy();
    expect(screen.getByText("The search did not finish")).toBeTruthy();
    expect(screen.queryByRole("link", { name: /pull request/ })).toBeNull();
  });

  it("says so when there is no such run, and can try again", async () => {
    openScreen("/runs/run_missing");
    expect(await screen.findByText("Could not load this run")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Try again" })).toBeTruthy();
  });
});

describe("checks", () => {
  it("lists every check, with a word for the ones that did not run", async () => {
    openScreen("/runs/run_e5rejected");
    await section("Checks");
    expect(screen.getByText("10 passed, 1 failed, 3 not run.")).toBeTruthy();
    const table = screen.getByRole("table", { name: "Checks of the patch" });
    expect(within(table).getAllByRole("rowheader")).toHaveLength(CHECK_NAMES.length);
    const tests = row("Tests after the change");
    expect(tests.getByText("Not run").className).toContain("badge-neutral");
    expect(tests.queryByText("Passed")).toBeNull();
    expect(row("New code matches the new API").getByText("No pull request")).toBeTruthy();
  });

  it("names tests that broke or disappeared", async () => {
    const { verification } = sample("draft");
    if (!verification?.tests) throw new Error("the sample has no tests");
    const { before, after } = verification.tests;
    const cases = after.cases.filter((item) => item.name !== "creates a payment");
    openWith("draft", { verification: { ...verification, tests: { before, after: { ...after, cases } } } });
    const title = await screen.findByRole("heading", { name: "1 test passed before and did not pass after" });
    expect(title.nextElementSibling?.textContent).toBe("creates a payment");
  });

  const check = (name: Check["name"], status: Check["status"]): Check => ({
    name,
    status,
    detail: "x",
    command: null,
    duration_ms: null,
  });

  it("blocks for a required check that did not run, but not for an optional one", () => {
    const checks = [
      check("secrets", "not_run"),
      check("parses", "passed"),
      check("new_contract", "inconclusive"),
      check("types_delta", "not_run"),
      check("tests_baseline", "failed"),
      check("tests_after", "failed"),
      check("sites_resolved", "failed"),
    ];
    expect(blocking(checks).map((item) => item.name)).toEqual(["secrets", "tests_after"]);
    expect(consequence(check("sites_resolved", "failed"))).toBe("Lowers the label");
    expect(consequence(check("types_delta", "not_run"))).toBeNull();
  });
});

describe("second opinion", () => {
  it("lists objections with their place", async () => {
    const { sites } = sample("draft");
    const site = sites[1]?.site;
    if (!site) throw new Error("the sample has no second site");
    openWith("draft", {
      review: {
        status: "objections",
        objections: [{ site_id: site.id, code: "wrong_value", detail: "Seconds are not milliseconds" }],
        not_run_reason: null,
      },
    });
    const review = await section("Second opinion on AI edits");
    expect(review.getByText("1 objection")).toBeTruthy();
    expect(review.getByRole("listitem").textContent).toBe(
      "src/checkout.ts:5Wrong value: Seconds are not milliseconds",
    );
  });

  it("does not treat silence as a pass", async () => {
    openScreen("/runs/run_b2draftai");
    const review = await section("Second opinion on AI edits");
    expect(review.getByText("No objection").className).toContain("badge-neutral");
  });
});

describe("an active run", () => {
  it("counts what was found and stops only after a confirmation", async () => {
    const requests = openScreen("/runs/run_g7running");
    expect(await screen.findByText("3 affected places found")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Stop this run" }));
    expect(requests).not.toContain("POST /runs/run_g7running/cancel");
    const dialog = within(screen.getByRole("dialog", { name: "Stop this run?" }));
    fireEvent.click(dialog.getByRole("button", { name: "Stop this run" }));
    expect(await screen.findByText("The run was stopped before it had a result.")).toBeTruthy();
    expect(requests).toContain("POST /runs/run_g7running/cancel");
    expect(screen.queryByRole("button", { name: "Stop this run" })).toBeNull();
  });

  it("shows why it could not be stopped, and then the state it is really in", async () => {
    let current = sample("running");
    openScreen("/runs/run_g7running", {
      replies: {
        "GET /runs/run_g7running": () => ({ status: 200, body: current }),
        "POST /runs/run_g7running/cancel": () => {
          current = { ...sample("verified"), run: { ...sample("verified").run, id: "run_g7running" } };
          return { status: 409, body: { error: { code: "invalid_request", message: "This run has already ended" } } };
        },
      },
    });
    fireEvent.click(await screen.findByRole("button", { name: "Stop this run" }));
    const dialog = within(screen.getByRole("dialog"));
    fireEvent.click(dialog.getByRole("button", { name: "Stop this run" }));
    expect(await dialog.findByText("This run has already ended")).toBeTruthy();
    fireEvent.click(dialog.getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.getByText("Verified")).toBeTruthy());
  });
});
