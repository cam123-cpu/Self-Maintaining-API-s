import { Link } from "react-router";
import { api } from "../../api/client.ts";
import type { ChangeView, ReleaseSummary } from "../../api/types.ts";
import { useResource } from "../../api/use-resource.ts";
import { paths } from "../../app/paths.ts";
import { type Column, count, EffectBadge, Empty, ExternalText, ResourceView, Table } from "../../ui/index.ts";
import { ReleaseName } from "../changes/ReleaseName.tsx";
import { FIX_WORDS, isWaiting } from "../changes/words.ts";

const SHOWN = 5;

interface Row {
  readonly release: ReleaseSummary;
  readonly view: ChangeView;
}

interface Waiting {
  readonly rows: readonly Row[];
  readonly total: number;
  readonly releases: number;
  /** Saved releases that still have to be compared again. Their changes are not counted. */
  readonly outdated: number;
}

async function loadWaiting(signal: AbortSignal): Promise<Waiting> {
  const { releases, outdated } = await api.listReleases(signal);
  // Each of these has at least one waiting change, so this many releases always fill the table.
  const open = releases.filter((release) => release.awaiting_decision > 0);
  const details = await Promise.all(open.slice(0, SHOWN).map((release) => api.getRelease(release.id, signal)));
  return {
    rows: details
      .flatMap(({ summary, changes }) => changes.filter(isWaiting).map((view) => ({ release: summary, view })))
      .slice(0, SHOWN),
    total: open.reduce((sum, release) => sum + release.awaiting_decision, 0),
    releases: releases.length,
    outdated: outdated.filter((release) => !release.compared_again).length,
  };
}

const COLUMNS: readonly Column<Row>[] = [
  {
    header: "Change",
    cell: ({ view: { change, title } }) => (
      <Link to={paths.change(change.release_id, change.id)}>
        <ExternalText text={title} />
      </Link>
    ),
  },
  { header: "Release", cell: ({ release }) => <ReleaseName release={release} /> },
  { header: "Effect", cell: ({ view }) => <EffectBadge effect={view.change.contract_effect} /> },
  { header: "Fix", cell: ({ view }) => FIX_WORDS[view.fixability] },
];

export function WaitingChanges() {
  const waiting = useResource("waiting", loadWaiting);
  return (
    <ResourceView resource={waiting} what="the waiting changes">
      {({ rows, total, releases, outdated }) => {
        if (releases === 0 && outdated > 0) {
          return (
            <Empty title="No release can be used yet">
              <CompareAgain amount={outdated} />
            </Empty>
          );
        }
        if (releases === 0) {
          return (
            <Empty title="No release has been read yet">
              <Link to={paths.changes()}>Compare two versions of an API</Link> to find what changed.
            </Empty>
          );
        }
        if (rows.length === 0) {
          return (
            <Empty title="Nothing waits for you">
              Every change that we could fix has a decision. <Link to={paths.changes()}>See all changes</Link>
              {outdated > 0 && <CompareAgain amount={outdated} />}
            </Empty>
          );
        }
        return (
          <>
            <Table
              caption="Changes waiting for your decision"
              columns={COLUMNS}
              rows={rows}
              rowKey={(row) => row.view.change.id}
            />
            {total > rows.length && (
              <p>
                <Link to={paths.changes()}>{count(total - rows.length, "more change")} to decide</Link>
              </p>
            )}
            {outdated > 0 && <CompareAgain amount={outdated} />}
          </>
        );
      }}
    </ResourceView>
  );
}

function CompareAgain({ amount }: { readonly amount: number }) {
  return (
    <p>
      {count(amount, "saved release")} must be compared again before you can use {amount === 1 ? "it" : "them"}.{" "}
      <Link to={paths.changes()}>See which</Link>
    </p>
  );
}
