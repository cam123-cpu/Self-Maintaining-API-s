import type { ReactNode } from "react";
import { Link } from "react-router";
import { api } from "../../api/client.ts";
import type { Detection, ReleaseListResponse, ReleaseSummary } from "../../api/types.ts";
import { useResource } from "../../api/use-resource.ts";
import { paths } from "../../app/paths.ts";
import {
  Badge,
  type Column,
  EffectBadge,
  Empty,
  ExternalText,
  formatDay,
  formatTime,
  Page,
  ResourceView,
  Section,
  Table,
} from "../../ui/index.ts";
import { DetectForm } from "./DetectForm.tsx";
import { ReleaseName } from "./ReleaseName.tsx";
import { SURFACE_WORDS } from "./words.ts";
import "./changes.css";

const COLUMNS: readonly Column<ReleaseSummary>[] = [
  {
    header: "Release",
    cell: (release) => (
      <Link to={paths.release(release.id)}>
        <ReleaseName release={release} />
      </Link>
    ),
  },
  { header: "Covers", cell: (release) => SURFACE_WORDS[release.surface] },
  { header: "Changes", cell: (release) => <Effects release={release} /> },
  { header: "Fixable automatically", cell: (release) => `${release.fixable} of ${release.changes_total}` },
  { header: "Your decision", cell: (release) => <Waiting amount={release.awaiting_decision} /> },
  {
    header: "In force",
    cell: (release) => (release.effective_at === null ? "No date given" : formatDay(release.effective_at)),
  },
];

const DETECTION_COLUMNS: readonly Column<Detection>[] = [
  {
    header: "Versions",
    cell: (item) => <ExternalText text={`${item.provider} ${item.from_version} to ${item.to_version}`} />,
  },
  { header: "Status", cell: (item) => <DetectionStatus detection={item} /> },
  { header: "Started", cell: (item) => formatTime(item.created_at) },
];

const isReading = ({ detections }: ReleaseListResponse) =>
  detections.some((item) => item.status === "queued" || item.status === "running");

export function ReleaseList() {
  const releases = useResource("releases", api.listReleases, isReading);
  return (
    <Page title="Changes" intro="What API providers changed, by release. Open a release to decide what we may fix.">
      <ResourceView resource={releases} what="the releases">
        {(data) => (
          <>
            <Section title="Releases">
              {data.releases.length === 0 ? (
                <Empty title="No release has been read yet">
                  Compare two versions below, or run <code>python -m sma demo</code> to see the sample provider.
                </Empty>
              ) : (
                <Table caption="Releases" columns={COLUMNS} rows={data.releases} rowKey={(release) => release.id} />
              )}
            </Section>
            {data.detections.length > 0 && (
              <Section title="Comparisons without a result">
                <Table
                  caption="Comparisons in progress or failed"
                  columns={DETECTION_COLUMNS}
                  rows={data.detections}
                  rowKey={(item) => item.id}
                />
              </Section>
            )}
          </>
        )}
      </ResourceView>
      <Section
        title="Compare two versions"
        intro="Only providers and versions in our catalog can be compared. The files are downloaded once and kept."
      >
        <DetectForm onStarted={releases.reload} />
      </Section>
    </Page>
  );
}

function Effects({ release }: { readonly release: ReleaseSummary }): ReactNode {
  if (release.by_effect.length === 0) return "None found";
  return (
    <ul className="changes-effects">
      {release.by_effect.map(({ effect, count }) => (
        <li key={effect}>
          <EffectBadge effect={effect} /> {count}
        </li>
      ))}
    </ul>
  );
}

function Waiting({ amount }: { readonly amount: number }) {
  if (amount === 0) return <span className="changes-quiet">None needed</span>;
  return (
    <Badge tone="warn" shape="dot">
      {`${amount} waiting`}
    </Badge>
  );
}

function DetectionStatus({ detection }: { readonly detection: Detection }) {
  if (detection.error === null) {
    return (
      <Badge tone="accent" shape="progress">
        {detection.status === "queued" ? "Waiting to start" : "Comparing"}
      </Badge>
    );
  }
  return (
    <>
      <Badge tone="bad" shape="cross">
        Failed
      </Badge>
      <p>
        <ExternalText text={detection.error.message} />
      </p>
    </>
  );
}
