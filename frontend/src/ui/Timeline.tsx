import type { StageName, StageView } from "../api/types.ts";
import { StageBadge } from "./Badge.tsx";
import { ExternalText } from "./external.tsx";
import { formatDuration } from "./format.ts";
import "./Timeline.css";

export const STAGE_WORDS: Record<StageName, string> = {
  snapshot: "Read the repository",
  scan: "Find affected code",
  plan: "Decide what is safe to fix",
  fix: "Write the fixes",
  verify: "Check the fixes",
  review: "Second opinion on AI edits",
  deliver: "Prepare the result",
};

function duration(stage: StageView): string {
  if (stage.started_at === null || stage.finished_at === null) return "";
  return formatDuration(Date.parse(stage.finished_at) - Date.parse(stage.started_at));
}

/** The stages of a run, in order. */
export function Timeline({ stages }: { readonly stages: readonly StageView[] }) {
  return (
    <ol className="timeline">
      {stages.map((stage) => (
        <li
          key={stage.name}
          className={`timeline-${stage.status}`}
          aria-current={stage.status === "running" ? "step" : undefined}
        >
          <span className="timeline-name">{STAGE_WORDS[stage.name]}</span>
          <StageBadge status={stage.status} />
          <span className="timeline-duration">{duration(stage)}</span>
          {stage.detail !== null && (
            <span className="timeline-detail">
              <ExternalText text={stage.detail} />
            </span>
          )}
        </li>
      ))}
    </ol>
  );
}
