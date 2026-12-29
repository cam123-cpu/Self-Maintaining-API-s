import { useEffect, useRef, useState } from "react";
import { Link } from "react-router";
import { ApiError, api } from "../../api/client.ts";
import type { ChangeView } from "../../api/types.ts";
import { useAction } from "../../api/use-action.ts";
import { paths } from "../../app/paths.ts";
import { Button, count, ErrorNotice, ExternalText, formatTime, Section } from "../../ui/index.ts";
import { ConfirmGuess } from "./ConfirmGuess.tsx";
import { DecisionBadge } from "./DecisionBadge.tsx";
import { canApprove, isWaiting } from "./words.ts";

interface Props {
  readonly view: ChangeView;
  /** The rest of the release, to offer the next one that waits. */
  readonly others: readonly ChangeView[];
  /** The shown version is known to be old. */
  readonly blocked: boolean;
  readonly onDecided: () => void;
  readonly onStale: () => void;
}

export function DecisionPanel(props: Props) {
  return (
    <aside className="changes-decision">
      <Section title="Your decision">
        {canApprove(props.view.change) ? (
          <Decide {...props} />
        ) : (
          <p>
            {props.view.change.basis === "prose"
              ? "There is nothing to approve. We never edit code because of the provider's text alone."
              : "There is nothing to approve, because no replacement is known."}
          </p>
        )}
      </Section>
      <Next others={props.others} />
    </aside>
  );
}

function Decide({ view, blocked, onDecided, onStale }: Props) {
  const { approval, change, fixability } = view;
  const [confirming, setConfirming] = useState(false);
  const guessed = change.replacement?.basis === "inferred";

  const decide = useAction(async (decision: "approve" | "reject", confirmed: boolean) => {
    const { fingerprint } = change;
    try {
      await api.decide(change.id, { decision, fingerprint, confirm_replacement: confirmed });
    } catch (error) {
      if (!(error instanceof ApiError && error.code === "stale_fingerprint")) throw error;
      onStale();
      return;
    }
    saved.current = true;
    onDecided();
  });

  // The button that was pressed goes away with the decision, so the keyboard focus needs a new place.
  const state = useRef<HTMLDivElement>(null);
  const decided = approval && `${approval.decision} ${approval.decided_at}`;
  const saved = useRef(false);
  useEffect(() => {
    if (saved.current) state.current?.focus();
    saved.current = false;
  }, [decided]);

  async function approveGuess() {
    if (await decide.run("approve", true)) setConfirming(false);
  }
  function cancel() {
    setConfirming(false);
    decide.clearError();
  }

  return (
    <>
      <div ref={state} tabIndex={-1} className="changes-state">
        <DecisionBadge view={view} />
        <p>
          {approval !== null && `Decided on ${formatTime(approval.decided_at)}. `}
          {explain(view)}
        </p>
      </div>
      {fixability === "report" && <p>We never fix this kind of change. Your decision is only recorded.</p>}
      <div className="changes-buttons">
        {approval?.decision !== "approve" && (
          <Button
            variant="primary"
            disabled={blocked}
            busy={decide.pending}
            onClick={() => (guessed ? setConfirming(true) : void decide.run("approve", false))}
          >
            {guessed ? "Approve the guess" : "Approve"}
          </Button>
        )}
        {approval?.decision !== "reject" && (
          <Button disabled={blocked} busy={decide.pending} onClick={() => void decide.run("reject", false)}>
            Reject
          </Button>
        )}
      </div>
      {decide.error && !confirming && (
        <ErrorNotice title="Your decision was not saved" error={decide.error} />
      )}
      {guessed && (
        <ConfirmGuess
          // A new version needs a new confirmation.
          key={change.fingerprint}
          change={change}
          open={confirming}
          pending={decide.pending}
          error={decide.error}
          onConfirm={() => void approveGuess()}
          onCancel={cancel}
        />
      )}
    </>
  );
}

function explain({ approval }: ChangeView): string {
  if (approval === null) {
    return "Approve only if the replacement is right. This changes no code by itself; it lets later runs write the fix.";
  }
  return approval.decision === "approve"
    ? "Later runs may write this fix. Pull requests that are already open stay as they are."
    : "Later runs list the affected code and do not change it.";
}

function Next({ others }: { readonly others: readonly ChangeView[] }) {
  const waiting = others.filter(isWaiting);
  const next = waiting[0];
  if (next === undefined) return null;
  return (
    <nav className="changes-next" aria-label="Next decision">
      <p>{count(waiting.length, "other change")} in this release to decide. Next:</p>
      <Link to={paths.change(next.change.release_id, next.change.id)}>
        <ExternalText text={next.title} />
      </Link>
    </nav>
  );
}
