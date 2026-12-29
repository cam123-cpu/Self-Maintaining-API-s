import { describe, expect, it } from "vitest";
import { loadSample } from "../api/samples.ts";
import type { PullRequestView } from "../api/types.ts";
import { parseDiff } from "./parse-diff.ts";

const diff = (...lines: string[]) => `${lines.join("\n")}\n`;

describe("parseDiff", () => {
  it.each(["draft", "patch_only", "rejected", "verified"])("keeps every line of the %s sample", (name) => {
    const patch = loadSample<PullRequestView>(`pull_request_view.${name}`).patch ?? "";
    const files = parseDiff(patch);
    const signs = { context: " ", added: "+", removed: "-", note: "\\ " };
    const rebuilt = files?.flatMap((file) => [
      `--- a/${file.path}`,
      `+++ b/${file.path}`,
      ...file.hunks.flatMap((hunk) => [
        hunk.header,
        ...hunk.lines.map((line) => (line.text === "" ? "" : signs[line.kind] + line.text)),
      ]),
    ]);
    expect(rebuilt).toEqual(patch.replace(/^ $/gm, "").trimEnd().split("\n"));
  });

  it("numbers both sides", () => {
    const patch = diff("--- a/x.py", "+++ b/x.py", "@@ -4,2 +4,3 @@", " keep", "-old", "+new", "+more");
    expect(parseDiff(patch)?.[0]?.hunks[0]?.lines).toEqual([
      { kind: "context", before: 4, after: 4, text: "keep" },
      { kind: "removed", before: 5, after: null, text: "old" },
      { kind: "added", before: null, after: 5, text: "new" },
      { kind: "added", before: null, after: 6, text: "more" },
    ]);
  });

  it("does not take a removed line that starts with -- for a new file", () => {
    const patch = diff("--- a/q.sql", "+++ b/q.sql", "@@ -1,2 +1,2 @@", "--- old note", "+++ new note", " x");
    const files = parseDiff(patch);
    expect(files).toHaveLength(1);
    expect(files?.[0]?.hunks[0]?.lines.map((line) => line.text)).toEqual(["-- old note", "++ new note", "x"]);
  });

  it("reads new and deleted files, several files and git headers", () => {
    const patch = diff(
      "diff --git a/new.ts b/new.ts",
      "new file mode 100644",
      "--- /dev/null",
      "+++ b/new.ts",
      "@@ -0,0 +1 @@",
      "+x",
      "\\ No newline at end of file",
      "--- a/gone.ts",
      "+++ /dev/null",
      "@@ -1 +0,0 @@",
      "-y",
    );
    expect(parseDiff(patch)?.map(({ path, change }) => [path, change])).toEqual([
      ["new.ts", "added"],
      ["gone.ts", "deleted"],
    ]);
    expect(parseDiff(patch)?.[0]?.hunks[0]?.lines.at(-1)?.kind).toBe("note");
  });

  it("removes CRLF only when the whole file uses it", () => {
    const head = ["--- a/x", "+++ b/x", "@@ -1 +1 @@"];
    expect(parseDiff(diff(...head, "-a\r", "+b\r"))?.[0]).toMatchObject({
      crlf: true,
      hunks: [{ lines: [{ text: "a" }, { text: "b" }] }],
    });
    expect(parseDiff(diff(...head, "-a\r", "+a"))?.[0]).toMatchObject({
      crlf: false,
      hunks: [{ lines: [{ text: "a\r" }, { text: "a" }] }],
    });
  });

  it.each([
    ["empty text", ""],
    ["prose", "Nothing to see\n"],
    ["a binary file", diff("diff --git a/i.png b/i.png", "Binary files a/i.png and b/i.png differ")],
    ["a cut-off hunk", diff("--- a/x", "+++ b/x", "@@ -1,3 +1,3 @@", " a")],
    ["text after the last hunk", diff("--- a/x", "+++ b/x", "@@ -1 +1 @@", "-a", "+b", "+hidden")],
    ["a file without hunks", diff("--- a/x", "+++ b/x")],
  ])("gives up on %s instead of dropping lines", (_name, patch) => {
    expect(parseDiff(patch)).toBeNull();
  });
});
