import {
  EVAL_METRICS,
  type EvalMetric,
  type EvalSplit,
  type EvalSystem,
  type EvalSystemResult,
} from "../../api/types.ts";
import { Badge, type Column, ExternalText, Table } from "../../ui/index.ts";
import { caution, METRIC_TEXT, percent, readGate, SPLIT_TEXT, SYSTEM_TEXT } from "./words.ts";

export interface MetricRow {
  readonly system: EvalSystem;
  readonly split: EvalSplit;
  readonly metric: EvalMetric;
}

/** One row per measurement, with the same measure together so that systems can be compared. */
export function metricRows(results: readonly EvalSystemResult[]): MetricRow[] {
  const rows = results.flatMap(({ system, split, metrics }) => metrics.map((metric) => ({ system, split, metric })));
  const systems = Object.keys(SYSTEM_TEXT);
  return rows.sort(
    (a, b) =>
      EVAL_METRICS.indexOf(a.metric.name) - EVAL_METRICS.indexOf(b.metric.name) ||
      a.split.localeCompare(b.split) ||
      systems.indexOf(a.system) - systems.indexOf(b.system),
  );
}

const COLUMNS: readonly Column<MetricRow>[] = [
  { header: "Measure", cell: ({ metric }) => <Measure metric={metric} /> },
  {
    header: "Tested",
    cell: ({ system, split }) => (
      <>
        {SYSTEM_TEXT[system]}
        <div className="benchmark-detail">{SPLIT_TEXT[split]}</div>
      </>
    ),
  },
  { header: "Result", cell: ({ metric }) => <Counts metric={metric} /> },
  { header: "95% interval", cell: ({ metric }) => <Interval metric={metric} /> },
  { header: "Goal", cell: ({ metric }) => <Goal metric={metric} /> },
];

export function MetricTable({ caption, rows }: { readonly caption: string; readonly rows: readonly MetricRow[] }) {
  return (
    <div className="benchmark-metrics">
      <Table
        caption={caption}
        columns={COLUMNS}
        rows={rows}
        rowKey={({ system, split, metric }) => `${system} ${split} ${metric.name}`}
      />
    </div>
  );
}

function Measure({ metric }: { readonly metric: EvalMetric }) {
  const note = caution(metric);
  return (
    <>
      {METRIC_TEXT[metric.name]}
      {note !== null && <div className="benchmark-detail">{note}</div>}
    </>
  );
}

function Counts({ metric }: { readonly metric: EvalMetric }) {
  if (metric.denominator === 0) return "No data";
  return (
    <>
      <span className="benchmark-count">
        {metric.numerator} of {metric.denominator}
      </span>
      <div className="benchmark-detail">{percent(metric.numerator / metric.denominator)}</div>
    </>
  );
}

function Goal({ metric }: { readonly metric: EvalMetric }) {
  if (metric.gate === null) return "None";
  return (
    <>
      {metric.gate_passed === null ? (
        <Badge tone="neutral" shape="dash">
          No data
        </Badge>
      ) : metric.gate_passed ? (
        <Badge tone="good" shape="check">
          Met
        </Badge>
      ) : (
        <Badge tone="bad" shape="cross">
          Missed
        </Badge>
      )}
      <div className="benchmark-detail">
        <ExternalText text={readGate(metric.gate).text} />
      </div>
    </>
  );
}

function Interval({ metric }: { readonly metric: EvalMetric }) {
  const { numerator, denominator, low, high, gate } = metric;
  if (denominator === 0) return "No data";
  if (low === null || high === null) return "Not given";
  const range = `${percent(low)} to ${percent(high)}`;
  const limit = gate === null ? null : readGate(gate).limit;
  return (
    <div className="benchmark-interval">
      {range}
      <Plot value={numerator / denominator} low={low} high={high} limit={limit} />
    </div>
  );
}

interface PlotProps {
  readonly value: number;
  readonly low: number;
  readonly high: number;
  readonly limit: number | null;
}

/** A line from 0% to 100%. Every value in it is also text in the same row, so it is hidden from readers. */
function Plot({ value, low, high, limit }: PlotProps) {
  const at = (share: number) => `${share * 100}%`;
  return (
    <svg className="benchmark-plot" height="16" aria-hidden="true">
      <line className="benchmark-axis" x1="0%" x2="100%" y1="8" y2="8" />
      <line className="benchmark-range" x1={at(low)} x2={at(high)} y1="8" y2="8" />
      {limit !== null && <line className="benchmark-limit" x1={at(limit)} x2={at(limit)} y1="0" y2="16" />}
      <circle className="benchmark-dot" cx={at(value)} cy="8" r="5" />
    </svg>
  );
}

export function PlotKey() {
  return (
    <ul className="benchmark-key" aria-hidden="true">
      <li>Each line runs from 0% to 100%</li>
      <li>
        <svg width="12" height="16">
          <circle className="benchmark-dot" cx="6" cy="8" r="5" />
        </svg>
        Result
      </li>
      <li>
        <svg width="24" height="16">
          <line className="benchmark-range" x1="2" x2="22" y1="8" y2="8" />
        </svg>
        95% interval
      </li>
      <li>
        <svg width="4" height="16">
          <line className="benchmark-limit" x1="2" x2="2" y1="0" y2="16" />
        </svg>
        Goal
      </li>
    </ul>
  );
}
