import type { ReactNode } from "react";
import { Link } from "react-router";
import type { DetectedVersion, RunDetail } from "../../api/types.ts";
import { paths } from "../../app/paths.ts";
import {
  Badge,
  count,
  ErrorNotice,
  ExternalText,
  Facts,
  formatCost,
  formatTime,
  LabelBadge,
  OutcomeBadge,
  RunBadge,
} from "../../ui/index.ts";
import { blocking, CHECK_TEXT, OUTCOME_TEXT, VERSION_SOURCE_TEXT } from "./words.ts";

/** What came of the run, then the facts behind it. */
export function Result({ data }: { readonly data: RunDetail }) {
  const { run, error } = data;
  return (
    <div className="run-result">
      <div className="run-verdict" role="status">
        <div className="run-badges">
          {run.outcome === null ? <RunBadge status={run.status} /> : <OutcomeBadge outcome={run.outcome} />}
          {/* A rejected run has the same word as its label. */}
          {run.label !== null && run.outcome !== "rejected" && <LabelBadge label={run.label} />}
          {data.delivery?.mode === "dry_run" && (
            <Badge tone="neutral" shape="dash">
              Dry run, nothing was sent
            </Badge>
          )}
        </div>
        <p>{verdict(data)}</p>
      </div>
      {error && <ErrorNotice title="The run failed, so it says nothing about this repository" error={error} />}
      {run.status !== "finished" && data.delivery?.mode === "github" && (
        <Notice title="Something was already sent to GitHub">
          <ExternalText text={data.delivery.detail ?? "The run ended while it was sending."} block />
        </Notice>
      )}
      {run.outcome === "rejected" && data.verification && (
        <Notice title="Why it was refused">
          <ul>
            {blocking(data.verification.checks).map((check) => (
              <li key={check.name}>
                Did not pass: {CHECK_TEXT[check.name].name}. <ExternalText text={check.detail} />
              </li>
            ))}
          </ul>
        </Notice>
      )}
      {data.scan_complete === false && (
        <Notice title="The search was incomplete">
          Some files could not be searched, so there may be affected code that is not listed here.
        </Notice>
      )}
      {data.required_upgrade !== null && (
        <Notice title="Before you merge">
          <ExternalText text={data.required_upgrade} block />
        </Notice>
      )}
      {run.status === "finished" && (
        <p>
          <Link to={paths.pullRequest(run.id)}>
            {run.outcome === "pull_request" || run.outcome === "draft_pull_request"
              ? "See the pull request"
              : "See why there is no pull request"}
          </Link>
        </p>
      )}
      <RunFacts data={data} />
    </div>
  );
}

function verdict({ run }: RunDetail): string {
  if (run.outcome !== null) return OUTCOME_TEXT[run.outcome];
  switch (run.status) {
    case "queued":
      return "The run starts when the one before it has ended.";
    case "cancelled":
      return "The run was stopped before it had a result.";
    case "tool_error":
      return "The run could not be completed.";
    default:
      return "The run is in progress. This page updates by itself.";
  }
}

function Notice({ title, children }: { readonly title: string; readonly children: ReactNode }) {
  return (
    <div className="run-notice">
      <p className="run-notice-title">{title}</p>
      <div>{children}</div>
    </div>
  );
}

function RunFacts({ data }: { readonly data: RunDetail }) {
  const { run, model_usage: usage } = data;
  const items = [
    {
      name: "Release",
      value: (
        <Link to={paths.release(run.release_id)}>
          <ExternalText text={run.package} /> <ExternalText text={run.from_version} /> to{" "}
          <ExternalText text={run.to_version} />
        </Link>
      ),
    },
    { name: "Version in use", value: <VersionInUse version={data.detected_version} scanned={data.scan_complete !== null} /> },
    ...(data.delivery_reason === null
      ? []
      : [{ name: "Plan", value: <ExternalText text={data.delivery_reason} /> }]),
    {
      name: "AI use",
      value: usage === null || usage.calls === 0 ? "None" : `${count(usage.calls, "call")}, ${formatCost(usage.cost_micro_usd)}`,
    },
    { name: "Started", value: formatTime(run.created_at) },
  ];
  return <Facts items={items} />;
}

interface VersionProps {
  readonly version: DetectedVersion | null;
  readonly scanned: boolean;
}

function VersionInUse({ version, scanned }: VersionProps) {
  if (version === null) return scanned ? "Unknown" : "Not read";
  return (
    <>
      <ExternalText text={version.value} />, {VERSION_SOURCE_TEXT[version.source]}{" "}
      <code>
        <ExternalText text={version.path} />
      </code>
    </>
  );
}
