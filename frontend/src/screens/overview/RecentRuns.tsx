import { useState } from "react";
import { Link } from "react-router";
import { api, isActive } from "../../api/client.ts";
import type { RunSummary } from "../../api/types.ts";
import { useResource } from "../../api/use-resource.ts";
import { paths } from "../../app/paths.ts";
import {
  Button,
  type Column,
  Empty,
  ExternalText,
  formatTime,
  LabelBadge,
  OutcomeBadge,
  ResourceView,
  RunBadge,
  Table,
} from "../../ui/index.ts";
import { ReleaseName } from "../changes/ReleaseName.tsx";

const SHOWN = 5;

const COLUMNS: readonly Column<RunSummary>[] = [
  {
    header: "Repository",
    cell: (run) => (
      <Link to={paths.run(run.id)}>
        <ExternalText text={run.repo_name} />
      </Link>
    ),
  },
  { header: "Release", cell: (run) => <ReleaseName release={run} /> },
  {
    header: "Result",
    cell: (run) =>
      run.outcome === null ? <RunBadge status={run.status} /> : <OutcomeBadge outcome={run.outcome} />,
  },
  { header: "Fixes checked", cell: (run) => <Checked run={run} /> },
  { header: "Places fixed", cell: placesFixed },
  { header: "Started", cell: (run) => formatTime(run.created_at) },
];

export function RecentRuns() {
  const [all, setAll] = useState(false);
  const runs = useResource("runs", api.listRuns, (data) => data.runs.some(isActive));
  return (
    <ResourceView resource={runs} what="the runs">
      {(data) => {
        if (data.runs.length === 0) {
          return (
            <Empty title="No run yet">
              Open a release under <Link to={paths.changes()}>Changes</Link> to check a repository against it.
            </Empty>
          );
        }
        const sorted = [...data.runs].sort((a, b) => Number(isActive(b)) - Number(isActive(a)));
        return (
          <>
            <Table
              caption="Recent runs"
              columns={COLUMNS}
              rows={all ? sorted : sorted.slice(0, SHOWN)}
              rowKey={(run) => run.id}
            />
            {!all && sorted.length > SHOWN && (
              <p>
                <Button onClick={() => setAll(true)}>Show all {sorted.length} runs</Button>
              </p>
            )}
          </>
        );
      }}
    </ResourceView>
  );
}

function Checked({ run }: { readonly run: RunSummary }) {
  if (run.label !== null) return <LabelBadge label={run.label} />;
  if (isActive(run)) return <span className="overview-quiet">Not yet</span>;
  return <span className="overview-quiet">{run.status === "finished" ? "No fix to check" : "Not checked"}</span>;
}

/** A run that did not finish may have missed places, so its zero is not a result. */
function placesFixed(run: RunSummary): string {
  if (run.outcome === "rejected") return "None, the fix was refused";
  if (run.sites_total > 0) return `${run.sites_fixed} of ${run.sites_total}`;
  if (run.status === "finished") return "None found";
  return isActive(run) ? "Not known yet" : "Not known";
}
