import { Link } from "react-router";
import { api } from "../../api/client.ts";
import type { ChangeView, ReleaseDetail } from "../../api/types.ts";
import { useResource } from "../../api/use-resource.ts";
import { paths } from "../../app/paths.ts";
import {
  type Column,
  count,
  EffectBadge,
  Empty,
  ExternalText,
  Facts,
  formatDay,
  formatTime,
  Page,
  ResourceView,
  Section,
  Table,
} from "../../ui/index.ts";
import { DecisionBadge } from "./DecisionBadge.tsx";
import { FileIdentity } from "./FileIdentity.tsx";
import { ReleaseName } from "./ReleaseName.tsx";
import { StartRun } from "./StartRun.tsx";
import { canApprove, FIX_WORDS, isWaiting, placeOf, releaseName, SURFACE_WORDS } from "./words.ts";
import "./changes.css";

const PARENTS = [{ name: "Changes", to: paths.changes() }];

const COLUMNS: readonly Column<ChangeView>[] = [
  {
    header: "Change",
    cell: ({ change, title }) => (
      <Link to={paths.change(change.release_id, change.id)}>
        <ExternalText text={title} />
      </Link>
    ),
  },
  { header: "Where", cell: ({ change }) => <Place place={placeOf(change)} /> },
  { header: "Effect", cell: ({ change }) => <EffectBadge effect={change.contract_effect} /> },
  { header: "Fix", cell: ({ fixability }) => FIX_WORDS[fixability] },
];
const DECIDED_COLUMNS: readonly Column<ChangeView>[] = [
  ...COLUMNS,
  { header: "Decision", cell: (view) => <DecisionBadge view={view} /> },
];

export function ReleaseScreen({ releaseId }: { readonly releaseId: string }) {
  const release = useResource(releaseId, (signal) => api.getRelease(releaseId, signal));
  return (
    <Page
      title={release.data ? releaseName(release.data.summary) : "Release"}
      heading={release.data ? <ReleaseName release={release.data.summary} /> : "Release"}
      parents={PARENTS}
    >
      <ResourceView resource={release} what="this release">
        {(data) => <Release release={data} />}
      </ResourceView>
    </Page>
  );
}

function Release({ release }: { readonly release: ReleaseDetail }) {
  const { summary, changes, crosscheck_notes: notes } = release;
  const waiting = changes.filter(isWaiting);
  const decided = changes.filter((view) => canApprove(view.change) && view.approval !== null);
  const manual = changes.filter((view) => !canApprove(view.change));
  return (
    <>
      <Facts
        items={[
          { name: "Provider", value: <ExternalText text={summary.provider} /> },
          { name: "Covers", value: SURFACE_WORDS[summary.surface] },
          {
            name: "In force",
            value: summary.effective_at === null ? "No date given" : formatDay(summary.effective_at),
          },
          { name: "Compared", value: formatTime(summary.created_at) },
          ...(notes.length > 0
            ? [{ name: "About the comparison", value: <ExternalText block text={notes.join("\n")} /> }]
            : []),
        ]}
      />
      {changes.length === 0 && (
        <Empty title="No changes were found">
          The comparison finished and found no difference that it can recognise.
        </Empty>
      )}
      {waiting.length > 0 && (
        <Section
          title={`Waiting for your decision (${waiting.length})`}
          intro="We fix nothing for a change until you approve it."
        >
          <Table caption="Waiting for your decision" columns={COLUMNS} rows={waiting} rowKey={keyOf} />
        </Section>
      )}
      {decided.length > 0 && (
        <Section title={`Decided (${decided.length})`}>
          <Table caption="Decided" columns={DECIDED_COLUMNS} rows={decided} rowKey={keyOf} />
        </Section>
      )}
      {manual.length > 0 && (
        <Section
          title={`For you to fix by hand (${manual.length})`}
          intro="No replacement is known that would be safe to apply. A run lists the affected code it finds."
        >
          <Table caption="For you to fix by hand" columns={COLUMNS} rows={manual} rowKey={keyOf} />
        </Section>
      )}
      {changes.length > 0 && (
        <Section
          title="Check a repository"
          intro={
            waiting.length > 0
              ? `${count(waiting.length, "change")} still ${waiting.length === 1 ? "waits" : "wait"} for your decision. Code affected by ${waiting.length === 1 ? "it" : "them"} is listed, not fixed.`
              : "A run finds the affected code, fixes what you approved and checks the result. It never merges."
          }
        >
          <StartRun releaseId={summary.id} />
        </Section>
      )}
      <FileIdentity release={release} />
    </>
  );
}

const keyOf = (view: ChangeView) => view.change.id;

function Place({ place }: { readonly place: string | null }) {
  if (place === null) return <span className="changes-quiet">Everywhere</span>;
  return (
    <code>
      <ExternalText text={place} />
    </code>
  );
}
