import { useState } from "react";
import type { ApiError } from "../../api/client.ts";
import type { ChangeSpec } from "../../api/types.ts";
import { ConfirmDialog, ExternalText } from "../../ui/index.ts";
import { BeforeAfter } from "./ChangeEvidence.tsx";

interface Props {
  readonly change: ChangeSpec;
  readonly open: boolean;
  readonly pending: boolean;
  readonly error: ApiError | null;
  readonly onConfirm: () => void;
  readonly onCancel: () => void;
}

/** The separate confirmation that a replacement needs when we inferred it ourselves. */
export function ConfirmGuess({ change, open, onConfirm, onCancel, ...state }: Props) {
  const [checked, setChecked] = useState(false);
  return (
    <ConfirmDialog
      {...state}
      open={open}
      title="Is our guess right?"
      confirmLabel="Approve this replacement"
      confirmDisabled={!checked}
      onConfirm={onConfirm}
      onCancel={() => {
        setChecked(false);
        onCancel();
      }}
    >
      <p>
        The provider does not say what replaces the old name. If the guess is wrong, our fixes will be wrong too,
        and our checks may not notice.
      </p>
      <BeforeAfter change={change} />
      <label className="changes-confirm">
        <input type="checkbox" checked={checked} onChange={(event) => setChecked(event.target.checked)} />
        <span>
          I checked that{" "}
          <code>
            <ExternalText text={change.replacement?.target ?? ""} />
          </code>{" "}
          is the right replacement.
        </span>
      </label>
    </ConfirmDialog>
  );
}
