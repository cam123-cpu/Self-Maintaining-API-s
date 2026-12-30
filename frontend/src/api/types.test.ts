import { readdirSync, readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";
import { loadSample, SAMPLES_DIR } from "./samples.ts";
import { type AnyShape, byType, flag, list, nullable, number, object, oneOf, text } from "./shapes.ts";
import * as T from "./types.ts";

const language = oneOf(...T.LANGUAGES);
const surface = oneOf(...T.SURFACES);
const checkStatus = oneOf(...T.CHECK_STATUSES);
const label = oneOf(...T.VERIFICATION_LABELS);
const deliveryMode = oneOf("pull_request", "patch_only", "report_only", "no_action");
const system = oneOf("search_replace", "rules_only", "model_raw", "model_structured", "hybrid");
const split = oneOf("A", "B", "C", "D", "E");

const ErrorBody = object<T.ErrorBody>({ code: text, message: text });
const ErrorResponse = object<T.ErrorResponse>({ error: ErrorBody });

const RenameSymbol = object<T.RenameSymbol>({ type: oneOf("rename_symbol"), new_name: text });
const OldArg = object<T.OldArg>({
  ref: text,
  position: nullable(number),
  keyword: nullable(text),
  required: flag,
  value: oneOf("any", "string", "object"),
  object_keys: list(text),
});
const PassArg = object<T.PassArg>({ type: oneOf("pass"), ref: text, keyword: nullable(text) });
const ObjectEntry = object<T.ObjectEntry>({ key: text, ref: text });
const ObjectArg = object<T.ObjectArg>({ type: oneOf("object"), entries: list(ObjectEntry) });
const UndefinedArg = object<T.UndefinedArg>({ type: oneOf("undefined") });
const RewriteArgs = object<T.RewriteArgs>({
  type: oneOf("rewrite_args"),
  old_args: list(OldArg),
  new_args: list(byType<T.NewArg>({ pass: PassArg, object: ObjectArg, undefined: UndefinedArg })),
  keep_keywords: list(text),
});
const RenameRequestField = object<T.RenameRequestField>({
  type: oneOf("rename_request_field"),
  container: list(text),
  old_name: text,
  new_name: text,
  wrap: oneOf("none", "list"),
});
const MoveResponseField = object<T.MoveResponseField>({
  type: oneOf("move_response_field"),
  container: list(text),
  from_path: list(text),
  to_path: list(text),
});
const SetVersionPin = object<T.SetVersionPin>({
  type: oneOf("set_version_pin"),
  pin: oneOf("http_header", "client_option", "module_attribute"),
  name: text,
  from_values: list(text),
  to_value: text,
});

const SymbolRef = object<T.SymbolRef>({
  module: text,
  name: text,
  kind: oneOf("class", "function", "method", "attribute", "namespace", "type"),
  access: list(text),
});
const ChangeLocation = object<T.ChangeLocation>({
  method: nullable(oneOf("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS")),
  path: nullable(text),
  pointer: nullable(text),
  symbol: nullable(SymbolRef),
  direction: nullable(oneOf("request", "response")),
});
const Replacement = object<T.Replacement>({
  target: text,
  basis: oneOf("provider_quote", "reviewed_pack", "inferred"),
  quote: nullable(text),
  source_url: nullable(text),
});
const Evidence = object<T.Evidence>({
  source: oneOf("old_spec", "new_spec", "old_sdk", "new_sdk", "pack", "page", "oasdiff"),
  sha256: text,
  pointer: nullable(text),
  excerpt: nullable(text),
  url: nullable(text),
});
const ChangeSpec = object<T.ChangeSpec>({
  id: text,
  fingerprint: text,
  release_id: text,
  surface,
  kind: oneOf(...T.CHANGE_KINDS),
  location: ChangeLocation,
  contract_effect: oneOf(...T.CONTRACT_EFFECTS),
  before: nullable(text),
  after: nullable(text),
  basis: oneOf("diff", "reviewed_pack", "prose"),
  replacement: nullable(Replacement),
  transform: nullable(
    byType<T.Transform>({
      rename_symbol: RenameSymbol,
      rewrite_args: RewriteArgs,
      rename_request_field: RenameRequestField,
      move_response_field: MoveResponseField,
      set_version_pin: SetVersionPin,
    }),
  ),
  works_on: oneOf("both", "new_only"),
  evidence: list(Evidence),
});
const Approval = object<T.Approval>({
  change_id: text,
  fingerprint: text,
  decision: oneOf("approve", "reject"),
  replacement_confirmed: flag,
  decided_at: text,
});
const EffectCount = object<T.EffectCount>({ effect: oneOf(...T.CONTRACT_EFFECTS), count: number });
const ReleaseSummary = object<T.ReleaseSummary>({
  id: text,
  provider: text,
  package: text,
  surface,
  from_version: text,
  to_version: text,
  effective_at: nullable(text),
  created_at: text,
  changes_total: number,
  by_effect: list(EffectCount),
  fixable: number,
  awaiting_decision: number,
});
const DetectRequest = object<T.DetectRequest>({ provider: text, from_version: text, to_version: text });
const Detection = object<T.Detection>({
  id: text,
  provider: text,
  from_version: text,
  to_version: text,
  status: oneOf("queued", "running", "finished", "failed"),
  created_at: text,
  release_id: nullable(text),
  error: nullable(ErrorBody),
});
const OutdatedRelease = object<T.OutdatedRelease>({
  id: text,
  provider: text,
  package: text,
  from_version: text,
  to_version: text,
  created_at: text,
  compared_again: flag,
});
const ReleaseListResponse = object<T.ReleaseListResponse>({
  releases: list(ReleaseSummary),
  detections: list(Detection),
  outdated: list(OutdatedRelease),
});
const ChangeView = object<T.ChangeView>({
  change: ChangeSpec,
  title: text,
  fixability: oneOf("codemod", "model", "report"),
  approval: nullable(Approval),
});
const ArtifactIdentity = object<T.ArtifactIdentity>({
  method: oneOf(...T.IDENTITY_METHODS),
  name: text,
  version: text,
  sha256: text,
});
const ReleaseDetail = object<T.ReleaseDetail>({
  summary: ReleaseSummary,
  from_identity: ArtifactIdentity,
  to_identity: ArtifactIdentity,
  crosscheck_notes: list(text),
  changes: list(ChangeView),
});
const DecisionRequest = object<T.DecisionRequest>({
  decision: oneOf("approve", "reject"),
  fingerprint: text,
  confirm_replacement: flag,
});

const Repo = object<T.Repo>({
  id: text,
  numeric_id: number,
  name: text,
  source: oneOf("fixture", "local", "github"),
  root: nullable(text),
  full_name: nullable(text),
  base_branch: text,
  allow_model: flag,
  allow_unverified_draft: flag,
  allow_publish: flag,
});
const RepoPatch = object<T.RepoPatch>({
  allow_model: nullable(flag),
  allow_unverified_draft: nullable(flag),
});
const DetectedVersion = object<T.DetectedVersion>({
  value: text,
  source: oneOf("manifest", "lockfile", "http_header", "client_option", "module_attribute"),
  path: text,
});
const RepoView = object<T.RepoView>({
  repo: Repo,
  detected_version: nullable(DetectedVersion),
  last_run_id: nullable(text),
});
const RepoListResponse = object<T.RepoListResponse>({ repos: list(RepoView) });
const SkippedFile = object<T.SkippedFile>({ path: text, code: oneOf(...T.SKIP_CODES), detail: text });

const Span = object<T.Span>({ start_byte: number, end_byte: number });
const CallSite = object<T.CallSite>({
  start_byte: number,
  end_byte: number,
  id: text,
  change_id: text,
  language,
  path: text,
  line: number,
  end_line: number,
  target: text,
  confidence: oneOf("exact", "probable", "possible"),
  reason: text,
  window: Span,
  import_spans: list(Span),
});
const Abstention = object<T.Abstention>({
  site_id: text,
  code: oneOf(...T.ABSTENTION_CODES),
  detail: text,
});
const Check = object<T.Check>({
  name: oneOf(...T.CHECK_NAMES),
  status: checkStatus,
  detail: text,
  command: nullable(text),
  duration_ms: nullable(number),
});
const CaseResult = object<T.CaseResult>({ name: text, status: oneOf("passed", "failed", "skipped") });
const ExecutedLines = object<T.ExecutedLines>({ path: text, lines: list(number) });
const SuiteResult = object<T.SuiteResult>({
  command: text,
  exit_code: nullable(number),
  timed_out: flag,
  duration_ms: number,
  cases: list(CaseResult),
  executed: list(ExecutedLines),
});
const SuiteComparison = object<T.SuiteComparison>({ before: SuiteResult, after: SuiteResult });
const SiteVerification = object<T.SiteVerification>({
  site_id: text,
  contract: checkStatus,
  executed: nullable(flag),
});
const VerificationReport = object<T.VerificationReport>({
  snapshot_id: text,
  patch_id: text,
  languages: list(language),
  has_model_edits: flag,
  checks: list(Check),
  sites: list(SiteVerification),
  tests: nullable(SuiteComparison),
  label,
});
const Objection = object<T.Objection>({
  site_id: text,
  code: oneOf(
    "wrong_replacement",
    "wrong_value",
    "incomplete_change",
    "unrelated_change",
    "behavior_change",
    "unsafe_code",
    "missing_null_handling",
    "other",
  ),
  detail: text,
});
const ReviewResult = object<T.ReviewResult>({
  status: oneOf("no_objection", "objections", "not_run"),
  objections: list(Objection),
  not_run_reason: nullable(text),
});
const Delivery = object<T.Delivery>({
  change_key: text,
  mode: oneOf("dry_run", "github"),
  state: oneOf("planned", "branch_pushed", "open", "merged", "closed_by_human", "blocked"),
  url: nullable(text),
  detail: nullable(text),
});

const RunCreateRequest = object<T.RunCreateRequest>({ repo_id: text, release_id: text });
const RunSummary = object<T.RunSummary>({
  id: text,
  repo_id: text,
  repo_name: text,
  release_id: text,
  provider: text,
  package: text,
  from_version: text,
  to_version: text,
  status: oneOf(...T.RUN_STATUSES),
  outcome: nullable(oneOf(...T.RUN_OUTCOMES)),
  label: nullable(label),
  created_at: text,
  finished_at: nullable(text),
  sites_total: number,
  sites_fixed: number,
  cost_micro_usd: number,
});
const RunListResponse = object<T.RunListResponse>({ runs: list(RunSummary) });
const StageView = object<T.StageView>({
  name: oneOf(...T.STAGE_NAMES),
  status: oneOf("pending", "running", "finished", "skipped", "failed"),
  started_at: nullable(text),
  finished_at: nullable(text),
  detail: nullable(text),
  artifact_sha256: nullable(text),
});
const SiteView = object<T.SiteView>({
  site: CallSite,
  change_title: text,
  group: oneOf("fixed", "left_alone", "needs_model"),
  author: nullable(oneOf("codemod", "model")),
  abstention: nullable(Abstention),
  code_before: text,
  code_after: nullable(text),
});
const ModelUsage = object<T.ModelUsage>({
  calls: number,
  input_tokens: number,
  output_tokens: number,
  cost_micro_usd: number,
});
const RunDetail = object<T.RunDetail>({
  run: RunSummary,
  stages: list(StageView),
  detected_version: nullable(DetectedVersion),
  scan_complete: nullable(flag),
  skipped: list(SkippedFile),
  delivery_mode: nullable(deliveryMode),
  delivery_reason: nullable(text),
  required_upgrade: nullable(text),
  sites: list(SiteView),
  patch: nullable(text),
  verification: nullable(VerificationReport),
  review: nullable(ReviewResult),
  delivery: nullable(Delivery),
  model_usage: nullable(ModelUsage),
  error: nullable(ErrorBody),
});
const PullRequestView = object<T.PullRequestView>({
  run_id: text,
  kind: oneOf("pull_request", "draft_pull_request", "none"),
  dry_run: flag,
  reason: nullable(text),
  title: nullable(text),
  branch: nullable(text),
  base_branch: text,
  body: nullable(text),
  patch: nullable(text),
  delivery: nullable(Delivery),
});

const ModelStatus = object<T.ModelStatus>({ available: flag, model_id: text, detail: text });
const PublishStatus = object<T.PublishStatus>({ mode: oneOf("dry_run", "github"), detail: text });
const NetworkStatus = object<T.NetworkStatus>({ offline: flag, files_fetched_at: nullable(text) });
const KillSwitchState = object<T.KillSwitchState>({ engaged: flag, changed_at: nullable(text) });
const KillSwitchRequest = object<T.KillSwitchRequest>({ engaged: flag });
const ToolStatus = object<T.ToolStatus>({
  name: text,
  available: flag,
  version: nullable(text),
  detail: nullable(text),
});
const StatusResponse = object<T.StatusResponse>({
  app_version: text,
  model: ModelStatus,
  publish: PublishStatus,
  test_execution: oneOf("off", "fixtures"),
  network: NetworkStatus,
  kill_switch: KillSwitchState,
  tools: list(ToolStatus),
  active_run_id: nullable(text),
});

const EvalMetric = object<T.EvalMetric>({
  name: oneOf(...T.EVAL_METRICS),
  numerator: number,
  denominator: number,
  low: nullable(number),
  high: nullable(number),
  gate: nullable(text),
  gate_passed: nullable(flag),
});
const EvalSystemResult = object<T.EvalSystemResult>({
  system,
  split,
  solved: number,
  wrong_patch: number,
  abstained: number,
  tool_error: number,
  metrics: list(EvalMetric),
  cost_micro_usd: number,
  duration_ms: number,
});
const EvalMiss = object<T.EvalMiss>({
  case_id: text,
  split,
  system,
  kind: oneOf("false_edit", "wrong_edit", "missed_site", "tool_error"),
  path: text,
  line: number,
  detail: text,
});
const EvalReport = object<T.EvalReport>({
  generated_at: text,
  code_version: text,
  model_id: nullable(text),
  results: list(EvalSystemResult),
  misses: list(EvalMiss),
  notes: list(text),
});
const EvalResponse = object<T.EvalResponse>({ latest: nullable(EvalReport) });

/** Sample file prefix, and the type its content must have. */
const SAMPLES: Record<string, AnyShape> = {
  abstention: Abstention,
  approval: Approval,
  call_site: CallSite,
  change_spec: ChangeSpec,
  change_view: ChangeView,
  check: Check,
  decision_request: DecisionRequest,
  delivery: Delivery,
  detect_request: DetectRequest,
  detection: Detection,
  error_response: ErrorResponse,
  eval_response: EvalResponse,
  kill_switch_request: KillSwitchRequest,
  kill_switch_state: KillSwitchState,
  pull_request_view: PullRequestView,
  release_detail: ReleaseDetail,
  release_list_response: ReleaseListResponse,
  repo: Repo,
  repo_list_response: RepoListResponse,
  repo_patch: RepoPatch,
  repo_view: RepoView,
  review_result: ReviewResult,
  run_create_request: RunCreateRequest,
  run_detail: RunDetail,
  run_list_response: RunListResponse,
  run_summary: RunSummary,
  status_response: StatusResponse,
  suite_result: SuiteResult,
  verification_report: VerificationReport,
};
/** Contracts that never leave the backend, so the dashboard has no type for them. */
const BACKEND_ONLY = [
  "delivery_target",
  "edit",
  "plan",
  "pull_request_draft",
  "release",
  "repo_archive",
  "run_bundle",
  "scan_report",
  "site_contract",
  "snapshot",
];

const names = readdirSync(SAMPLES_DIR).map((file) => file.replace(/\.json$/, ""));
const prefix = (name: string) => name.split(".")[0] ?? name;

describe("fixtures/samples", () => {
  it("has only samples that are typed here or known to stay in the backend", () => {
    const unknown = names.filter((name) => !(prefix(name) in SAMPLES) && !BACKEND_ONLY.includes(prefix(name)));
    expect(unknown).toEqual([]);
    expect(Object.keys(SAMPLES).filter((key) => !names.some((name) => prefix(name) === key))).toEqual([]);
  });

  it.each(names.filter((name) => prefix(name) in SAMPLES))("%s has the documented shape", (name) => {
    SAMPLES[prefix(name)]?.check(loadSample(name), name);
  });
});

describe("shape checks", () => {
  const valid = loadSample<T.Check>("check.not_run");

  it("refuses a missing key, an extra key and an unknown value", () => {
    const { command: _, ...missing } = valid;
    expect(() => Check.check(missing, "check")).toThrow("expected the keys");
    expect(() => Check.check({ ...valid, extra: 1 }, "check")).toThrow("expected the keys");
    expect(() => Check.check({ ...valid, status: "skipped" }, "check")).toThrow("check.status");
  });
});

/** Every object type, by its class name in contracts.py. */
const CLASSES: Record<string, AnyShape> = {
  Abstention,
  Approval,
  ArtifactIdentity,
  CallSite,
  CaseResult,
  ChangeLocation,
  ChangeSpec,
  ChangeView,
  Check,
  DecisionRequest,
  Delivery,
  DetectRequest,
  DetectedVersion,
  Detection,
  EffectCount,
  ErrorBody,
  ErrorResponse,
  EvalMetric,
  EvalMiss,
  EvalReport,
  EvalResponse,
  EvalSystemResult,
  Evidence,
  ExecutedLines,
  KillSwitchRequest,
  KillSwitchState,
  ModelStatus,
  ModelUsage,
  MoveResponseField,
  NetworkStatus,
  ObjectArg,
  ObjectEntry,
  Objection,
  OldArg,
  OutdatedRelease,
  PassArg,
  PublishStatus,
  PullRequestView,
  ReleaseDetail,
  ReleaseListResponse,
  ReleaseSummary,
  RenameRequestField,
  RenameSymbol,
  Replacement,
  Repo,
  RepoListResponse,
  RepoPatch,
  RepoView,
  ReviewResult,
  RewriteArgs,
  RunCreateRequest,
  RunDetail,
  RunListResponse,
  RunSummary,
  SetVersionPin,
  SiteVerification,
  SiteView,
  SkippedFile,
  Span,
  StageView,
  StatusResponse,
  SuiteComparison,
  SuiteResult,
  SymbolRef,
  ToolStatus,
  UndefinedArg,
  VerificationReport,
};

describe("backend/sma/contracts.py", () => {
  const source = readFileSync(resolve(process.cwd(), "../backend/sma/contracts.py"), "utf8")
    .replaceAll("\r\n", "\n")
    .replace(/"""[\s\S]*?"""/g, "")
    .replace(/#.*$/gm, "");

  const aliases = new Map<string, string[]>();
  for (const [, name = "", body = ""] of source.matchAll(/^(\w+) = Literal\[([^\]]*)\]/gm)) {
    aliases.set(name, quoted(body));
  }
  const labels = /class VerificationLabel\(StrEnum\):\n((?: {4}\w+ = .*\n)+)/.exec(source)?.[1] ?? "";
  aliases.set("VerificationLabel", quoted(labels));

  function quoted(code: string): string[] {
    return [...code.matchAll(/"([^"]*)"/g)].map((match) => match[1] ?? "");
  }

  /** Field name to annotation, base classes included. */
  function fieldsOf(name: string): Map<string, string> {
    const match = new RegExp(`^class ${name}\\((\\w+)\\):\\n((?:(?: {4}.*)?\\n)*)`, "m").exec(source);
    if (!match) throw new Error(`contracts.py has no class ${name}`);
    const [, base = "", body = ""] = match;
    const fields = base === "Contract" ? new Map<string, string>() : fieldsOf(base);
    const members = body.split(/^(?= {4}[\w@])/m);
    for (const member of members) {
      const field = /^ {4}(\w+): ([\s\S]*)$/.exec(member);
      if (field?.[1]) fields.set(field[1], field[2] ?? "");
    }
    return fields;
  }

  function literalsOf(annotation: string): string[] {
    const inline = [...annotation.matchAll(/Literal\[([^\]]*)\]/g)].flatMap((match) => quoted(match[1] ?? ""));
    const named = [...annotation.matchAll(/\w+/g)].flatMap((match) => aliases.get(match[0]) ?? []);
    return [...new Set([...inline, ...named])];
  }

  it.each(Object.entries(CLASSES))("%s has the same fields, values and nulls", (name, shape) => {
    const expected = fieldsOf(name);
    const fields = shape.fields ?? {};
    expect(Object.keys(fields).sort()).toEqual([...expected.keys()].sort());
    for (const [key, field] of Object.entries(fields)) {
      const annotation = expected.get(key) ?? "";
      expect(field.nullable ?? false, `${key} can be null`).toBe(/\|\s*None\b/.test(annotation));
      if (field.literals) expect([...field.literals], key).toEqual(literalsOf(annotation));
    }
  });
});
