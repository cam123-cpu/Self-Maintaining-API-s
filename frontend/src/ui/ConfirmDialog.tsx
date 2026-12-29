import { type ReactNode, useEffect, useId, useRef } from "react";
import type { ApiError } from "../api/client.ts";
import { Button } from "./Button.tsx";
import { ErrorNotice } from "./states.tsx";
import "./ConfirmDialog.css";

interface Props {
  readonly open: boolean;
  /** A question that names the action, such as "Stop all runs?" */
  readonly title: string;
  /** What will happen, in plain words. */
  readonly children: ReactNode;
  /** The action itself, such as "Stop all runs". Never "OK" or "Yes". */
  readonly confirmLabel: string;
  readonly danger?: boolean;
  /** For a condition inside `children`, such as a checkbox that is not ticked yet. */
  readonly confirmDisabled?: boolean;
  /** `pending` and `error` come from `useAction`. The dialog stays open until the caller closes it. */
  readonly pending?: boolean;
  readonly error?: ApiError | null;
  readonly onConfirm: () => void;
  readonly onCancel: () => void;
}

/** Asks before an action. Escape cancels, and focus goes back to the button that opened it. */
export function ConfirmDialog({
  open,
  title,
  children,
  confirmLabel,
  danger = false,
  confirmDisabled = false,
  pending = false,
  error = null,
  onConfirm,
  onCancel,
}: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  const titleId = useId();

  useEffect(() => {
    if (open && !dialog.current?.open) dialog.current?.showModal();
    if (!open && dialog.current?.open) dialog.current.close();
  }, [open]);

  return (
    <dialog
      ref={dialog}
      className="dialog"
      aria-labelledby={titleId}
      onCancel={(event) => {
        event.preventDefault();
        if (!pending) onCancel();
      }}
      onClose={() => {
        // Browsers close on a second Escape even when the first was refused. This event arrives late: after a
        // quick reopen the dialog is open again, and the event is about the time before.
        if (open && !dialog.current?.open) onCancel();
      }}
    >
      {open && (
        <>
          <h2 id={titleId}>{title}</h2>
          <div className="dialog-body">{children}</div>
          {error && <ErrorNotice title="That did not work" error={error} />}
          {/* Cancel is first, so it has the focus when the dialog opens. */}
          <div className="dialog-actions">
            <Button onClick={onCancel} disabled={pending}>
              Cancel
            </Button>
            <Button
              variant={danger ? "danger" : "primary"}
              onClick={onConfirm}
              busy={pending}
              disabled={confirmDisabled}
            >
              {confirmLabel}
            </Button>
          </div>
        </>
      )}
    </dialog>
  );
}
