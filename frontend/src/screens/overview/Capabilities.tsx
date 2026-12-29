import type { ReactNode } from "react";
import type { StatusResponse } from "../../api/types.ts";
import { useStatus } from "../../app/status.tsx";
import { Badge, type Column, ExternalText, formatTime, ResourceView, Table } from "../../ui/index.ts";

interface Row {
  readonly name: string;
  readonly on: boolean;
  readonly word: string;
  readonly detail: ReactNode;
}

const COLUMNS: readonly Column<Row>[] = [
  { header: "Part", cell: (row) => row.name },
  {
    header: "State",
    cell: (row) => (
      <Badge tone={row.on ? "accent" : "neutral"} shape={row.on ? "dot" : "dash"}>
        {row.word}
      </Badge>
    ),
  },
  { header: "What it means", cell: (row) => row.detail },
];

function rowsOf({ kill_switch, model, network, publish, test_execution, tools }: StatusResponse): Row[] {
  const { changed_at: since, engaged } = kill_switch;
  const fetched = network.files_fetched_at;
  return [
    {
      name: "Runs",
      on: !engaged,
      word: engaged ? "Stopped" : "Allowed",
      detail: engaged
        ? `${since === null ? "" : `Stopped since ${formatTime(since)}. `}No run can start and nothing can be sent.`
        : "Stop everything with the button at the top of the page.",
    },
    {
      name: "Pull requests",
      on: publish.mode === "github",
      word: publish.mode === "github" ? "Sent" : "Dry run",
      detail: <ExternalText text={publish.detail} />,
    },
    {
      name: "AI fixes",
      on: model.available,
      word: model.available ? "Available" : "Off",
      detail: <ExternalText text={model.detail} />,
    },
    {
      name: "Running tests",
      on: test_execution === "fixtures",
      word: test_execution === "fixtures" ? "Samples only" : "Off",
      detail:
        test_execution === "fixtures"
          ? "Tests run for our own sample repositories. The code of other repositories is never run."
          : "No tests run, so no fix can be labelled verified.",
    },
    {
      name: "Network",
      on: !network.offline,
      word: network.offline ? "Offline" : "On",
      detail: network.offline
        ? `Only saved files are used${fetched === null ? "" : `, fetched on ${formatTime(fetched)}`}.`
        : "Provider files can be downloaded from hosts in our catalog.",
    },
    ...tools.map((tool) => ({
      name: tool.name,
      on: tool.available,
      word: tool.available ? "Found" : "Not available",
      detail: (
        <ExternalText
          text={[tool.version && `Version ${tool.version}`, tool.detail].filter(Boolean).join(". ") || "No details"}
        />
      ),
    })),
  ];
}

export function Capabilities() {
  const status = useStatus();
  return (
    <ResourceView resource={status} what="what is on and off">
      {(data) => (
        <Table caption="What is on and off" columns={COLUMNS} rows={rowsOf(data)} rowKey={(row) => row.name} />
      )}
    </ResourceView>
  );
}
