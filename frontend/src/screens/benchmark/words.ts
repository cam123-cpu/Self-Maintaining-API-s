import type { EvalMetric, EvalMetricName, EvalMiss, EvalSplit, EvalSystem } from "../../api/types.ts";

export const METRIC_TEXT: Record<EvalMetricName, string> = {
  codemod_false_edits: "Edits by rules where none belonged",
  no_op_edits: "Edits in repositories that needed none",
  abstention_recall: "Left alone when no safe answer exists",
  site_precision: "Reported places that are really affected",
  site_recall: "Affected places that were found",
  strict_success: "Cases solved with no mistake",
  migration_coverage: "Needed edits that were made",
  test_pass_rate: "Cases whose tests pass afterwards",
};

/** Here a lower number is better. Everything else is better when higher. */
export const WRONG_EDIT_METRICS: readonly EvalMetricName[] = ["codemod_false_edits", "no_op_edits"];

export const SYSTEM_TEXT: Record<EvalSystem, string> = {
  hybrid: "Rules and model together",
  rules_only: "Rules only",
  model_structured: "Model with places we located",
  model_raw: "Model with the raw changelog",
  search_replace: "Text search and replace",
};

export const SPLIT_TEXT: Record<EvalSplit, string> = {
  A: "Rule cases",
  B: "Small repositories",
  C: "Outside repositories",
  D: "Nothing to change",
  E: "No safe answer",
};

export const MISS_TEXT: Record<EvalMiss["kind"], string> = {
  false_edit: "Edited code that needed no edit",
  wrong_edit: "Wrong edit",
  missed_site: "Missed an affected place",
  tool_error: "The tool failed",
};

/** One decimal at most. Never rounds a value to 0% or 100% that is not exactly that. */
export function percent(share: number): string {
  const rounded = Math.round(share * 1000) / 10;
  if (rounded === 0 && share > 0) return "under 0.1%";
  if (rounded === 100 && share < 1) return "over 99.9%";
  return `${rounded}%`;
}

export interface Gate {
  /** Null when the server names a gate in a form we do not know. */
  readonly limit: number | null;
  readonly text: string;
}

export function readGate(gate: string): Gate {
  const match = /^(>= )?(0|1|[01]\.\d+)$/.exec(gate);
  const limit = Number(match?.[2]);
  if (!match || limit > 1) return { limit: null, text: gate };
  return { limit, text: `${match[1] ? "At least" : "Must be"} ${percent(limit)}` };
}

/** What a count of zero, or of all, does and does not show. */
export function caution({ name, numerator, denominator, high }: EvalMetric): string | null {
  if (denominator === 0 || numerator !== 0 || !WRONG_EDIT_METRICS.includes(name)) return null;
  return high === null
    ? "None seen. This does not show that the rate is zero."
    : `None seen, but the real rate could be as high as ${percent(high)}.`;
}
