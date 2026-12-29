import { useState } from "react";
import { Link } from "react-router";
import { api } from "../api/client.ts";
import type { StatusResponse } from "../api/types.ts";
import { useAction } from "../api/use-action.ts";
import { Badge, Button, ConfirmDialog, formatTime } from "../ui/index.ts";
import { paths } from "./paths.ts";
import { useStatus } from "./status.tsx";

/** What the tool may do right now, and the switch that stops it. Shown on every screen. */
export function StatusBar() {
  const status = useStatus();
  const engaged = status.data?.kill_switch.engaged ?? false;
  return (
    <div className={engaged ? "status-strip status-strip-stopped" : "status-strip"}>
      <div className="status-bar">
        {status.error && (
          <span role="alert">
            <Badge tone="bad" shape="alert">
              Server status unavailable
            </Badge>
          </span>
        )}
        {status.data && (engaged ? <Stopped status={status.data} /> : <Capabilities status={status.data} />)}
        {status.error && <Button onClick={status.reload}>Try again</Button>}
        {/* Stopping must work even when the status cannot be read. */}
        {status.status !== "loading" && <KillSwitch engaged={engaged} onChanged={status.reload} />}
      </div>
    </div>
  );
}

function Stopped({ status }: { readonly status: StatusResponse }) {
  const since = status.kill_switch.changed_at;
  return (
    <span className="status-bar-stopped">
      <Badge tone="bad" shape="cross">
        Everything is stopped
      </Badge>{" "}
      {since !== null && <>since {formatTime(since)}. </>}
      No run can start and nothing can be sent.
    </span>
  );
}

function Capabilities({ status }: { readonly status: StatusResponse }) {
  const { active_run_id: run, model, network, publish, test_execution: tests } = status;
  return (
    <ul aria-label="What is on">
      {run !== null && (
        <li>
          <Link to={paths.run(run)}>
            <Badge tone="accent" shape="progress">
              Run in progress
            </Badge>
          </Link>
        </li>
      )}
      <li>
        {publish.mode === "github" ? (
          <Badge tone="accent" shape="dot">
            Sends pull requests to GitHub
          </Badge>
        ) : (
          <Badge tone="neutral" shape="dash">
            Dry run, nothing is sent
          </Badge>
        )}
      </li>
      <li>
        {model.available ? (
          <Badge tone="neutral" shape="dot">
            AI fixes available
          </Badge>
        ) : (
          <Badge tone="neutral" shape="dash">
            No AI fixes
          </Badge>
        )}
      </li>
      <li>
        {tests === "fixtures" ? (
          <Badge tone="neutral" shape="dot">
            Tests run for our samples only
          </Badge>
        ) : (
          <Badge tone="neutral" shape="dash">
            Tests do not run
          </Badge>
        )}
      </li>
      {network.offline && (
        <li>
          <Badge tone="neutral" shape="dash">
            {network.files_fetched_at === null
              ? "Offline"
              : `Offline, using files fetched on ${formatTime(network.files_fetched_at)}`}
          </Badge>
        </li>
      )}
    </ul>
  );
}

function KillSwitch({ engaged, onChanged }: { readonly engaged: boolean; readonly onChanged: () => void }) {
  const [open, setOpen] = useState(false);
  const change = useAction(api.setKillSwitch);

  async function confirm() {
    if (await change.run(!engaged)) {
      setOpen(false);
      onChanged();
    }
  }
  function cancel() {
    setOpen(false);
    change.clearError();
  }

  return (
    <>
      <Button variant={engaged ? "secondary" : "danger"} onClick={() => setOpen(true)}>
        {engaged ? "Allow runs again" : "Stop everything"}
      </Button>
      <ConfirmDialog
        open={open}
        title={engaged ? "Allow runs again?" : "Stop everything?"}
        confirmLabel={engaged ? "Allow runs again" : "Stop everything"}
        danger={!engaged}
        pending={change.pending}
        error={change.error}
        onConfirm={() => void confirm()}
        onCancel={cancel}
      >
        {engaged ? (
          <p>New runs can start again. Runs that were stopped do not continue; start them again yourself.</p>
        ) : (
          <p>
            Active runs stop, no new run can start, and no pull request is created or updated. This stays in
            force until someone allows runs again.
          </p>
        )}
      </ConfirmDialog>
    </>
  );
}
