/**
 * The HTTP API of docs/ARCHITECTURE.md section 8, written by hand from backend/sma/contracts.py.
 * types.test.ts compares every type here with that file and with fixtures/samples.
 *
 * Every field is always present; "no value" is null. Text from a provider, a customer or a model is data:
 * show it with ExternalText or CodeBlock from src/ui.
 */

type OneOf<List extends readonly unknown[]> = List[number];

export const LANGUAGES = ["python", "typescript", "javascript"] as const;
export type Language = OneOf<typeof LANGUAGES>;

export const SURFACES = ["openapi", "python_sdk", "ts_sdk"] as const;
export type Surface = OneOf<typeof SURFACES>;

// --- Transforms ---

export interface RenameSymbol {
  readonly type: "rename_symbol";
  readonly new_name: string;
}

export interface OldArg {
  readonly ref: string;
  readonly position: number | null;
  readonly keyword: string | null;
  readonly required: boolean;
  readonly value: "any" | "string" | "object";
  readonly object_keys: readonly string[];
}

export interface PassArg {
  readonly type: "pass";
  readonly ref: string;
  readonly keyword: string | null;
}

export interface ObjectEntry {
  readonly key: string;
  readonly ref: string;
}

export interface ObjectArg {
  readonly type: "object";
  readonly entries: readonly ObjectEntry[];
}

export interface UndefinedArg {
  readonly type: "undefined";
}

export type NewArg = PassArg | ObjectArg | UndefinedArg;

export interface RewriteArgs {
  readonly type: "rewrite_args";
  readonly old_args: readonly OldArg[];
  readonly new_args: readonly NewArg[];
  readonly keep_keywords: readonly string[];
}

export interface RenameRequestField {
  readonly type: "rename_request_field";
  readonly container: readonly string[];
  readonly old_name: string;
  readonly new_name: string;
  readonly wrap: "none" | "list";
}

export interface MoveResponseField {
  readonly type: "move_response_field";
  readonly container: readonly string[];
  readonly from_path: readonly string[];
  readonly to_path: readonly string[];
}

export interface SetVersionPin {
  readonly type: "set_version_pin";
  readonly pin: "http_header" | "client_option" | "module_attribute";
  readonly name: string;
  readonly from_values: readonly string[];
  readonly to_value: string;
}

export type Transform = RenameSymbol | RewriteArgs | RenameRequestField | MoveResponseField | SetVersionPin;

// --- Changes and releases ---

export const CHANGE_KINDS = [
  "operation.removed",
  "operation.moved",
  "request.field_removed",
  "request.field_renamed",
  "request.field_required",
  "request.type_changed",
  "request.constraint_tightened",
  "request.default_changed",
  "response.field_removed",
  "response.field_renamed_or_moved",
  "response.type_changed",
  "response.enum_added",
  "response.status_or_media_changed",
  "auth.changed",
  "server.changed",
  "sdk.symbol_removed_or_renamed",
  "sdk.signature_changed",
  "sdk.type_changed",
  "lifecycle.deprecated",
  "behavior.changed",
  "unknown",
] as const;
export type ChangeKind = OneOf<typeof CHANGE_KINDS>;

export const CONTRACT_EFFECTS = [
  "breaking",
  "conditional",
  "behavioral",
  "deprecation",
  "additive",
  "unknown",
] as const;
export type ContractEffect = OneOf<typeof CONTRACT_EFFECTS>;

export interface SymbolRef {
  readonly module: string;
  readonly name: string;
  readonly kind: "class" | "function" | "method" | "attribute" | "namespace" | "type";
  readonly access: readonly string[];
}

export interface ChangeLocation {
  readonly method: "GET" | "POST" | "PUT" | "PATCH" | "DELETE" | "HEAD" | "OPTIONS" | null;
  readonly path: string | null;
  readonly pointer: string | null;
  readonly symbol: SymbolRef | null;
  readonly direction: "request" | "response" | null;
}

export interface Replacement {
  readonly target: string;
  /** `inferred` is our own guess: approving it needs `confirm_replacement`. */
  readonly basis: "provider_quote" | "reviewed_pack" | "inferred";
  readonly quote: string | null;
  readonly source_url: string | null;
}

export interface Evidence {
  readonly source: "old_spec" | "new_spec" | "old_sdk" | "new_sdk" | "pack" | "page" | "oasdiff";
  readonly sha256: string;
  readonly pointer: string | null;
  readonly excerpt: string | null;
  readonly url: string | null;
}

export interface ChangeSpec {
  readonly id: string;
  readonly fingerprint: string;
  readonly release_id: string;
  readonly surface: Surface;
  readonly kind: ChangeKind;
  readonly location: ChangeLocation;
  readonly contract_effect: ContractEffect;
  readonly before: string | null;
  readonly after: string | null;
  readonly basis: "diff" | "reviewed_pack" | "prose";
  readonly replacement: Replacement | null;
  readonly transform: Transform | null;
  readonly works_on: "both" | "new_only";
  readonly evidence: readonly Evidence[];
}

export interface Approval {
  readonly change_id: string;
  readonly fingerprint: string;
  readonly decision: "approve" | "reject";
  readonly replacement_confirmed: boolean;
  readonly decided_at: string;
}

export interface EffectCount {
  readonly effect: ContractEffect;
  readonly count: number;
}

export const IDENTITY_METHODS = ["wheel_metadata", "npm_package_json", "openapi_info", "catalog_hash"] as const;
export type IdentityMethod = OneOf<typeof IDENTITY_METHODS>;

/**
 * What one file proved to be before it was compared. Every method but `catalog_hash` repeats what the file
 * says about itself. None of them proves who published the file.
 */
export interface ArtifactIdentity {
  readonly method: IdentityMethod;
  readonly name: string;
  readonly version: string;
  readonly sha256: string;
}

export interface ReleaseSummary {
  readonly id: string;
  readonly provider: string;
  readonly package: string;
  readonly surface: Surface;
  readonly from_version: string;
  readonly to_version: string;
  readonly effective_at: string | null;
  readonly created_at: string;
  readonly changes_total: number;
  readonly by_effect: readonly EffectCount[];
  readonly fixable: number;
  readonly awaiting_decision: number;
}

export interface DetectRequest {
  readonly provider: string;
  readonly from_version: string;
  readonly to_version: string;
}

export interface Detection {
  readonly id: string;
  readonly provider: string;
  readonly from_version: string;
  readonly to_version: string;
  readonly status: "queued" | "running" | "finished" | "failed";
  readonly created_at: string;
  readonly release_id: string | null;
  readonly error: ErrorBody | null;
}

/** Saved before files had to prove their identity. It is kept, but the versions have to be compared again. */
export interface OutdatedRelease {
  readonly id: string;
  readonly provider: string;
  readonly package: string;
  readonly from_version: string;
  readonly to_version: string;
  readonly created_at: string;
  /** A usable release has the same package, surface and versions, so nothing is left to do. */
  readonly compared_again: boolean;
}

export interface ReleaseListResponse {
  readonly releases: readonly ReleaseSummary[];
  /** Not finished, or failed. */
  readonly detections: readonly Detection[];
  /** Cannot be opened, approved or run. */
  readonly outdated: readonly OutdatedRelease[];
}

export interface ChangeView {
  readonly change: ChangeSpec;
  readonly title: string;
  readonly fixability: "codemod" | "model" | "report";
  readonly approval: Approval | null;
}

export interface ReleaseDetail {
  readonly summary: ReleaseSummary;
  readonly from_identity: ArtifactIdentity;
  readonly to_identity: ArtifactIdentity;
  readonly crosscheck_notes: readonly string[];
  readonly changes: readonly ChangeView[];
}

export interface DecisionRequest {
  readonly decision: "approve" | "reject";
  readonly fingerprint: string;
  readonly confirm_replacement: boolean;
}

// --- Repositories ---

export interface Repo {
  readonly id: string;
  readonly numeric_id: number;
  readonly name: string;
  readonly source: "fixture" | "local" | "github";
  readonly root: string | null;
  readonly full_name: string | null;
  readonly base_branch: string;
  readonly allow_model: boolean;
  readonly allow_unverified_draft: boolean;
  readonly allow_publish: boolean;
}

export interface RepoPatch {
  readonly allow_model: boolean | null;
  readonly allow_unverified_draft: boolean | null;
}

export interface DetectedVersion {
  readonly value: string;
  readonly source: "manifest" | "lockfile" | "http_header" | "client_option" | "module_attribute";
  readonly path: string;
}

export interface RepoView {
  readonly repo: Repo;
  readonly detected_version: DetectedVersion | null;
  readonly last_run_id: string | null;
}

export interface RepoListResponse {
  readonly repos: readonly RepoView[];
}

export const SKIP_CODES = [
  "secret_file",
  "vcs_dir",
  "vendored",
  "too_large",
  "symlink",
  "submodule",
  "unsafe_path",
  "case_collision",
  "not_utf8",
  "parse_error",
  "timeout",
  "worker_crash",
  "limit_reached",
] as const;
export type SkipCode = OneOf<typeof SKIP_CODES>;

export interface SkippedFile {
  readonly path: string;
  readonly code: SkipCode;
  readonly detail: string;
}

// --- Sites, fixes and checks ---

export interface Span {
  readonly start_byte: number;
  readonly end_byte: number;
}

export interface CallSite extends Span {
  readonly id: string;
  readonly change_id: string;
  readonly language: Language;
  readonly path: string;
  readonly line: number;
  readonly end_line: number;
  readonly target: string;
  readonly confidence: "exact" | "probable" | "possible";
  readonly reason: string;
  readonly window: Span;
  readonly import_spans: readonly Span[];
}

export const ABSTENTION_CODES = [
  "not_approved",
  "replacement_unconfirmed",
  "no_replacement",
  "business_choice",
  "auth_change",
  "prose_only",
  "low_confidence",
  "model_not_allowed",
  "no_model_key",
  "pin_blocked",
  "dynamic_arguments",
  "dynamic_code",
  "conditions_not_met",
  "ambiguous_value",
  "name_conflict",
  "side_effects",
  "comment_would_be_lost",
  "public_reexport",
  "linked_site_abstained",
  "unsupported_syntax",
  "model_gave_up",
  "model_refused",
  "model_invalid_output",
  "model_no_progress",
  "model_forbidden_edit",
  "model_error",
  "budget_exhausted",
] as const;
export type AbstentionCode = OneOf<typeof ABSTENTION_CODES>;

export interface Abstention {
  readonly site_id: string;
  readonly code: AbstentionCode;
  readonly detail: string;
}

export const CHECK_NAMES = [
  "edits_apply",
  "allowed_paths",
  "edit_windows",
  "forbidden_content",
  "secrets",
  "parses",
  "idempotent",
  "old_usage_gone",
  "new_contract",
  "types_delta",
  "tests_baseline",
  "tests_after",
  "changed_lines_executed",
  "sites_resolved",
] as const;
export type CheckName = OneOf<typeof CHECK_NAMES>;

export const CHECK_STATUSES = ["passed", "failed", "inconclusive", "not_run"] as const;
export type CheckStatus = OneOf<typeof CHECK_STATUSES>;

export interface Check {
  readonly name: CheckName;
  readonly status: CheckStatus;
  readonly detail: string;
  readonly command: string | null;
  readonly duration_ms: number | null;
}

export interface CaseResult {
  readonly name: string;
  readonly status: "passed" | "failed" | "skipped";
}

export interface ExecutedLines {
  readonly path: string;
  readonly lines: readonly number[];
}

export interface SuiteResult {
  readonly command: string;
  readonly exit_code: number | null;
  readonly timed_out: boolean;
  readonly duration_ms: number;
  readonly cases: readonly CaseResult[];
  readonly executed: readonly ExecutedLines[];
}

export interface SuiteComparison {
  readonly before: SuiteResult;
  readonly after: SuiteResult;
}

export interface SiteVerification {
  readonly site_id: string;
  readonly contract: CheckStatus;
  readonly executed: boolean | null;
}

export const VERIFICATION_LABELS = ["verified", "partly_verified", "not_verified", "rejected"] as const;
export type VerificationLabel = OneOf<typeof VERIFICATION_LABELS>;

export interface VerificationReport {
  readonly snapshot_id: string;
  readonly patch_id: string;
  readonly languages: readonly Language[];
  readonly has_model_edits: boolean;
  readonly checks: readonly Check[];
  readonly sites: readonly SiteVerification[];
  readonly tests: SuiteComparison | null;
  readonly label: VerificationLabel;
}

export interface Objection {
  readonly site_id: string;
  readonly code:
    | "wrong_replacement"
    | "wrong_value"
    | "incomplete_change"
    | "unrelated_change"
    | "behavior_change"
    | "unsafe_code"
    | "missing_null_handling"
    | "other";
  readonly detail: string;
}

export interface ReviewResult {
  readonly status: "no_objection" | "objections" | "not_run";
  readonly objections: readonly Objection[];
  readonly not_run_reason: string | null;
}

export interface Delivery {
  readonly change_key: string;
  readonly mode: "dry_run" | "github";
  readonly state: "planned" | "branch_pushed" | "open" | "merged" | "closed_by_human" | "blocked";
  readonly url: string | null;
  readonly detail: string | null;
}

// --- Runs ---

export const RUN_STATUSES = ["queued", "running", "finished", "tool_error", "cancelled"] as const;
export type RunStatus = OneOf<typeof RUN_STATUSES>;

export const RUN_OUTCOMES = [
  "no_action",
  "pull_request",
  "draft_pull_request",
  "patch_only",
  "report_only",
  "rejected",
] as const;
export type RunOutcome = OneOf<typeof RUN_OUTCOMES>;

export const STAGE_NAMES = ["snapshot", "scan", "plan", "fix", "verify", "review", "deliver"] as const;
export type StageName = OneOf<typeof STAGE_NAMES>;

export interface RunCreateRequest {
  readonly repo_id: string;
  readonly release_id: string;
}

export interface RunSummary {
  readonly id: string;
  readonly repo_id: string;
  readonly repo_name: string;
  readonly release_id: string;
  readonly provider: string;
  readonly package: string;
  readonly from_version: string;
  readonly to_version: string;
  readonly status: RunStatus;
  /** Set exactly when the run finished. */
  readonly outcome: RunOutcome | null;
  readonly label: VerificationLabel | null;
  readonly created_at: string;
  readonly finished_at: string | null;
  readonly sites_total: number;
  readonly sites_fixed: number;
  readonly cost_micro_usd: number;
}

export interface RunListResponse {
  readonly runs: readonly RunSummary[];
}

export interface StageView {
  readonly name: StageName;
  readonly status: "pending" | "running" | "finished" | "skipped" | "failed";
  readonly started_at: string | null;
  readonly finished_at: string | null;
  readonly detail: string | null;
  readonly artifact_sha256: string | null;
}

export interface SiteView {
  readonly site: CallSite;
  readonly change_title: string;
  readonly group: "fixed" | "left_alone" | "needs_model";
  readonly author: "codemod" | "model" | null;
  readonly abstention: Abstention | null;
  readonly code_before: string;
  readonly code_after: string | null;
}

export interface ModelUsage {
  readonly calls: number;
  readonly input_tokens: number;
  readonly output_tokens: number;
  readonly cost_micro_usd: number;
}

export interface RunDetail {
  readonly run: RunSummary;
  readonly stages: readonly StageView[];
  readonly detected_version: DetectedVersion | null;
  /** Null before the scan has finished. False means files were missed: never say "you are fine". */
  readonly scan_complete: boolean | null;
  readonly skipped: readonly SkippedFile[];
  readonly delivery_mode: "pull_request" | "patch_only" | "report_only" | "no_action" | null;
  readonly delivery_reason: string | null;
  readonly required_upgrade: string | null;
  readonly sites: readonly SiteView[];
  readonly patch: string | null;
  readonly verification: VerificationReport | null;
  readonly review: ReviewResult | null;
  readonly delivery: Delivery | null;
  readonly model_usage: ModelUsage | null;
  readonly error: ErrorBody | null;
}

export interface PullRequestView {
  readonly run_id: string;
  readonly kind: "pull_request" | "draft_pull_request" | "none";
  readonly dry_run: boolean;
  readonly reason: string | null;
  readonly title: string | null;
  readonly branch: string | null;
  readonly base_branch: string;
  readonly body: string | null;
  readonly patch: string | null;
  readonly delivery: Delivery | null;
}

// --- Status ---

export interface ErrorBody {
  readonly code: string;
  readonly message: string;
}

export interface ErrorResponse {
  readonly error: ErrorBody;
}

export interface ModelStatus {
  readonly available: boolean;
  readonly model_id: string;
  readonly detail: string;
}

export interface PublishStatus {
  readonly mode: "dry_run" | "github";
  readonly detail: string;
}

export interface NetworkStatus {
  readonly offline: boolean;
  readonly files_fetched_at: string | null;
}

export interface KillSwitchState {
  readonly engaged: boolean;
  readonly changed_at: string | null;
}

export interface KillSwitchRequest {
  readonly engaged: boolean;
}

export interface ToolStatus {
  readonly name: string;
  readonly available: boolean;
  readonly version: string | null;
  readonly detail: string | null;
}

export interface StatusResponse {
  readonly app_version: string;
  readonly model: ModelStatus;
  readonly publish: PublishStatus;
  readonly test_execution: "off" | "fixtures";
  readonly network: NetworkStatus;
  readonly kill_switch: KillSwitchState;
  readonly tools: readonly ToolStatus[];
  readonly active_run_id: string | null;
}

// --- Benchmark ---

export const EVAL_METRICS = [
  "codemod_false_edits",
  "no_op_edits",
  "abstention_recall",
  "site_precision",
  "site_recall",
  "strict_success",
  "migration_coverage",
  "test_pass_rate",
] as const;
export type EvalMetricName = OneOf<typeof EVAL_METRICS>;

export type EvalSystem = "search_replace" | "rules_only" | "model_raw" | "model_structured" | "hybrid";
export type EvalSplit = "A" | "B" | "C" | "D" | "E";

/** Always show both counts. `low` and `high` bound a 95% interval. */
export interface EvalMetric {
  readonly name: EvalMetricName;
  readonly numerator: number;
  readonly denominator: number;
  readonly low: number | null;
  readonly high: number | null;
  readonly gate: string | null;
  readonly gate_passed: boolean | null;
}

export interface EvalSystemResult {
  readonly system: EvalSystem;
  readonly split: EvalSplit;
  readonly solved: number;
  readonly wrong_patch: number;
  readonly abstained: number;
  readonly tool_error: number;
  readonly metrics: readonly EvalMetric[];
  readonly cost_micro_usd: number;
  readonly duration_ms: number;
}

export interface EvalMiss {
  readonly case_id: string;
  readonly split: EvalSplit;
  readonly system: EvalSystem;
  readonly kind: "false_edit" | "wrong_edit" | "missed_site" | "tool_error";
  readonly path: string;
  readonly line: number;
  readonly detail: string;
}

export interface EvalReport {
  readonly generated_at: string;
  readonly code_version: string;
  readonly model_id: string | null;
  readonly results: readonly EvalSystemResult[];
  readonly misses: readonly EvalMiss[];
  readonly notes: readonly string[];
}

export interface EvalResponse {
  readonly latest: EvalReport | null;
}
