import type { ReactNode } from "react";
import type {
  CheckStatus,
  ContractEffect,
  RunOutcome,
  RunStatus,
  StageView,
  VerificationLabel,
} from "../api/types.ts";
import "./Badge.css";

export type Tone = "good" | "warn" | "bad" | "neutral" | "accent";
export type Shape = "check" | "cross" | "half" | "question" | "alert" | "dash" | "dot" | "progress";

// Each shape is different in outline, so a status is readable without colour.
const SHAPES: Record<Shape, ReactNode> = {
  check: (
    <>
      <circle cx="8" cy="8" r="7" className="glyph-fill" />
      <path d="m4.8 8.2 2.2 2.2 4.2-4.6" className="glyph-mark" />
    </>
  ),
  cross: (
    <>
      <path d="M5.1 1h5.8L15 5.1v5.8L10.9 15H5.1L1 10.9V5.1z" className="glyph-fill" />
      <path d="m5.4 5.4 5.2 5.2m0-5.2-5.2 5.2" className="glyph-mark" />
    </>
  ),
  half: (
    <>
      <circle cx="8" cy="8" r="6.2" className="glyph-line" />
      <path d="M8 1.8a6.2 6.2 0 0 0 0 12.4z" className="glyph-fill" />
    </>
  ),
  question: (
    <>
      <path d="M8 .8 15.2 8 8 15.2.8 8z" className="glyph-fill" />
      <path d="M6.3 6.6c0-2.3 3.5-2.2 3.5-.1C9.8 7.8 8 7.7 8 9.2M8 11.2v.1" className="glyph-mark" />
    </>
  ),
  alert: (
    <>
      <path d="M8 1.2 15.4 14.6H.6z" className="glyph-fill" />
      <path d="M8 6v4M8 12.2v.1" className="glyph-mark" />
    </>
  ),
  dash: (
    <>
      <circle cx="8" cy="8" r="6.2" className="glyph-line" />
      <path d="M5 8h6" className="glyph-line" />
    </>
  ),
  dot: <circle cx="8" cy="8" r="4.5" className="glyph-fill" />,
  progress: (
    <>
      <circle cx="8" cy="8" r="6.2" className="glyph-line" strokeDasharray="2.6 2.27" />
      <circle cx="8" cy="8" r="2.5" className="glyph-fill" />
    </>
  ),
};

interface BadgeProps {
  readonly tone: Tone;
  readonly shape: Shape;
  /** The word is required: colour and shape only support it. */
  readonly children: string;
}

/** A status: shape, word and colour. Prefer the ready-made badges below, so words stay the same everywhere. */
export function Badge({ tone, shape, children }: BadgeProps) {
  return (
    <span className={`badge badge-${tone}`}>
      <svg viewBox="0 0 16 16" aria-hidden="true" data-shape={shape}>
        {SHAPES[shape]}
      </svg>
      {children}
    </span>
  );
}

type Look = readonly [Tone, Shape, string];

const CHECKS: Record<CheckStatus, Look> = {
  passed: ["good", "check", "Passed"],
  failed: ["bad", "cross", "Failed"],
  inconclusive: ["warn", "question", "Inconclusive"],
  not_run: ["neutral", "dash", "Not run"],
};

const LABELS: Record<VerificationLabel, Look> = {
  verified: ["good", "check", "Verified"],
  partly_verified: ["warn", "half", "Partly verified"],
  not_verified: ["neutral", "dash", "Not verified"],
  rejected: ["bad", "cross", "Rejected"],
};

// "Finished" is not green: a finished run may have fixed nothing.
const RUNS: Record<RunStatus, Look> = {
  queued: ["neutral", "dot", "Queued"],
  running: ["accent", "progress", "Running"],
  finished: ["neutral", "check", "Finished"],
  tool_error: ["bad", "cross", "Tool error"],
  cancelled: ["neutral", "dash", "Cancelled"],
};

// Leaving code alone is a normal result, so a report is neutral and not a warning.
const OUTCOMES: Record<RunOutcome, Look> = {
  no_action: ["neutral", "dash", "Nothing to change"],
  pull_request: ["accent", "dot", "Pull request"],
  draft_pull_request: ["accent", "half", "Draft pull request"],
  patch_only: ["neutral", "half", "Patch only"],
  report_only: ["neutral", "dot", "Report only"],
  rejected: ["bad", "cross", "Rejected"],
};

const STAGES: Record<StageView["status"], Look> = {
  pending: ["neutral", "dot", "Waiting"],
  running: ["accent", "progress", "Running"],
  finished: ["neutral", "check", "Done"],
  skipped: ["neutral", "dash", "Skipped"],
  failed: ["bad", "cross", "Failed"],
};

const EFFECTS: Record<ContractEffect, Look> = {
  breaking: ["bad", "alert", "Breaking"],
  conditional: ["warn", "half", "Breaks some callers"],
  behavioral: ["warn", "question", "Behaves differently"],
  deprecation: ["neutral", "dash", "Deprecated"],
  additive: ["neutral", "dot", "Added"],
  unknown: ["warn", "question", "Unknown effect"],
};

function look([tone, shape, word]: Look) {
  return (
    <Badge tone={tone} shape={shape}>
      {word}
    </Badge>
  );
}

export const CheckBadge = ({ status }: { readonly status: CheckStatus }) => look(CHECKS[status]);
export const LabelBadge = ({ label }: { readonly label: VerificationLabel }) => look(LABELS[label]);
export const RunBadge = ({ status }: { readonly status: RunStatus }) => look(RUNS[status]);
export const OutcomeBadge = ({ outcome }: { readonly outcome: RunOutcome }) => look(OUTCOMES[outcome]);
export const StageBadge = ({ status }: { readonly status: StageView["status"] }) => look(STAGES[status]);
export const EffectBadge = ({ effect }: { readonly effect: ContractEffect }) => look(EFFECTS[effect]);
