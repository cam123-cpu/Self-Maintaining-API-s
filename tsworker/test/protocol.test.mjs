import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { FileText } from "../lib/text.mjs";
import { API, entry, fix, headerPin, httpChange, moveField, rename, renameField, request, run, sdk, sha, siteId, symbolChange } from "./helpers.mjs";

const WORKER = fileURLToPath(new URL("../worker.mjs", import.meta.url));

function spawn(input) {
  const done = spawnSync(process.execPath, ["--max-old-space-size=1536", WORKER], { input, encoding: "utf8" });
  assert.equal(done.status, 0, done.stderr);
  assert.equal(done.stdout.trimEnd().split("\n").length, 1);
  return JSON.parse(done.stdout);
}

const FEE = httpChange("response.field_renamed_or_moved", "GET", "/payments/{id}", "/fee", moveField(["fee"], ["charge"]));
const SOURCE = httpChange("request.field_renamed", "POST", "/payments", "/source", renameField("source", "payment_method"));

test("the process answers one request", () => {
  assert.deepEqual(spawn(JSON.stringify(request("scan", {}, []))), { protocol: 1, ok: true, op: "scan", result: { sites: [], skipped: [], pins: [] } });
  const cut = JSON.stringify(request("scan", { "a.ts": "1" }, [])).slice(0, -20);
  assert.deepEqual([spawn(cut).error.code, spawn(cut).op], ["bad_request", null]);
  const wrong = request("scan", { "a.ts": "1" }, []);
  wrong.files[0].sha256 = sha("2");
  assert.deepEqual(spawn(JSON.stringify(wrong)), { protocol: 1, ok: false, op: "scan", error: { code: "bad_request", message: "files[0]: hash mismatch" } });
});

test("bad requests", () => {
  const good = request("scan", { "a.ts": "1" }, []);
  const cases = [
    [{ ...good, protocol: 2 }, "unsupported_protocol"],
    [{ ...good, op: "delete" }, "bad_request"],
    [{ ...good, extra: 1 }, "bad_request"],
    [{ ...good, sdk: undefined }, "bad_request"],
    [{ ...good, files: [entry("../a.ts", "1")] }, "bad_request"],
    [{ ...good, files: [entry("a.txt", "1")] }, "bad_request"],
    [{ ...good, files: [entry("a.ts", "1"), entry("a.ts", "2")] }, "bad_request"],
    [{ ...good, sdk: { package: "../x", version: "1", files: [] } }, "bad_request"],
  ];
  for (const [value, code] of cases) assert.throws(() => run(value), (error) => error.code === code, JSON.stringify(value).slice(0, 200));
});

test("the codemod refuses sites that are not exact or have no transform", () => {
  const files = { "a.ts": "a.del()" };
  const site = { id: siteId(1), change_id: SOURCE.id, path: "a.ts", start_byte: 0, end_byte: 7, confidence: "probable", window: { start_byte: 0, end_byte: 7 }, import_spans: [] };
  assert.throws(() => run(request("codemod", files, [SOURCE], { sites: [site] })), { code: "bad_request" });
  const plain = { ...SOURCE, transform: null };
  assert.throws(() => run(request("codemod", files, [plain], { sites: [{ ...site, confidence: "exact" }] })), { code: "bad_request" });
});

test("byte offsets", () => {
  const plain = new FileText(Buffer.from("é = a.del()"));
  assert.equal(plain.toByte(6), 7);
  assert.equal(new FileText(Buffer.from("\ufeffé = a.del()")).toByte(6), 10);
  const emoji = new FileText(Buffer.from("😀x"));
  assert.deepEqual([emoji.toByte(0), emoji.toByte(2), emoji.toByte(3)], [0, 4, 5]);
  assert.throws(() => emoji.toByte(1));
  assert.equal(emoji.toOffset(4), 2);
  assert.throws(() => new FileText(Buffer.from([0xff, 0xfe])));
});

test("files that cannot be read are listed and the others are analysed", () => {
  const code = `export const f = async (id: string) => (await (await fetch(\`${API}/payments/\${id}\`)).json()).fee;\n`;
  const files = { "a.ts": code, "bad.ts": "const = ;\n", "raw.ts": Buffer.from([0x61, 0xff]) };
  const { sites, skipped } = run(request("scan", files, [FEE]));
  assert.deepEqual(sites.map((site) => site.path), ["a.ts"]);
  assert.deepEqual(skipped.map((item) => [item.path, item.code]).sort(), [["bad.ts", "parse_error"], ["raw.ts", "not_utf8"]]);
});

test("only the bytes of the edits change, for BOM, CRLF and non-ASCII text", () => {
  const code = `// é 😀 naïve\nexport async function f(id: string, source: string) {\n\tconst text = "日本 😀";  \n\tawait fetch(\`${API}/payments\`, { method: "POST", body: JSON.stringify({ text, source }) });\n\treturn (await (await fetch(\`${API}/payments/\${id}\`)).json()).fee; // 😀\n}`;
  for (const bom of ["", "\ufeff"]) {
    for (const ending of ["\n", "\r\n"]) {
      const before = bom + code.replaceAll("\n", ending);
      const { text, codes } = fix({ "a.ts": before }, [FEE, SOURCE]);
      assert.deepEqual(codes, ["edited", "edited"]);
      assert.equal(text["a.ts"], before.replace("{ text, source }", "{ text, payment_method: source }").replace(").fee", ").charge"));
    }
  }
});

test("tsconfig paths are used, and nothing else in the file is", () => {
  const config = '{\n  // comment\n  "extends": "./missing.json",\n  "compilerOptions": { "baseUrl": ".", "paths": { "@/*": ["src/*"] }, "plugins": [{ "name": "x" }] },\n}';
  const files = {
    "tsconfig.json": config,
    "src/base.ts": `export const API = "${API}";\n`,
    "app/a.ts": 'import { API } from "@/base";\nexport const f = async () => (await (await fetch(`${API}/payments/1`)).json()).fee;\n',
    "app/b.ts": 'import { API } from "src/base";\nexport const f = async () => (await (await fetch(`${API}/payments/1`)).json()).fee;\n',
  };
  const { sites } = run(request("scan", files, [FEE], { tsconfig_path: "tsconfig.json" }));
  assert.deepEqual(sites.map((site) => [site.path, site.confidence]), [["app/a.ts", "exact"], ["app/b.ts", "exact"]]);
});

test("contract: SDK symbols and arguments", () => {
  const change = symbolChange("acme", "Files.del", ["acme:Client().files.del"], rename("delete"));
  const next = { sdk: sdk("acme", { "index.d.ts": "export declare class Client { files: Files }\nexport declare class Files { delete(id: string): void }\n" }) };
  const cases = [
    ['c.files.delete("a")', "delete", "passed"],
    ["c.files.delete(1)", "delete", "failed"],
    ['c.files.del("a")', "del", "failed"],
    ["c.files.delete(...ids)", "delete", "inconclusive"],
    ["c.files.delete(any)", "delete", "inconclusive"],
    ['any.files.delete("a")', "delete", "inconclusive"],
  ];
  const files = {};
  const sites = cases.map(([code, name], index) => {
    const text = `import { Client } from "acme";\nexport const f = (c: Client, any: any, ids: [string]) => ${code};\n`;
    files[`c${index}.ts`] = text;
    const start = text.indexOf(`.${name}(`) + 1;
    return { id: siteId(index), change_id: change.id, path: `c${index}.ts`, start_byte: start, end_byte: start + name.length };
  });
  const { results } = run(request("contract", files, [change], { ...next, sites }));
  assert.deepEqual(results.map((item) => item.sdk.status), cases.map((item) => item[2]));
  const without = run(request("contract", files, [change], { sites: sites.slice(0, 1) }));
  assert.equal(without.results[0].sdk.status, "inconclusive");
});

test("contract: HTTP facts", () => {
  const pin = headerPin("AcmePay-Version", "a", "b");
  const text = `const H = { "AcmePay-Version": "b" };\nexport async function f(id: string, x: any) {\n  await fetch(\`${API}/payments?dry=1\`, { method: "POST", headers: H, body: JSON.stringify({ amount: 1, items: [{ sku: x }], ...x }) });\n  await fetch(\`${API}/payments\`, x);\n  return (await (await fetch(\`${API}/payments/\${id}\`)).json()).charges.fee;\n}\n`;
  const at = (needle, last = needle) => ({ start_byte: text.indexOf(needle), end_byte: text.indexOf(last, text.indexOf(needle)) + last.length });
  const site = (index, change, span) => ({ id: siteId(index), change_id: change.id, path: "a.ts", ...span });
  const sites = [
    site(1, SOURCE, at("fetch(", "...x }) })")),
    site(2, SOURCE, at(`fetch(\`${API}/payments\`, x)`)),
    site(3, FEE, at("(await (await", "charges.fee")),
    site(4, pin, at('"b"')),
  ];
  const [post, hidden, read, header] = run(request("contract", { "a.ts": text }, [SOURCE, FEE, pin], { sites })).results.map((item) => item.http);
  assert.equal(post.url, `${API}/payments?dry=1`);
  assert.deepEqual([post.method, post.query, post.headers], ["POST", { keys: ["dry"], complete: true }, [{ name: "AcmePay-Version", value: "b" }]]);
  assert.deepEqual(post.body, { keys: [["amount"], ["items"], ["items", "*", "sku"]], complete: false });
  assert.deepEqual([hidden.method, hidden.body], [null, null]);
  assert.deepEqual([read.method, read.url, read.response_reads], ["GET", `${API}/payments/{}`, [["charges", "fee"]]]);
  assert.deepEqual(header.headers, [{ name: "AcmePay-Version", value: "b" }]);
});

test("types: only new errors in edited files", () => {
  const before = 'import x from "nowhere";\nexport const a: number = "1";\nexport const b = x;\n';
  const after = `${before}export const c: string = 1;\n`;
  const files = { "a.ts": after, "other.ts": "export const z: string = 2;\n" };
  const result = run(request("types", files, [], { files_before: [entry("a.ts", before)] }));
  assert.deepEqual([result.status, result.errors_before, result.errors_after], ["compared", 2, 3]);
  assert.deepEqual(result.new_errors.map((item) => [item.path, item.line, item.code]), [["a.ts", 4, 2322]]);
  assert.deepEqual(result.unresolved_imports, ["nowhere"]);
});

test("types: an unresolved changed package is inconclusive", () => {
  const files = { "a.ts": 'import { a } from "acme/missing";\nexport const b = a;\n' };
  const extra = { sdk: sdk("acme", { "index.d.ts": "export {};\n" }), files_before: [entry("a.ts", files["a.ts"])] };
  assert.equal(run(request("types", files, [], extra)).status, "inconclusive");
});
