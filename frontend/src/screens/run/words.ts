import type {
  Check,
  CheckName,
  DetectedVersion,
  Objection,
  RunOutcome,
  SkipCode,
  SkippedFile,
} from "../../api/types.ts";

export const OUTCOME_TEXT: Record<RunOutcome, string> = {
  no_action: "No affected code was found in the files we searched. Code we cannot follow, such as a request built from settings, may still be affected.",
  pull_request: "Every required check passed, and tests ran the changed code. A person still has to review it.",
  draft_pull_request: "The fix passed the required checks, but some points below need a closer look before it is merged.",
  patch_only: "There is a patch but no pull request, because merging it on its own is not known to be safe.",
  report_only: "No pull request was made. What was found is listed below for a person to decide.",
  rejected: "The fix did not pass a required check, so it was refused. Do not use the patch below.",
};

interface CheckText {
  readonly name: string;
  readonly consequence: string;
}

const NO_PULL_REQUEST = "No pull request";
const LOWER_LABEL = "Lowers the label";

export const CHECK_TEXT: Record<CheckName, CheckText> = {
  edits_apply: { name: "Edits fit the code they were written for", consequence: NO_PULL_REQUEST },
  allowed_paths: { name: "Only allowed files changed", consequence: NO_PULL_REQUEST },
  edit_windows: { name: "Edits stay at the affected places", consequence: NO_PULL_REQUEST },
  forbidden_content: { name: "No risky code added", consequence: NO_PULL_REQUEST },
  secrets: { name: "No secrets in the patch", consequence: NO_PULL_REQUEST },
  parses: { name: "Edited files can be parsed", consequence: NO_PULL_REQUEST },
  idempotent: { name: "A second run changes nothing more", consequence: NO_PULL_REQUEST },
  old_usage_gone: { name: "Old usage is gone where we edited", consequence: NO_PULL_REQUEST },
  new_contract: { name: "New code matches the new API", consequence: NO_PULL_REQUEST },
  types_delta: { name: "No new type errors", consequence: NO_PULL_REQUEST },
  tests_baseline: { name: "Tests before the change", consequence: "Recorded only" },
  tests_after: { name: "Tests after the change", consequence: NO_PULL_REQUEST },
  changed_lines_executed: { name: "Tests ran every edited place", consequence: LOWER_LABEL },
  sites_resolved: { name: "No affected place left unfixed", consequence: LOWER_LABEL },
};

// The first eight must pass. For these, "not run" and "inconclusive" stop a pull request too.
const MUST_PASS: ReadonlySet<CheckName> = new Set<CheckName>([
  "edits_apply",
  "allowed_paths",
  "edit_windows",
  "forbidden_content",
  "secrets",
  "parses",
  "idempotent",
  "old_usage_gone",
]);

/** What this result leads to, or null when it changes nothing by itself. */
export function consequence({ name, status }: Pick<Check, "name" | "status">): string | null {
  if (status === "failed" || (status !== "passed" && MUST_PASS.has(name))) return CHECK_TEXT[name].consequence;
  return null;
}

/** The checks that stopped the pull request. */
export function blocking(checks: readonly Check[]): Check[] {
  return checks.filter((check) => consequence(check) === NO_PULL_REQUEST);
}

const SKIP_TEXT: Record<SkipCode, string> = {
  secret_file: "May hold secrets, so it was not opened",
  vcs_dir: "Version control data",
  vendored: "Copied from another project",
  too_large: "Too large",
  symlink: "A link to another place",
  submodule: "Another repository",
  unsafe_path: "Unsafe file name",
  case_collision: "Same name as another file except for capitals",
  not_utf8: "Not UTF-8 text",
  parse_error: "Could not be parsed",
  timeout: "Took too long",
  worker_crash: "The reader stopped",
  limit_reached: "A size limit was reached",
};

const READ_AS_CODE = /\.(pyi?|pyw|[cm]?[jt]s|[jt]sx)$/i;

/** The scan uses `parse_error` also for files such as `.vue`, which it never tries to parse. */
export function skipKind({ code, path }: SkippedFile): string {
  if (code === "parse_error" && !READ_AS_CODE.test(path)) return "This kind of file is not read";
  return SKIP_TEXT[code];
}

export const OBJECTION_TEXT: Record<Objection["code"], string> = {
  wrong_replacement: "Wrong replacement",
  wrong_value: "Wrong value",
  incomplete_change: "Incomplete change",
  unrelated_change: "Unrelated change",
  behavior_change: "Changes behaviour",
  unsafe_code: "Unsafe code",
  missing_null_handling: "A missing value is not handled",
  other: "Other",
};

export const VERSION_SOURCE_TEXT: Record<DetectedVersion["source"], string> = {
  manifest: "from the package list in",
  lockfile: "from the lock file",
  http_header: "from a request header in",
  client_option: "from a client option in",
  module_attribute: "from a setting in",
};
