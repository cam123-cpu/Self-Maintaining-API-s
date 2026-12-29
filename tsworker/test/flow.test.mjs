import assert from "node:assert/strict";
import { test } from "node:test";
import { API, fix, fixEach, headerPin, httpChange, moveField, renameField, request, run, textsAt } from "./helpers.mjs";

const SOURCE = httpChange("request.field_renamed", "POST", "/payments", "/source", renameField("source", "payment_method"));
const STATUS = httpChange("response.field_renamed_or_moved", "GET", "/payments/{id}", "/status", moveField(["status"], ["state"]));
const ROWS = httpChange("response.field_removed", "GET", "/payments", "/*/status", moveField(["status"], ["state"], ["*"]));
const PIN = headerPin("AcmePay-Version", "2026-01-15", "2026-10-01");
const LOAD = `const API = "${API}";\nconst load = async (id: string): Promise<any> => (await fetch(\`\${API}/payments/\${id}\`)).json();\n`;

const scanned = (files, change) => run(request("scan", files, [change])).sites;
const kinds = (text, change, path = "a.ts") => scanned({ [path]: text }, change).map((site) => site.confidence);

test("a response that is changed or tested anywhere is not edited", () => {
  const axios = {
    "api.js": `import axios from "axios";\nexport async function getPayment(id) {\n  const { data } = await axios.get(\`${API}/payments/\${id}\`);\n  data.status = data.status ?? "unknown";\n  return data;\n}\n`,
    "app.js": 'import { getPayment } from "./api.js";\nexport const show = async (id) => (await getPayment(id)).status;\n',
  };
  const shared = scanned(axios, STATUS);
  assert.equal(shared.length, 3);
  assert.deepEqual([...new Set(shared.map((site) => site.confidence))], ["probable"]);

  const uses = [
    ["const norm = (p: any) => { p.status = 1; };", "norm(p);"],
    ["", "unknown(p);"],
    ["", 'if (Object.hasOwn(p, "status")) return 0;'],
    ["", 'if (p.hasOwnProperty("status")) return 0;'],
    ["", 'if (Reflect.has(p, "status")) return 0;'],
    ["", 'if (Object.keys(p).includes("status")) return 0;'],
    ["", "for (const key in p) unknown(key);"],
    ["", "Object.assign(p, { a: 1 });"],
  ];
  for (const [before, use] of uses) {
    const text = `${LOAD}declare const unknown: any;\n${before}\nexport async function f(id: string) {\n  const p = await (await fetch(\`\${API}/payments/\${id}\`)).json();\n  ${use}\n  return p.status;\n}\n`;
    const { sites, text: after } = fix({ "a.ts": text }, [STATUS]);
    const read = sites.find((site) => textsAt({ "a.ts": text }, [site])[0] === "p.status" && site.line > 6);
    assert.equal(read.confidence, "probable", use);
    assert.equal(after["a.ts"], text, use);
  }
});

test("harmless uses of a response leave it exact", () => {
  for (const use of ["console.log(p);", "const own = p.id; log(own);", "show(p);", "p.seen = true;", "JSON.stringify(p);"]) {
    const text = `const log = (x: any) => console.log(x);\nconst show = (x: any) => console.log(x.id);\nexport async function f(id: string) {\n  const p = await (await fetch(\`${API}/payments/\${id}\`)).json();\n  ${use}\n  return p.status;\n}\n`;
    const [result] = fixEach([text], [STATUS]);
    assert.deepEqual(result.codes, ["edited"], use);
    assert.equal(result.text, text.replace("p.status", "p.state"));
  }
});

test("the old field name as a string in the same function stops the edit", () => {
  const text = (use) => `export async function f(id: string) {\n  const p = await (await fetch(\`${API}/payments/\${id}\`)).json();\n  ${use}\n  return p.status;\n}\n`;
  const [named, other] = fixEach([text('const need = ["status"]; if (need.length) return 0;'), text('const q: any = { "status": 1 }; console.log(q["status"]);')], [STATUS]);
  assert.deepEqual([named.codes, other.codes], [["conditions_not_met"], ["edited"]]);
});

test("a function that declares its result keeps its type", () => {
  const read = (type) => `interface Payment { status: string }\nasync function get(id: string)${type} {\n  const r = await fetch(\`${API}/payments/\${id}\`);\n  return r.json();\n}\nexport async function f(id: string) {\n  return (await get(id)).status;\n}\n`;
  const [typed, open, none, unknown] = fixEach([read(": Promise<Payment>"), read(": Promise<any>"), read(""), read(": Promise<Payment | null>")], [STATUS]);
  assert.deepEqual([typed.codes, open.codes, none.codes, unknown.codes], [["unsupported_syntax"], ["edited"], ["edited"], ["unsupported_syntax"]]);
});

test("elements are followed through array methods and copies", () => {
  const rows = (use) => `declare const seen: any;\nexport async function f() {\n  const rows = await (await fetch("${API}/payments")).json();\n  ${use}\n}\n`;
  const cases = [
    "return rows.reduce((sum: number, p: any) => sum + p.status, 0);",
    "return rows.reduce((sum, p) => sum + p.status, 0);",
    "return [...rows].map((p) => p.status);",
    "rows.sort((x, y) => x.status - 1);",
    "return Array.from(rows).map((p) => p.status);",
    "return structuredClone(rows)[0].status;",
  ];
  for (const use of cases) assert.deepEqual(kinds(rows(use), ROWS), ["exact"], use);
});

test("a response that leaves the code we follow is reported", () => {
  const one = (use) => `declare const unknown: any;\ndeclare class Payment { constructor(x: any); }\nexport async function f(id: string) {\n  const p = await (await fetch(\`${API}/payments/\${id}\`)).json();\n  ${use}\n}\n`;
  const cases = [
    ["return { ...p, seen: true }.status;", ["probable"]],
    ["return { ...p, status: 1 }.status;", []],
    ["const { id: _, ...rest } = p; return rest.status;", ["probable"]],
    ["new Payment(p);", ["possible"]],
    ["unknown(p);", ["possible"]],
    ["unknown.p = p;", ["possible"]],
    ["return p;", ["possible"]],
    ["console.log(p);", []],
  ];
  for (const [use, expected] of cases) assert.deepEqual(kinds(one(use), STATUS), expected, use);
  const list = (use) => `const format = (p: any) => p.id;\nexport async function f() {\n  const rows = await (await fetch("${API}/payments")).json();\n  rows.map(format);\n}\n${use}`;
  assert.deepEqual(kinds(list(""), ROWS), ["possible"]);
});

test("every form of a request is reported", () => {
  const cases = [
    ["fetch(`${API}/payments`, { method: 'POST', ...opts });", ["probable"]],
    ["axios.post(`${API}/payments`, ...rest);", ["probable"]],
    ["axios.post(...rest);", ["possible"]],
    ["send(`${API}/payments`, { source });", ["possible"]],
    ["fetch(new Request(`${API}/payments`, { method: 'POST', body: JSON.stringify({ source }) }));", ["exact"]],
    ["queue.add(new Request(`${API}/payments`, { method: 'POST', body: JSON.stringify({ source }) }));", ["probable"]],
    ["ky.post(`${API}/payments`, { json: { source } });", ["probable"]],
    ["got(`${API}/payments`, { method: 'POST', json: { source } });", ["probable"]],
    ["let url = API; url += '/payments'; axios.post(url, { source });", ["probable"]],
    ["axios.post(`${API}/payments${qs}`, { source });", ["probable"]],
    ["axios.post(`${API}/${path}`, { source });", ["possible"]],
    ["axios.post(`${API}${path}`, { source });", ["possible"]],
    ["api.request('POST', 'payments', { source });", ["possible"]],
    ["http.post('/payments', { source });", ["possible"]],
  ];
  const others = [
    "ky.post(`${API}/payments`, { json: { amount: 1 } });",
    "ky.get(`${API}/payments`);",
    "fetch(`${API}/refunds`, { method: 'POST', ...opts });",
    "console.log(`${API}/payments`);",
    "new URL(`${API}/payments`);",
    "axios.post(`${API}/refunds/${path}`, { source });",
    "axios.post(given, { amount: 1 });",
    "nock(`${API}/payments`);",
  ];
  const text = (use) => `import axios, { AxiosInstance } from "axios";\nimport got from "got";\nimport ky from "ky";\nimport nock from "nock";\nconst API = "${API}";\ndeclare const opts: any, rest: any[], send: any, queue: any, qs: string, path: string, given: any, api: any;\nexport async function f(source: string, http: AxiosInstance) {\n  ${use}\n}\n`;
  const files = Object.fromEntries([...cases.map(([use]) => use), ...others].map((use, index) => [`case_${index}.ts`, text(use)]));
  const sites = scanned(files, SOURCE);
  const of = (index) => sites.filter((site) => site.path === `case_${index}.ts`).map((site) => site.confidence);
  for (const [index, [use, expected]] of cases.entries()) assert.deepEqual(of(index), expected, use);
  for (const [index, use] of others.entries()) assert.deepEqual(of(cases.length + index), [], use);
});

test("the callers of a wrapper give the path", () => {
  const text = `const API = "${API}";\nconst send = (path: string, body: object) => fetch(\`\${API}/\${path}\`, { method: "POST", body: JSON.stringify(body) });\nexport const go = (given: string) => {\n  send("payments", { source: 1 });\n  send("refunds", { source: 1 });\n  send("payments", { amount: 1 });\n};\n`;
  assert.deepEqual(scanned({ "a.ts": text }, SOURCE).map((site) => [site.line, site.confidence]), [[4, "probable"]]);
  const hidden = text.replace('send("refunds", { source: 1 })', "send(given, { source: 1 })");
  assert.deepEqual(scanned({ "a.ts": hidden }, SOURCE).map((site) => [site.line, site.confidence]), [[2, "possible"], [4, "probable"]]);
});

test("a version header that other hosts get too is not moved", () => {
  const code = (before, use) => `const API = "${API}";\n${before}\nexport const a = () => fetch(\`\${API}/payments\`, { headers: H });\nexport const b = (given: string) => ${use};\n`;
  const own = 'const H = { "AcmePay-Version": "2026-01-15" };';
  const cases = [
    [own, "fetch('https://other.example', { headers: H })", ["probable"]],
    [own, "fetch(given, { headers: H })", ["probable"]],
    [own, "fetch('https://other.example')", ["exact"]],
    ['const V = "2026-01-15";\nconst H = { "AcmePay-Version": V };', "fetch('https://other.example', { headers: { 'AcmePay-Version': V } })", ["probable"]],
  ];
  for (const [before, use, expected] of cases) assert.deepEqual(kinds(code(before, use), PIN), expected, use);
});

test("other ways to set the version header are reported", () => {
  const cases = [
    'headers["AcmePay-Version"] = "2026-01-15";',
    'headers.set("AcmePay-Version", "2026-01-15");',
    'client.defaults.headers.common["AcmePay-Version"] = "2026-01-15";',
    'const h = new Map([["AcmePay-Version", "2026-01-15"]]);',
  ];
  for (const use of cases) {
    const reply = run(request("scan", { "a.ts": `declare const headers: any, client: any;\n${use}\n` }, [PIN]));
    assert.deepEqual(reply.sites.map((site) => site.confidence), ["probable"], use);
    assert.equal(reply.pins.length, 1, use);
  }
  assert.deepEqual(kinds('declare const r: any;\nr.headers.get("AcmePay-Version", "2026-01-15");\n', PIN), []);
});
