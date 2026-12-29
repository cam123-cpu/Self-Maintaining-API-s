import type { EvalSystemResult } from "../../api/types.ts";
import { type Column, Empty, formatCost, formatDuration, Table } from "../../ui/index.ts";
import { SPLIT_TEXT, SYSTEM_TEXT } from "./words.ts";

const total = (row: EvalSystemResult) => row.solved + row.wrong_patch + row.abstained + row.tool_error;

const COLUMNS: readonly Column<EvalSystemResult>[] = [
  {
    header: "Tested",
    cell: (row) => (
      <>
        {SYSTEM_TEXT[row.system]}
        <div className="benchmark-detail">{SPLIT_TEXT[row.split]}</div>
      </>
    ),
  },
  { header: "Cases", numeric: true, cell: total },
  {
    header: "Wrong patch",
    numeric: true,
    cell: (row) => (row.wrong_patch > 0 ? <strong className="benchmark-wrong">{row.wrong_patch}</strong> : 0),
  },
  { header: "Solved", numeric: true, cell: (row) => row.solved },
  { header: "Left alone", numeric: true, cell: (row) => row.abstained },
  { header: "Tool failed", numeric: true, cell: (row) => row.tool_error },
  { header: "Cost", numeric: true, cell: (row) => formatCost(row.cost_micro_usd) },
  { header: "Time", numeric: true, cell: (row) => formatDuration(row.duration_ms) },
];

export function Outcomes({ results }: { readonly results: readonly EvalSystemResult[] }) {
  if (results.length === 0) return <Empty title="This report has no results" />;
  return (
    <Table
      caption="Results by case"
      columns={COLUMNS}
      rows={results}
      rowKey={(row) => `${row.system} ${row.split}`}
    />
  );
}
