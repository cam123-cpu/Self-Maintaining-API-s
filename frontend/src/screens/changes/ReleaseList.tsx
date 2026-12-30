import type { ReactNode } from "react";
import { Link } from "react-router";
import { api } from "../../api/client.ts";
import type { Detection, OutdatedRelease, ReleaseListResponse, ReleaseSummary } from "../../api/types.ts";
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

const OUTDATED_COLUMNS: readonly Column<OutdatedRelease>[] = [
  { header: "Release", cell: (release) => <ReleaseName release={release} /> },
  { header: "Provider", cell: (release) => <ExternalText text={release.provider} /> },
  { header: "Compared", cell: (release) => formatTime(release.created_at) },
];

const isReading = ({ detections }: ReleaseListResponse) =>
  detections.some((item) => item.status === "queued" || item.status === "running");

/** Releases without a proof of their files, except where a newer comparison has taken their place. */
const toCompareAgain = ({ outdated }: ReleaseListResponse) => outdated.filter((release) => !release.compared_again);

export function ReleaseList() {
  const releases = useResource("releases", api.listReleases, isReading);
  return (
    <Page title="Changes" intro="What API providers changed, by release. Open a release to decide what we may fix.">
      <ResourceView resource={releases} what="the releases">
        {(data) => (
          <>
            <Section title="Releases">
              {data.releases.length === 0 && toCompareAgain(data).length > 0 ? (
                <Empty title="No release can be used yet">
                  The ones you have must be compared again. They are listed below.
                </Empty>
              ) : data.releases.length === 0 ? (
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
            {toCompareAgain(data).length > 0 && (
              <Section
                title="To compare again"
                intro={
                  <>
                    These releases were saved before we checked which package and version each file is, so they
                    cannot be opened, approved or run. Compare the same versions again below, then decide again. If
                    you gave the files yourself, use <code>python -m sma detect</code> with <code>--old</code> and{" "}
                    <code>--new</code>. A release leaves this list when that is done. Nothing is deleted.
                  </>
                }
              >
                <Table
                  caption="Releases to compare again"
                  columns={OUTDATED_COLUMNS}
                  rows={toCompareAgain(data)}
                  rowKey={(release) => release.id}
                />
              </Section>
            )}
          </>
        )}
      </ResourceView>
      <Section
        title="Compare two versions"
        intro="Only providers and versions in our catalog can be compared. The files are downloaded once and kept. Each must be the right package and version, or nothing is compared."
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
  const unidentified = detection.error.code === "artifact_identity";
  return (
    <>
      <Badge tone="bad" shape="cross">
        {unidentified ? "Failed: file not identified" : "Failed"}
      </Badge>
      <p>
        <ExternalText text={detection.error.message} />
      </p>
      {unidentified && (
        <p>
          Nothing was compared and no release was saved. We compare only files that show they are the requested package and version.
        </p>
      )}
    </>
  );
}
