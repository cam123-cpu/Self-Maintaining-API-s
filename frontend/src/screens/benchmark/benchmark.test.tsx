import { screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { loadSample } from "../../api/samples.ts";
import type { EvalMetric, EvalReport, EvalResponse, EvalSystemResult } from "../../api/types.ts";
import { openScreen } from "../run/testing.tsx";
import { metricRows } from "./metrics.tsx";
import { caution, percent, readGate } from "./words.ts";

const latest = (): EvalReport => {
  const report = loadSample<EvalResponse>("eval_response.items").latest;
  if (!report) throw new Error("the sample has no report");
  return report;
};
const openWith = (changes: Partial<EvalReport>) =>
  openScreen("/benchmark", { replies: { "GET /evals": { latest: { ...latest(), ...changes } } } });

const metric = (changes: Partial<EvalMetric>): EvalMetric => ({
  name: "codemod_false_edits",
  numerator: 0,
  denominator: 60,
  low: 0,
  high: 0.05,
  gate: "0",
  gate_passed: true,
  ...changes,
});
const result = (metrics: EvalMetric[], changes: Partial<EvalSystemResult> = {}): EvalSystemResult => ({
  system: "rules_only",
  split: "A",
  solved: 0,
  wrong_patch: 0,
  abstained: 0,
  tool_error: 0,
  metrics,
  cost_micro_usd: 0,
  duration_ms: 0,
  ...changes,
});
const cells = (table: string, index = 0) => {
  const row = within(screen.getByRole("table", { name: table })).getAllByRole("rowheader")[index]?.closest("tr");
  return [...(row?.children ?? [])].map((cell) => cell.textContent);
};

describe("benchmark", () => {
  it("puts wrong edits first, with counts, the interval and what zero does not show", async () => {
    openScreen("/benchmark");
    await screen.findByRole("heading", { name: "Wrong edits" });
    expect(screen.getAllByRole("heading", { level: 2 })[0]?.textContent).toBe("Wrong edits");
    expect(cells("Wrong edits")).toEqual([
      "Edits by rules where none belongedNone seen, but the real rate could be as high as 5%.",
      "Rules onlyRule cases",
      "0 of 600%",
      "0% to 5%",
      "MetMust be 0%",
    ]);
  });

  it("shows a missed goal, the notes and the known mistakes", async () => {
    openScreen("/benchmark");
    await screen.findByText("Invented sample data for tests. These are not measurements.");
    expect(cells("Other measures", 2)).toEqual([
      "Affected places that were found",
      "Rules onlyRule cases",
      "26 of 3086.7%",
      "69% to 96%",
      "MissedAt least 90%",
    ]);
    expect(cells("Known mistakes")[3]).toBe("app/limits.py:12");
  });

  it("never turns missing data into a zero or a pass", async () => {
    const empty = metric({ denominator: 0, low: null, high: null, gate_passed: null });
    openWith({ results: [result([empty, metric({ name: "no_op_edits", low: null, high: null })])] });
    await screen.findByRole("heading", { name: "Wrong edits" });
    expect(cells("Wrong edits").slice(2)).toEqual(["No data", "No data", "No dataMust be 0%"]);
    expect(cells("Wrong edits", 1)[3]).toBe("Not given");
  });

  it("says when wrong edits were not measured", async () => {
    openWith({ results: [], misses: [] });
    expect(await screen.findByText("Wrong edits were not measured")).toBeTruthy();
    expect(screen.getByText("No mistakes of the tool are listed in this report")).toBeTruthy();
  });

  it("lists wrong edits before missed places", async () => {
    const [miss] = latest().misses;
    if (!miss) throw new Error("the sample has no miss");
    openWith({ misses: [miss, { ...miss, kind: "tool_error" }, { ...miss, kind: "false_edit" }] });
    await screen.findByRole("heading", { name: "Known mistakes" });
    expect([0, 1, 2].map((index) => cells("Known mistakes", index)[2])).toEqual([
      "Edited code that needed no edit",
      "Missed an affected place",
      "The tool failed",
    ]);
  });

  it("keeps the mistakes of plain text search apart from the tool's own", async () => {
    const [miss] = latest().misses;
    if (!miss) throw new Error("the sample has no miss");
    openWith({ misses: [{ ...miss, system: "search_replace", kind: "false_edit" }] });
    expect(await screen.findByText("No mistakes of the tool are listed in this report")).toBeTruthy();
    const summary = screen.getByText("For comparison: 1 mistake of plain text search and replace");
    expect(summary.closest("details")?.open).toBe(false);
    expect(cells("Mistakes of text search and replace")[1]).toBe("Text search and replace");
  });

  it("claims something about real projects only with outside repositories", async () => {
    openWith({ results: [result([metric({})], { split: "C" })] });
    expect(await screen.findByText(/^Only the outside repositories say something/)).toBeTruthy();
  });

  it("explains how to run it when there is no report", async () => {
    openScreen("/benchmark", { scenario: "empty" });
    expect(await screen.findByText("The benchmark has not been run")).toBeTruthy();
    expect(screen.queryByRole("table")).toBeNull();
  });

  it("shows a failed load as an error", async () => {
    openScreen("/benchmark", { scenario: "error" });
    expect(await screen.findByText("Could not load the benchmark")).toBeTruthy();
  });
});

describe("numbers", () => {
  it.each([
    [0, "0%"],
    [0.0001, "under 0.1%"],
    [0.05, "5%"],
    [0.8667, "86.7%"],
    [0.9996, "over 99.9%"],
    [1, "100%"],
  ])("writes %s as %s", (share, text) => expect(percent(share)).toBe(text));

  it.each([
    ["0", 0, "Must be 0%"],
    ["1.0", 1, "Must be 100%"],
    [">= 0.95", 0.95, "At least 95%"],
    ["below 3", null, "below 3"],
    [">= 7", null, ">= 7"],
  ])("reads the goal %s", (gate, limit, text) => expect(readGate(gate)).toEqual({ limit, text }));

  it("adds the caution only to a wrong edit count of zero", () => {
    expect(caution(metric({}))).toContain("as high as 5%");
    expect(caution(metric({ high: null, low: null }))).toContain("does not show that the rate is zero");
    expect(caution(metric({ numerator: 1 }))).toBeNull();
    expect(caution(metric({ denominator: 0 }))).toBeNull();
    expect(caution(metric({ name: "site_recall" }))).toBeNull();
  });

  it("keeps the same measure of different systems together", () => {
    const rows = metricRows([
      result([metric({ name: "site_recall" }), metric({})], { system: "search_replace" }),
      result([metric({ name: "site_recall" }), metric({})], { system: "hybrid" }),
    ]);
    expect(rows.map((row) => `${row.metric.name} ${row.system}`)).toEqual([
      "codemod_false_edits hybrid",
      "codemod_false_edits search_replace",
      "site_recall hybrid",
      "site_recall search_replace",
    ]);
  });
});
