import { useState } from "react";
import { api } from "../../api/client.ts";
import { useAction } from "../../api/use-action.ts";
import { Button, ConfirmDialog } from "../../ui/index.ts";

interface Props {
  readonly runId: string;
  readonly onCancelled: () => void;
}

export function CancelRun({ runId, onCancelled }: Props) {
  const [open, setOpen] = useState(false);
  const cancel = useAction(api.cancelRun);

  async function confirm() {
    if (await cancel.run(runId)) {
      setOpen(false);
      onCancelled();
    }
  }
  function close() {
    setOpen(false);
    cancel.clearError();
    // The usual reason for a refusal is that the run has just ended, so show its result.
    if (cancel.error) onCancelled();
  }

  return (
    <>
      <Button onClick={() => setOpen(true)}>Stop this run</Button>
      <ConfirmDialog
        open={open}
        title="Stop this run?"
        confirmLabel="Stop this run"
        danger
        pending={cancel.pending}
        error={cancel.error}
        onConfirm={() => void confirm()}
        onCancel={close}
      >
        <p>The run ends without a result and does not continue later. You can start a new one.</p>
      </ConfirmDialog>
    </>
  );
}
