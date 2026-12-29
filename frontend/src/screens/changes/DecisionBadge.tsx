import type { ChangeView } from "../../api/types.ts";
import { Badge } from "../../ui/index.ts";

export function DecisionBadge({ view: { approval } }: { readonly view: ChangeView }) {
  if (approval === null) {
    return (
      <Badge tone="warn" shape="dot">
        Waiting
      </Badge>
    );
  }
  return approval.decision === "approve" ? (
    <Badge tone="good" shape="check">
      Approved
    </Badge>
  ) : (
    <Badge tone="neutral" shape="cross">
      Rejected
    </Badge>
  );
}
