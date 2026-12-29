import { type ReactNode, useState } from "react";
import { api } from "../../api/client.ts";
import type { Repo, RepoPatch } from "../../api/types.ts";
import { useAction } from "../../api/use-action.ts";
import { useStatus } from "../../app/status.tsx";
import { Badge, Button, ConfirmDialog, ErrorNotice, visibleText } from "../../ui/index.ts";

interface Setting {
  readonly field: keyof RepoPatch;
  readonly name: string;
  readonly summary: string;
  readonly question: string;
  /** What the reader accepts by turning it on. */
  readonly warning: ReactNode;
}

const SETTINGS: readonly Setting[] = [
  {
    field: "allow_model",
    name: "AI fixes",
    summary: "Sends pieces of this repository's code to Anthropic when no fixed rule covers a change.",
    question: "Allow AI fixes?",
    warning: (
      <>
        <p>
          Pieces of this repository's code are sent to Anthropic, which keeps them for 30 days. The model we use
          requires that.
        </p>
        <p>
          We leave out secret files and remove credentials that we recognise, but we may not recognise all of
          them. AI use costs money, at most $1.00 for each run.
        </p>
      </>
    ),
  },
  {
    field: "allow_unverified_draft",
    name: "Drafts without tests",
    summary: "Opens a draft pull request even when no test checked the fix.",
    question: "Allow drafts without tests?",
    warning: (
      <>
        <p>
          The fix then passed only our checks that read the code. No test ran, so it may still be wrong. The
          draft says so.
        </p>
        <p>A draft on GitHub can start your automated builds, and those may have access to your secrets.</p>
      </>
    ),
  },
];

interface Props {
  readonly repo: Repo;
  readonly onChanged: () => void;
}

export function Settings({ repo, onChanged }: Props) {
  return (
    <ul className="repos-settings" aria-label={`Settings for ${visibleText(repo.name)}`}>
      {SETTINGS.map((setting) => (
        <SettingRow key={setting.field} setting={setting} repo={repo} onChanged={onChanged} />
      ))}
    </ul>
  );
}

/** Turning a setting on needs a confirmation. Turning it off is always safe, so it happens at once. */
function SettingRow({ setting, repo, onChanged }: Props & { readonly setting: Setting }) {
  const { field, name, question, summary, warning } = setting;
  const [confirming, setConfirming] = useState(false);
  const model = useStatus().data?.model;
  const on = repo[field];
  const change = useAction(async (value: boolean) => {
    await api.patchRepo(repo.id, { [field]: value });
    onChanged();
  });

  async function confirm() {
    if (await change.run(true)) setConfirming(false);
  }
  function cancel() {
    setConfirming(false);
    change.clearError();
  }

  return (
    <li>
      <div className="repos-setting">
        <h3>{name}</h3>
        <Badge tone={on ? "accent" : "neutral"} shape={on ? "dot" : "dash"}>
          {on ? "On" : "Off"}
        </Badge>
        <Button busy={change.pending} onClick={() => (on ? void change.run(false) : setConfirming(true))}>
          {on ? "Turn off" : "Turn on"}{" "}
          <span className="visually-hidden">
            {name} for {visibleText(repo.name)}
          </span>
        </Button>
      </div>
      <p>{summary}</p>
      {field === "allow_model" && on && model?.available === false && (
        <p>It has no effect now, because the server has no API key.</p>
      )}
      {change.error && !confirming && <ErrorNotice title="The setting was not changed" error={change.error} />}
      <ConfirmDialog
        open={confirming}
        title={question}
        confirmLabel="Turn on"
        pending={change.pending}
        error={change.error}
        onConfirm={() => void confirm()}
        onCancel={cancel}
      >
        <p>
          For <strong>{visibleText(repo.name)}</strong>:
        </p>
        {warning}
      </ConfirmDialog>
    </li>
  );
}
