import type { RunDetail, SkippedFile } from "../../api/types.ts";
import { type Column, count, ExternalText, Section, Table } from "../../ui/index.ts";
import { skipKind } from "./words.ts";

const COLUMNS: readonly Column<SkippedFile>[] = [
  {
    header: "File",
    cell: (file) => (
      <code>
        <ExternalText text={file.path} />
      </code>
    ),
  },
  { header: "Why", cell: (file) => <ExternalText text={file.detail} /> },
  { header: "Kind of problem", cell: skipKind },
];

/** Files the search left out. Open from the start when that makes the result incomplete. */
export function SkippedFiles({ data }: { readonly data: RunDetail }) {
  if (data.skipped.length === 0) return null;
  return (
    <Section title="Files not searched">
      <details open={data.scan_complete === false}>
        <summary>{count(data.skipped.length, "file")}</summary>
        <Table
          caption="Files not searched"
          columns={COLUMNS}
          rows={data.skipped}
          rowKey={(file) => `${file.code} ${file.path}`}
        />
      </details>
    </Section>
  );
}
