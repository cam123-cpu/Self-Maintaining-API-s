import type { EvalMiss } from "../../api/types.ts";
import { type Column, count, Empty, ExternalText, Table } from "../../ui/index.ts";
import { MISS_TEXT, SPLIT_TEXT, SYSTEM_TEXT } from "./words.ts";

const COLUMNS: readonly Column<EvalMiss>[] = [
  {
    header: "Case",
    cell: (miss) => (
      <>
        <ExternalText text={miss.case_id} />
        <div className="benchmark-detail">{SPLIT_TEXT[miss.split]}</div>
      </>
    ),
  },
  { header: "Tested", cell: (miss) => SYSTEM_TEXT[miss.system] },
  { header: "Mistake", cell: (miss) => MISS_TEXT[miss.kind] },
  {
    header: "Place",
    cell: (miss) => (
      <code>
        <ExternalText text={miss.path} />:{miss.line}
      </code>
    ),
  },
  { header: "Detail", cell: (miss) => <ExternalText text={miss.detail} /> },
];

/** The tool's own mistakes. Those of plain text search are there to compare with, and there are many. */
export function Misses({ misses }: { readonly misses: readonly EvalMiss[] }) {
  const baseline = misses.filter((miss) => miss.system === "search_replace");
  const own = misses.filter((miss) => miss.system !== "search_replace");
  return (
    <>
      {own.length === 0 ? (
        <Empty title="No mistakes of the tool are listed in this report" />
      ) : (
        <MissTable caption="Known mistakes" misses={own} />
      )}
      {baseline.length > 0 && (
        <details>
          <summary>For comparison: {count(baseline.length, "mistake")} of plain text search and replace</summary>
          <MissTable caption="Mistakes of text search and replace" misses={baseline} />
        </details>
      )}
    </>
  );
}

/** Wrong edits first, then the rest in the order of the report. */
function MissTable({ caption, misses }: { readonly caption: string; readonly misses: readonly EvalMiss[] }) {
  const kinds = Object.keys(MISS_TEXT);
  const rows = misses
    .map((miss, index) => ({ ...miss, key: String(index) }))
    .sort((a, b) => kinds.indexOf(a.kind) - kinds.indexOf(b.kind));
  return <Table caption={caption} columns={COLUMNS} rows={rows} rowKey={(row) => row.key} />;
}
