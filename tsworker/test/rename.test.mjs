import assert from "node:assert/strict";
import { test } from "node:test";
import { fix, fixEach, rename, request, run, sdk, symbolChange } from "./helpers.mjs";

const ACME = { sdk: sdk("acme", { "index.d.ts": "export declare class Old { a: string }\nexport declare class New { a: string }\nexport declare class Client { files: Files }\nexport declare class Files { del(id: string): void; delete(id: string): void }\n" }) };
const CLASS = symbolChange("acme", "Old", ["acme:Old"], rename("New"), "class");
const DEL = symbolChange("acme", "Files.del", ["acme:Client().files.del"], rename("delete"));

test("every token of a direct import changes, or none", () => {
  const [plain, alias, conflict, exported, linked, shorthand, namespace] = fixEach(
    [
      'import { Old } from "acme";\nexport const make = (): Old => new Old();\n',
      'import { Old as Mine } from "acme";\nexport const make = () => new Mine();\n',
      'import { Old, New } from "acme";\nexport const both = [Old, New];\n',
      'export { Old } from "acme";\n',
      'import { Old } from "acme";\nexport const make = () => new Old();\nexport { Old };\n',
      'import { Old } from "acme";\nexport const all = { Old };\n',
      'import * as acme from "acme";\nexport const make = () => new acme.Old();\n',
    ],
    [CLASS],
    ACME,
  );
  assert.equal(plain.text, plain.before.replaceAll("Old", "New"));
  assert.equal(alias.text, alias.before.replace("Old as", "New as"));
  assert.deepEqual(conflict.codes, ["name_conflict", "name_conflict"]);
  assert.deepEqual(exported.codes, ["public_reexport"]);
  assert.deepEqual(linked.codes, ["linked_site_abstained", "linked_site_abstained", "public_reexport"]);
  assert.match(shorthand.text, /import \{ New \}[^]*\{ Old: New \}/);
  assert.match(namespace.text, /new acme\.New\(\)/);
});

test("strings, overrides and module blocks stay as they are", () => {
  const [string, override, augmented] = fixEach(
    [
      'import { Client } from "acme";\nexport const drop = (c: Client) => c.files["del"]("a");\n',
      'import { Files } from "acme";\nexport class Mine extends Files {\n  del(id: string) {\n    console.log(id);\n  }\n}\n',
      'import "acme";\ndeclare module "acme" {\n  interface Files {\n    del(id: string, force: boolean): void;\n  }\n}\n',
    ],
    [DEL],
    ACME,
  );
  assert.deepEqual([string.codes, override.codes, augmented.codes], [["dynamic_code"], ["unsupported_syntax"], ["unsupported_syntax"]]);
});

test("an unknown receiver is never exact", () => {
  const files = {
    "a.ts": 'import { Client } from "acme";\nexport const drop = (files: any) => files.del("a");\nexport const c = Client;\n',
    "b.ts": 'export const drop = (cache: any) => cache.del("a");\n',
    "c.ts": 'export const name = "acme.Old";\n',
  };
  const { sites } = run(request("scan", files, [DEL, CLASS], ACME));
  assert.deepEqual(sites.map((site) => [site.path, site.confidence]), [["a.ts", "probable"], ["c.ts", "possible"]]);
});

test("a call that is passed on is probable for an argument change", () => {
  const change = symbolChange("acme", "Files.del", ["acme:Client().files.del"], {
    type: "rewrite_args",
    old_args: [{ ref: "id", position: 0, keyword: null, required: true, value: "string", object_keys: [] }],
    new_args: [{ type: "object", entries: [{ key: "id", ref: "id" }] }],
    keep_keywords: [],
  });
  const [call, passed, typed] = fixEach(
    [
      'import { Client } from "acme";\nexport const drop = (c: Client, id: string) => c.files.del(id);\n',
      'import { Client } from "acme";\nexport const run = (c: Client) => ["a"].forEach(c.files.del);\n',
      'import { Client } from "acme";\nexport const drop = (c: Client, id: string) => c.files.del<string>(id);\n',
    ],
    [change],
    ACME,
  );
  assert.match(call.text, /c\.files\.del\(\{ id: id \}\)/);
  assert.deepEqual(passed.confidence, ["probable"]);
  assert.deepEqual(typed.codes, ["unsupported_syntax"]);
});

test("a computed member name is judged by its type", () => {
  const drop = (type, receiver = "c.files") => `import { Client } from "acme";\nexport const drop = (c: Client, own: Record<string, any>, name: ${type}) => (${receiver} as any, ${receiver}[name]);\n`;
  const files = {
    "a.ts": drop('"del"'),
    "b.ts": drop('"del" | "delete"'),
    "c.ts": drop('"delete"'),
    "d.ts": drop("string"),
    "e.ts": drop("number"),
    "f.ts": drop("string", "own"),
  };
  const { sites } = run(request("scan", files, [DEL], ACME));
  assert.deepEqual(sites.map((site) => [site.path, site.confidence]), [["a.ts", "probable"], ["b.ts", "probable"], ["d.ts", "possible"]]);
});

/** Fix one small project of several files. */
function fixProject(files, change = CLASS) {
  const { text, sites, results } = fix(files, [change], ACME);
  const exact = sites.filter((site) => site.confidence === "exact");
  const codes = results.map((result, index) => `${exact[index].path} ${result.abstention?.code ?? "edited"}`);
  return { text, sites, codes };
}

test("require() with a pattern: only the key changes", () => {
  const cases = {
    'const { Old } = require("acme");\nmodule.exports = () => new Old();\n': 'const { New: Old } = require("acme");\nmodule.exports = () => new Old();\n',
    'const { Old: Mine } = require("acme");\nmodule.exports = () => new Mine();\n': 'const { New: Mine } = require("acme");\nmodule.exports = () => new Mine();\n',
    'const { Old } = require("acme");\nmodule.exports = { Old };\n': 'const { New: Old } = require("acme");\nmodule.exports = { Old };\n',
    'const acme = require("acme");\nmodule.exports = () => new acme.Old();\n': 'const acme = require("acme");\nmodule.exports = () => new acme.New();\n',
    'const { Old } = require("acme");\nmodule.exports = (kind = Old) => kind;\n': 'const { New: Old } = require("acme");\nmodule.exports = (kind = Old) => kind;\n',
    'const Old = require("acme").Old;\nmodule.exports = () => new Old();\n': 'const Old = require("acme").New;\nmodule.exports = () => new Old();\n',
  };
  for (const [before, after] of Object.entries(cases)) {
    assert.equal(fixProject({ "a.js": before }).text["a.js"], after);
  }
});

test("names that only look like the import are not renamed", () => {
  const { text } = fixProject({
    "a.ts": 'import * as acme from "acme";\nconst Old = acme.Old;\nexport const make = () => new Old();\n',
    "b.ts": 'import * as acme from "acme";\nconst { Old } = acme;\nexport const make = () => new Old();\n',
  });
  assert.equal(text["a.ts"], 'import * as acme from "acme";\nconst Old = acme.New;\nexport const make = () => new Old();\n');
  assert.equal(text["b.ts"], 'import * as acme from "acme";\nconst { New: Old } = acme;\nexport const make = () => new Old();\n');
});

test("a removal without a new name still lists every use", () => {
  const removed = symbolChange("acme", "Old", ["acme:Old"], null, "class");
  const { sites } = run(request("scan", { "a.js": 'const { Old } = require("acme");\nmodule.exports = () => new Old();\n' }, [removed], ACME));
  assert.deepEqual(sites.map((site) => site.line), [1, 2]);
});

test("default values and class properties are uses", () => {
  const bodies = [
    "export const make = ({ kind = Old } = {}) => new kind();",
    "export const make = ([kind = Old]) => new kind();",
    "export const make = (kind = Old) => new kind();",
    "export class Factory {\n  kind = Old;\n}",
    "export class Factory {\n  static Old = Old;\n}",
    "let kind;\n({ kind = Old } = {});\nexport { kind };",
    "export const { Old: mine = Old } = {};",
  ];
  const results = fixEach(bodies.map((body) => `import { Old } from "acme";\n${body}\n`), [CLASS], ACME);
  for (const [index, result] of results.entries()) {
    const expected = result.before.replaceAll("Old", "New").replace("static New", "static Old").replace("{ New: mine", "{ Old: mine");
    assert.equal(result.text, expected, bodies[index]);
  }
});

test("a repository module that passes the name on keeps the old name", () => {
  const user = "export const make = () => new compat.Old();\n";
  const cases = [
    [{ "compat.ts": 'import { Old } from "acme";\nexport { Old };\n', "a.ts": `import * as compat from "./compat";\n${user}` }, "a.ts"],
    [{ "compat.ts": 'export { Old } from "acme";\n', "a.ts": `import * as compat from "./compat";\n${user}` }, "a.ts"],
    [{ "compat.ts": 'export { Old } from "acme";\n', "a.ts": 'import * as compat from "./compat";\nexport let kind: compat.Old;\n' }, "a.ts"],
    [{ "compat.ts": 'export { Old } from "acme";\n', "a.ts": 'import * as compat from "./compat";\nconst { Old } = compat;\nexport const make = () => new Old();\n' }, "a.ts"],
    [{ "compat.js": 'const { Old } = require("acme");\nmodule.exports = { Old };\n', "a.js": 'const { Old } = require("./compat");\nmodule.exports = () => new Old();\n' }, "a.js"],
    [{ "compat.js": 'const { Old } = require("acme");\nmodule.exports = { Old };\n', "a.js": 'const compat = require("./compat");\nmodule.exports = () => new compat.Old();\n' }, "a.js"],
    [{ "compat.js": 'exports.Old = require("acme").Old;\n', "a.js": 'const compat = require("./compat");\nmodule.exports = () => new compat.Old();\n' }, "a.js"],
  ];
  for (const [files, path] of cases) {
    const { text, codes } = fixProject(files);
    assert.equal(text[path], files[path]);
    assert.ok(!codes.includes(`${path} edited`), files[path]);
  }
  const { text } = fixProject(cases[4][0]);
  assert.match(text["compat.js"], /const \{ New: Old \} = require\("acme"\);\nmodule\.exports = \{ Old \};/);
});

test("an absent argument before a present one is not written over", () => {
  const rule = (newArgs) => symbolChange("acme", "Client.put", ["acme:Client().put"], {
    type: "rewrite_args",
    old_args: [
      { ref: "id", position: 0, keyword: null, required: true, value: "any", object_keys: [] },
      { ref: "options", position: 1, keyword: null, required: false, value: "any", object_keys: [] },
    ],
    new_args: newArgs,
    keep_keywords: [],
  });
  const pass = { type: "pass", ref: "options", keyword: null };
  const id = { type: "object", entries: [{ key: "id", ref: "id" }] };
  const extra = { sdk: sdk("acme", { "index.d.ts": "export declare class Client { put(id: any, options?: any): void }\n" }) };
  const calls = ['c.put("x")', 'c.put("x", y)'];
  const sources = calls.map((call) => `import { Client } from "acme";\nexport const put = (c: Client, y: object) => ${call};\n`);
  const [short, full] = fixEach(sources, [rule([pass, id])], extra);
  assert.deepEqual([short.codes, short.text], [["conditions_not_met"], short.before]);
  assert.match(full.text, /c\.put\(y, \{ id: "x" \}\)/);
  assert.match(fixEach(sources, [rule([id, pass])], extra)[0].text, /c\.put\(\{ id: "x" \}\)/);
});
