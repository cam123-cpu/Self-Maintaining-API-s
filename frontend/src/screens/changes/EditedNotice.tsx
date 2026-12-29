import { useEffect, useRef, useState } from "react";
import type { ChangeSpec } from "../../api/types.ts";
import { Button, Notice } from "../../ui/index.ts";

/** Remembers the version the reader saw when the server refused a decision on it. Per change. */
export function useEdited(changeId: string) {
  const [seen, setSeen] = useState<ChangeSpec | null>(null);
  return {
    edited: seen?.id === changeId ? seen : null,
    markEdited: setSeen,
    clearEdited: () => setSeen(null),
  };
}

const PARTS: readonly (readonly [name: string, read: (change: ChangeSpec) => unknown])[] = [
  ["the text before the change", (change) => change.before],
  ["the text after the change", (change) => change.after],
  ["the replacement", (change) => change.replacement],
  ["the proposed fix", (change) => change.transform],
  ["the effect", (change) => change.contract_effect],
  ["when the fix can be merged", (change) => change.works_on],
  ["how we know", (change) => [change.basis, change.evidence]],
];

function differences(seen: ChangeSpec, current: ChangeSpec): string[] {
  return PARTS.filter(([, read]) => JSON.stringify(read(seen)) !== JSON.stringify(read(current))).map(
    ([name]) => name,
  );
}

interface Props {
  readonly seen: ChangeSpec;
  readonly current: ChangeSpec;
  readonly onReload: () => void;
}

/** Shown after a decision was refused because the change is no longer the one the reader saw. */
export function EditedNotice({ seen, current, onReload }: Props) {
  const box = useRef<HTMLDivElement>(null);
  const loaded = seen.fingerprint !== current.fingerprint;
  // The text that has to be read again is far from the buttons. Again after loading: a dialog that closes in
  // between takes the focus back.
  useEffect(() => box.current?.focus(), [loaded]);

  const parts = loaded ? differences(seen, current) : [];
  return (
    <div ref={box} tabIndex={-1} role="alert">
      <Notice title="This change was edited after you opened it. Your decision was not saved">
        {loaded ? (
          <p>
            The page now shows the current version.
            {parts.length > 0 && ` Different: ${parts.join(", ")}.`} Read it again, then decide.
          </p>
        ) : (
          <>
            <p>The page still shows the old version, so you cannot decide yet.</p>
            <Button onClick={onReload}>Load the current version</Button>
          </>
        )}
      </Notice>
    </div>
  );
}
