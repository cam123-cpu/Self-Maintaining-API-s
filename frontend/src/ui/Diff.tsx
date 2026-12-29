import { CodeBlock, ExternalText } from "./external.tsx";
import { count, visibleText } from "./format.ts";
import { type DiffFile, type DiffLine, parseDiff } from "./parse-diff.ts";
import "./Diff.css";

const SIGNS: Record<DiffLine["kind"], readonly [sign: string, word: string]> = {
  context: ["", ""],
  added: ["+", "Added"],
  removed: ["-", "Removed"],
  note: ["", "Note"],
};
const FILE_WORDS = { changed: "Changed", added: "New file", deleted: "Deleted" } as const;

/** A unified diff, one block per file. A patch that cannot be read is shown as plain text, never dropped. */
export function Diff({ patch }: { readonly patch: string }) {
  const files = parseDiff(patch);
  if (files === null) return <CodeBlock code={patch} label="Patch" />;
  return (
    <div className="diff">
      {files.map((file) => (
        <FileDiff key={file.path} file={file} />
      ))}
    </div>
  );
}

function FileDiff({ file }: { readonly file: DiffFile }) {
  const lines = file.hunks.flatMap((hunk) => hunk.lines);
  const added = lines.filter((line) => line.kind === "added").length;
  const removed = lines.filter((line) => line.kind === "removed").length;
  return (
    <figure className="diff-file">
      <figcaption>
        <code>
          <ExternalText text={file.path} />
        </code>
        <span>
          {FILE_WORDS[file.change]}: {count(added, "line")} added, {removed} removed
          {file.crlf ? ". Windows line endings" : ""}
        </span>
      </figcaption>
      <div className="diff-scroll" role="region" aria-label={`Changes in ${visibleText(file.path)}`} tabIndex={0}>
        <table>
          <thead className="visually-hidden">
            <tr>
              <th scope="col">Old line</th>
              <th scope="col">New line</th>
              <th scope="col">Change</th>
              <th scope="col">Code</th>
            </tr>
          </thead>
          {file.hunks.map((hunk, index) => (
            <tbody key={index}>
              <tr className="diff-hunk">
                <td colSpan={4}>{visibleText(hunk.header)}</td>
              </tr>
              {hunk.lines.map((line, lineIndex) => (
                <Line key={lineIndex} line={line} />
              ))}
            </tbody>
          ))}
        </table>
      </div>
    </figure>
  );
}

function Line({ line }: { readonly line: DiffLine }) {
  const [sign, word] = SIGNS[line.kind];
  return (
    <tr className={`diff-${line.kind}`}>
      <td className="diff-number">{line.before}</td>
      <td className="diff-number">{line.after}</td>
      <td className="diff-sign">
        <span aria-hidden="true">{sign}</span>
        <span className="visually-hidden">{word}</span>
      </td>
      <td className="diff-code">{visibleText(line.text)}</td>
    </tr>
  );
}
