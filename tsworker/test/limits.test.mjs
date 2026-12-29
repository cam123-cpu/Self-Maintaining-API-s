// Repository text that would make the worker slow, or hide a site behind another value.
import assert from "node:assert/strict";
import { test } from "node:test";
import { API, httpChange, request, run, sdk, symbolChange } from "./helpers.mjs";

const REFUND = httpChange("response.field_removed", "GET", "/payments/{id}/refund", "/fee");
const SDK = sdk("acme", { "index.d.ts": "export default class Acme { files: { delete(id: string): void } }\n" });
const DELETE = symbolChange("acme", "Files.delete", ["acme:default().files.delete"], { type: "rename_symbol", new_name: "remove" });

const scanned = (files, change, extra) => run(request("scan", files, [change], extra));
const quickly = (work) => {
  const start = performance.now();
  const result = work();
  assert.ok(performance.now() - start < 5000, "too slow");
  return result;
};

test("a URL with many unknown parts is matched in linear time", () => {
  const holes = "/${a}x".repeat(40);
  const text = `export const f = (a: string) => fetch(\`\${a}${holes}/end\`);\nexport const g = (a: string) => fetch(\`${API}/${"${a}a".repeat(40)}/refund\`);\n`;
  const long = httpChange("response.field_removed", "GET", `/${"a".repeat(200)}/{id}`, "/fee");
  quickly(() => scanned({ "a.ts": text }, long));
  quickly(() => scanned({ "a.ts": text }, REFUND));
});

test("many unknown segments against many path parameters are matched in linear time", () => {
  const path = "/{p}".repeat(30);
  const text = `export const f = (a: string) => fetch(\`${API}${"/${a}".repeat(24)}/end\`);\n`;
  quickly(() => scanned({ "a.ts": text }, httpChange("operation.removed", "GET", `${path}/last`, null)));
});

test("constants that are made of each other do not grow without end", () => {
  const lines = ['const a0 = "x".repeat(1) + "yyyyyyyyyy";'];
  for (let index = 1; index <= 40; index += 1) lines.push(`const a${index} = \`${`\${a${index - 1}}`.repeat(10)}\`;`);
  for (const last of [8, 40]) quickly(() => scanned({ "a.ts": `${lines.join("\n")}\nfetch(a${last});\nfetch("${API}/payments/1/refund" + a${last});\n` }, REFUND));
});

test("modules, classes and names that lead back to themselves end", () => {
  const files = {
    "a.ts": 'import { url as other, Base } from "./b";\nexport const url: string = other;\nexport class Sub extends Base {}\nfetch(url);\nnew Sub().run();\n',
    "b.ts": 'import { url as other, Sub } from "./a";\nexport const url: string = other;\nexport class Base extends Sub {}\n',
  };
  quickly(() => scanned(files, REFUND));
  quickly(() => scanned(files, DELETE, { sdk: SDK }));
});

test("a client that is only sometimes the changed one is reported, and never exact", () => {
  const bodies = [
    "let c: any = new Store(); flag && (c = new Acme()); c.files.delete(id);",
    "let c: any = new Acme(); flag && (c = new Store()); c.files.delete(id);",
    "const c: any = flag ? new Store() : new Acme(); c.files.delete(id);",
  ];
  for (const body of bodies) {
    const text = `import Acme from "acme";\nimport Store from "other";\nexport function f(flag: boolean, id: string) {\n  ${body}\n}\n`;
    const { sites } = scanned({ "a.ts": text }, DELETE, { sdk: SDK });
    assert.deepEqual(sites.map((site) => [site.line, site.confidence]), [[4, "probable"]], body);
  }
});

test("a URL that is only sometimes the changed one is reported, and never exact", () => {
  const text = `export async function f(flag: boolean) {\n  let url = "https://other.example/x";\n  if (flag) url = "${API}/payments/1/refund";\n  const r = await fetch(url);\n  return (await r.json()).fee;\n}\n`;
  const { sites } = scanned({ "a.ts": text }, REFUND);
  assert.ok(sites.length > 0);
  assert.ok(sites.every((site) => site.confidence !== "exact"));
});
