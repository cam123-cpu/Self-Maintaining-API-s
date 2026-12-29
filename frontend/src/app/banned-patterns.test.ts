import { globSync, readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

interface Rule {
  readonly name: string;
  readonly pattern: RegExp;
  /** The one file that may do this, because it does it safely. */
  readonly allowedIn?: string;
}

const RULES: Rule[] = [
  { name: "HTML from text", pattern: /dangerouslySetInnerHTML|\b(inner|outer)HTML\b|insertAdjacentHTML|\bsrcDoc\b/i },
  { name: "HTML from text", pattern: /document\.write|createContextualFragment|DOMParser|setHTMLUnsafe/ },
  { name: "code from text", pattern: /\beval\s*\(|\bnew\s+Function\b|\bset(Timeout|Interval)\s*\(\s*["'`]/ },
  { name: "script address", pattern: /javascript\s*:/i },
  { name: "remote address", pattern: /\b(https?|wss?):\/\/[\w$[{]|["'`(]\/\/\w+\./i },
  { name: "request outside the client", pattern: /\bfetch\s*\(|XMLHttpRequest|WebSocket|EventSource|sendBeacon/, allowedIn: "src/api/client.ts" },
  { name: "outside link", pattern: /target=|window\.open|<a\s[^>]*href=\{/, allowedIn: "src/ui/external.tsx" },
];

function violations(file: string, source: string): string[] {
  return source.split("\n").flatMap((line, index) =>
    RULES.filter((rule) => rule.allowedIn !== file && rule.pattern.test(line)).map(
      (rule) => `${file}:${index + 1} ${rule.name}`,
    ),
  );
}

// Tests need bad input. They are not part of the build.
const files = [...globSync("src/**/*.{ts,tsx,css}"), "index.html"]
  .map((file) => file.replaceAll("\\", "/"))
  .filter((file) => !/\.test\.tsx?$/.test(file));

describe("banned patterns", () => {
  it("are not in the app", () => {
    expect(files).toContain("src/app/main.tsx");
    expect(files.flatMap((file) => violations(file, readFileSync(file, "utf8")))).toEqual([]);
  });

  it.each([
    "<p dangerouslySetInnerHTML={{ __html: text }} />",
    "node.innerHTML = text;",
    "eval (text)",
    "new Function(text)",
    'setTimeout("run()", 1)',
    'const link = "javascript:void 0";',
    'import x from "https://cdn.example/x.js";',
    "const url = `https://${host}/`;",
    "@import url(//fonts.example/a.css);",
    'await fetch("/api/runs");',
    "<a href={url}>Source</a>",
    'window.open("/x")',
  ])("are found in %s", (line) => {
    expect(violations("src/screens/run/index.tsx", line)).toHaveLength(1);
  });

  it("do not include ordinary code", () => {
    const line = '<a className="skip-link" href="#main">; evaluate(x); setTimeout(refresh, 1); // see https';
    expect(violations("src/app/Layout.tsx", line)).toEqual([]);
  });
});
