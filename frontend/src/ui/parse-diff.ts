export interface DiffLine {
  readonly kind: "context" | "added" | "removed" | "note";
  readonly before: number | null;
  readonly after: number | null;
  readonly text: string;
}

export interface DiffHunk {
  readonly header: string;
  readonly lines: DiffLine[];
}

export interface DiffFile {
  readonly path: string;
  readonly change: "changed" | "added" | "deleted";
  /** Every line ends in CRLF. The line text here leaves it out. */
  readonly crlf: boolean;
  readonly hunks: DiffHunk[];
}

const HUNK = /^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@/;
const FILE_INFO = /^(diff |index |(old|new|deleted) (file )?mode |similarity |rename |copy )/;

function stripPrefix(name: string): string {
  // Some tools add a tab and a time after the name.
  const path = name.split("\t")[0] ?? name;
  return path === "/dev/null" ? path : path.replace(/^[ab]\//, "");
}

/**
 * Read a unified diff. Returns null for anything it does not fully understand, so the caller can show the raw
 * text: a viewer that silently drops a line would hide part of the change.
 */
export function parseDiff(patch: string): DiffFile[] | null {
  const lines = patch.split("\n");
  if (lines.at(-1) === "") lines.pop();
  const files: DiffFile[] = [];
  let index = 0;

  while (index < lines.length) {
    const line = lines[index] ?? "";
    if (FILE_INFO.test(line)) {
      index += 1;
      continue;
    }
    const next = lines[index + 1] ?? "";
    if (!line.startsWith("--- ") || !next.startsWith("+++ ")) return null;
    const oldPath = stripPrefix(line.slice(4).trimEnd());
    const newPath = stripPrefix(next.slice(4).trimEnd());
    index += 2;

    const hunks: DiffHunk[] = [];
    while (lines[index]?.startsWith("@@")) {
      const parsed = parseHunk(lines, index);
      if (parsed === null) return null;
      hunks.push(parsed.hunk);
      index = parsed.end;
    }
    if (hunks.length === 0) return null;
    const change = oldPath === "/dev/null" ? "added" : newPath === "/dev/null" ? "deleted" : "changed";
    files.push(withoutCrlf({ path: change === "deleted" ? oldPath : newPath, change, crlf: false, hunks }));
  }
  return files.length > 0 ? files : null;
}

function parseHunk(lines: readonly string[], start: number): { hunk: DiffHunk; end: number } | null {
  const header = lines[start] ?? "";
  const match = HUNK.exec(header);
  if (!match) return null;
  let before = Number(match[1]);
  let after = Number(match[3]);
  // The counts decide where a hunk ends: a removed line "-- x" looks like a file header.
  let oldLeft = Number(match[2] ?? 1);
  let newLeft = Number(match[4] ?? 1);
  const hunk: DiffHunk = { header, lines: [] };
  let index = start + 1;

  for (; index < lines.length; index += 1) {
    const line = lines[index] ?? "";
    const text = line.slice(1);
    if (line.startsWith("\\")) {
      hunk.lines.push({ kind: "note", before: null, after: null, text: text.trim() });
    } else if (oldLeft === 0 && newLeft === 0) {
      break;
    } else if (line.startsWith("+")) {
      hunk.lines.push({ kind: "added", before: null, after, text });
      after += 1;
      newLeft -= 1;
    } else if (line.startsWith("-")) {
      hunk.lines.push({ kind: "removed", before, after: null, text });
      before += 1;
      oldLeft -= 1;
    } else if (line.startsWith(" ") || line === "") {
      hunk.lines.push({ kind: "context", before, after, text });
      before += 1;
      after += 1;
      oldLeft -= 1;
      newLeft -= 1;
    } else {
      return null;
    }
    if (oldLeft < 0 || newLeft < 0) return null;
  }
  return oldLeft === 0 && newLeft === 0 ? { hunk, end: index } : null;
}

/** Mixed line endings stay in the text, where the viewer spells them out. */
function withoutCrlf(file: DiffFile): DiffFile {
  const code = file.hunks.flatMap((hunk) => hunk.lines).filter((line) => line.kind !== "note");
  if (!code.every((line) => line.text.endsWith("\r"))) return file;
  const strip = (line: DiffLine) => (line.kind === "note" ? line : { ...line, text: line.text.slice(0, -1) });
  const hunks = file.hunks.map((hunk) => ({ ...hunk, lines: hunk.lines.map(strip) }));
  return { ...file, crlf: true, hunks };
}
