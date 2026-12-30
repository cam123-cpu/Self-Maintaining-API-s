import type { ArtifactIdentity, ReleaseDetail } from "../../api/types.ts";
import { type Column, ExternalText, Section, Table } from "../../ui/index.ts";
import { IDENTITY_WORDS } from "./words.ts";

interface Row {
  readonly file: string;
  readonly identity: ArtifactIdentity;
}

const COLUMNS: readonly Column<Row>[] = [
  { header: "File", cell: ({ file }) => file },
  { header: "Name", cell: ({ identity }) => <ExternalText text={identity.name} /> },
  { header: "Version", cell: ({ identity }) => <ExternalText text={identity.version} /> },
  { header: "How we know", cell: ({ identity }) => IDENTITY_WORDS[identity.method] },
  { header: "SHA-256", cell: ({ identity }) => <code>{identity.sha256}</code> },
];

/** What the two compared files are, how we know it, and what that does not prove. */
export function FileIdentity({ release }: { readonly release: ReleaseDetail }) {
  const { from_identity: old, to_identity: current } = release;
  return (
    <Section
      title="The two files we compared"
      intro={
        old.method === "catalog_hash"
          ? "These files do not state their version. Each is exactly the file that our catalog lists for it. We did not check who published them."
          : "Each file states its own name and version, and both are what we asked for. That rules out a mix-up, not a forged file: we did not check who published them."
      }
    >
      <Table
        caption="The two files we compared"
        columns={COLUMNS}
        rows={[
          { file: "Old file", identity: old },
          { file: "New file", identity: current },
        ]}
        rowKey={(row) => row.file}
      />
    </Section>
  );
}
