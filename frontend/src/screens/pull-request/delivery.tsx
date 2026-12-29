import type { Delivery } from "../../api/types.ts";
import { Badge, ExternalLink, ExternalText } from "../../ui/index.ts";

const SENT: Record<Delivery["state"], readonly [title: string, text: string]> = {
  planned: ["Not sent yet", "Nothing has been sent to GitHub."],
  branch_pushed: ["Partly sent", "This tool stopped after its branch was sent and before the pull request was open."],
  open: ["Open on GitHub", "It waits for a person to review it. This tool never merges."],
  merged: ["Merged by a person", "This tool never merges."],
  closed_by_human: ["Closed by a person", "It is not opened again."],
  blocked: ["Blocked", "This tool stopped before the pull request was complete."],
};

interface Props {
  readonly dryRun: boolean;
  readonly delivery: Delivery | null;
}

/** Says first whether anything left this computer. */
export function DeliveryNotice({ dryRun, delivery }: Props) {
  if (dryRun) {
    return (
      <div className="pull-request-notice pull-request-notice-dry">
        <p className="pull-request-notice-title">Dry run</p>
        <p>Nothing was sent to GitHub. This is exactly what would be sent.</p>
      </div>
    );
  }
  const state = delivery?.state ?? "planned";
  const [title, text] = SENT[state];
  return (
    <div className="pull-request-notice">
      <p className="pull-request-notice-title">
        {state === "blocked" ? (
          <Badge tone="bad" shape="cross">
            {title}
          </Badge>
        ) : (
          <Badge tone="accent" shape="dot">
            {title}
          </Badge>
        )}
      </p>
      <p>{text}</p>
      {delivery?.detail && <ExternalText text={delivery.detail} block />}
      {delivery?.url && (
        <p>
          <ExternalLink url={delivery.url}>See it on GitHub</ExternalLink>
        </p>
      )}
    </div>
  );
}
