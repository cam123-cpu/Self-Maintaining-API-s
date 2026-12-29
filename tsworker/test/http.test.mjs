import assert from "node:assert/strict";
import { test } from "node:test";
import { API, fix, fixEach, headerPin, httpChange, isExactOrDisturbed, moveField, optionPin, renameField, request, run, sdk, textsAt } from "./helpers.mjs";

const SOURCE = httpChange("request.field_renamed", "POST", "/payments", "/source", renameField("source", "payment_method"));
const FEE = httpChange("response.field_renamed_or_moved", "GET", "/payments/{id}", "/fee", moveField(["fee"], ["charges", "fee"]));
const STATE = httpChange("response.field_renamed_or_moved", "GET", "/refunds/{id}", "/state", moveField(["state"], ["status"]));
const PIN = headerPin("AcmePay-Version", "2026-01-15", "2026-10-01");
const HEAD = `const API = "${API}";\nconst HEADERS = { "AcmePay-Version": "2026-01-15" };\n`;

test("fetch: request field, response field and pin", () => {
  const files = {
    "shop.ts": `${HEAD}
export async function charge(token: string, amount: number) {
  const response = await fetch(\`\${API}/payments\`, {
    method: "POST",
    headers: HEADERS,
    body: JSON.stringify({ amount, source: token }),
  });
  return (await response.json()).id;
}
export async function fee(paymentId: string) {
  const payment = await (await fetch(\`\${API}/payments/\${paymentId}\`, { headers: HEADERS })).json();
  return payment.fee;
}
`,
  };
  const { sites, codes, text } = fix(files, [SOURCE, FEE, PIN]);
  assert.deepEqual(codes, ["edited", "edited", "edited"]);
  assert.deepEqual(sites.map((site) => site.target), ["Header AcmePay-Version", `POST ${API}/payments`, `GET ${API}/payments/{}`]);
  assert.equal(textsAt(files, sites)[2], "payment.fee");
  const expected = files["shop.ts"].replace("source: token", "payment_method: token").replace("payment.fee", "payment.charges.fee").replace("2026-01-15", "2026-10-01");
  assert.equal(text["shop.ts"], expected);
  // A second run finds nothing to do.
  assert.deepEqual(run(request("scan", text, [SOURCE, FEE, PIN])).sites, []);
});

test("axios: instances, request configs, destructured data and list callbacks", () => {
  const LIST = httpChange("response.field_renamed_or_moved", "GET", "/payments", "/data/*/fee", moveField(["fee"], ["charge"], ["data", "*"]));
  const files = {
    "a.js": `const axios = require("axios");
const api = axios.create({ baseURL: "${API}/", headers: { "acmepay-version": "2026-01-15" } });
async function run(source, id) {
  await api.post("/payments", { source });
  await axios({ method: "post", url: "${API}/payments", data: { 'source': source } });
  const { data } = await api.get(\`payments/\${id}\`);
  const list = await api.get("/payments");
  list.data.data.forEach((item) => console.log(item.fee));
  return data["fee"];
}
module.exports = { run };
`,
  };
  const { codes, text } = fix(files, [SOURCE, FEE, LIST, PIN]);
  assert.deepEqual(codes, Array(5).fill("edited"));
  assert.match(text["a.js"], /"acmepay-version": "2026-10-01"/);
  assert.match(text["a.js"], /\{ payment_method: source \}/);
  assert.match(text["a.js"], /\{ 'payment_method': source \}/);
  assert.match(text["a.js"], /console\.log\(item\.charge\)/);
  assert.match(text["a.js"], /return data\["charges"\]\["fee"\]/);
});

test("constants from another file, promise callbacks and URL helpers are followed", () => {
  const files = {
    "config.ts": `export const config = { base: "${API}" };\n`,
    "a.ts": 'import { config } from "./config";\nconst url = (path: string) => `${config.base}${path}`;\nexport const state = (id: string) =>\n  fetch(url(`/refunds/${id}`))\n    .then((r) => r.json())\n    .then((refund) => refund.state);\n',
  };
  const { sites, codes, text } = fix(files, [STATE]);
  assert.deepEqual([sites.length, codes], [1, ["edited"]]);
  assert.equal(text["a.ts"], files["a.ts"].replace("refund.state", "refund.status"));
});

test("look-alikes and migrated code are not sites", () => {
  const files = {
    "a.ts": `${HEAD.replace("2026-01-15", "2026-10-01")}
const fetchOther = (fetch: (url: string) => Promise<any>) => fetch(\`\${API}/refunds/1\`).then((r) => r.state);
export async function run(id: string, row: { fee: number }) {
  await fetch("https://api.other.example/v1/payments", { method: "POST", body: JSON.stringify({ source: 1 }) });
  await fetch(\`\${API}/payments\`, { method: "GET" });
  await fetch(\`\${API}/payments/\${id}/refunds\`);
  await fetch(\`\${API}/payments\`, { method: "POST", headers: HEADERS, body: JSON.stringify({ payment_method: 1 }) });
  const payment = await (await fetch(\`\${API}/payments/\${id}\`)).json();
  return [payment.charges.fee, row.fee, payment.nested.fee, fetchOther];
}
`,
  };
  const { sites } = run(request("scan", files, [SOURCE, FEE, STATE, PIN]));
  // A function that is not followed gets a URL of the API. That is a hint, and never more.
  assert.deepEqual(sites.map((site) => [site.line, site.confidence]), [[4, "possible"]]);
});

test("request field abstentions", () => {
  const post = (body, before = "") => `${HEAD}export async function f(source: string, more: any) {\n  ${before}\n  await fetch(\`\${API}/payments\`, { method: "POST", body: ${body} });\n}\n`;
  const cases = [
    ["JSON.stringify({ source, ...more })", "", "dynamic_arguments"],
    ["JSON.stringify({ source, payment_method: 1 })", "", "name_conflict"],
    ["JSON.stringify(body)", "const body = { source }; body.source = more;", "conditions_not_met"],
    ["JSON.stringify(body)", "const body = { source }; more(body);", "conditions_not_met"],
    ["JSON.stringify(body)", "const body: { source: string } = { source };", "unsupported_syntax"],
    ["JSON.stringify({ source } as object)", "", "unsupported_syntax"],
    ["JSON.stringify(body)", "const body = { source }; console.log(body.source);", "conditions_not_met"],
    ["JSON.stringify(body)", "const body = { amount: 1, source }; more(body.amount);", "edited"],
  ];
  for (const [index, result] of fixEach(cases.map(([body, before]) => post(body, before)), [SOURCE]).entries()) {
    const [body, before, expected] = cases[index];
    assert.deepEqual(result.codes, [expected], `${before} ${body}`);
    if (expected !== "edited") assert.equal(result.text, result.before);
  }
  const hidden = run(request("scan", { "a.ts": post("JSON.stringify(more)") }, [SOURCE])).sites;
  assert.deepEqual(hidden.map((site) => site.confidence), ["probable"]);
});

test("a list wrap needs a value that is not empty or a list", () => {
  const change = httpChange("request.field_removed", "POST", "/repos/{owner}/{repo}/issues", "/assignee", renameField("assignee", "assignees", "list"));
  const code = (value) => `export const f = (o: string, login: string, x: any) =>\n  fetch(\`${API}/repos/\${o}/r/issues\`, { method: "POST", body: JSON.stringify({ assignee: ${value} }) });\n`;
  const [good, ...bad] = fixEach(["login", "login ?? null", "[login]", "x?.login"].map(code), [change]);
  assert.match(good.text, /assignees: \[login\]/);
  assert.deepEqual(bad.map((item) => item.codes), Array(3).fill(["ambiguous_value"]));
});

test("response field abstentions", () => {
  const get = (use) => `interface P { fee: number }\nexport async function f(id: string, key: string) {\n  const p = await (await fetch(\`${API}/payments/\${id}\`)).json();\n  ${use}\n}\n`;
  const cases = [
    ["return p?.fee;", ["ambiguous_value"]],
    ["return p.fee?.amount;", ["ambiguous_value"]],
    ["const { fee } = p; return fee;", ["ambiguous_value"]],
    ["p.fee = 1; return p.fee;", ["conditions_not_met", "conditions_not_met"]],
    ['return "fee" in p ? p.fee : 0;', ["conditions_not_met", "conditions_not_met"]],
    ["delete p.fee;", ["conditions_not_met"]],
    ["p.charges = 1; return p.fee;", ["conditions_not_met"]],
    ["p[key] = 1; return p.fee;", ["conditions_not_met"]],
    ["const q = p; q.fee = 1; return p.fee;", ["conditions_not_met", "conditions_not_met"]],
    ["Object.assign(p, { fee: 1 }); return p.fee;", ["conditions_not_met"]],
    ["const out: any = {}; out.fee = p.fee;", ["edited"]],
    ["return (p as P).fee;", ["unsupported_syntax"]],
    ["return p.fee.amount;", ["edited"]],
  ];
  const results = fixEach(cases.map(([use]) => get(use)), [FEE], {}, isExactOrDisturbed);
  const scanned = fixEach(cases.map(([use]) => get(use)), [FEE]);
  for (const [index, [use, expected]] of cases.entries()) {
    assert.deepEqual(results[index].codes, expected, use);
    if (expected.includes("conditions_not_met")) assert.deepEqual(scanned[index].codes, [], use);
  }
  const reassigned = `export async function f(id: string) {\n  let p = await (await fetch(\`${API}/payments/\${id}\`)).json();\n  p = { fee: 2 };\n  return p.fee;\n}\n`;
  const weak = fixEach([get("return p[key];"), reassigned], [FEE]);
  assert.deepEqual(weak.map((item) => item.confidence), [["probable"], ["probable"]]);
  const short = (use) => get(use).replace("payments/", "refunds/");
  const [binding, optional] = fixEach([short("const { state } = p; return state;"), short("return p?.state;")], [STATE]);
  assert.match(binding.text, /\{ status: state \}/);
  assert.match(optional.text, /p\?\.status/);
});

test("what cannot be followed is reported, never exact", () => {
  const files = {
    "a.ts": `export async function load(id: string) {\n  return (await fetch(\`${API}/payments/\${id}\`)).json();\n}\nexport const total = (payment: any) => payment.fee;\nexport function viaWrapper(api: any) {\n  return api.send("POST", "/payments", {});\n}\nexport const unknownHost = (host: string) => fetch(\`\${host}/v1/payments\`, { method: "POST", body: JSON.stringify({ source: 1 }) });\n`,
  };
  const { sites } = run(request("scan", files, [SOURCE, FEE]));
  assert.deepEqual(sites.map((site) => [site.line, site.confidence]), [[4, "possible"], [6, "possible"], [8, "possible"]]);
});

test("very deep code is skipped and the other files are still read", () => {
  const good = `export const a = async () => (await (await fetch("${API}/payments/1")).json()).fee;\n`;
  const deep = (text) => `${good}const z = ${text};\n`;
  const files = {
    "a.ts": good,
    "b.ts": deep("(".repeat(5000) + "1" + ")".repeat(5000)),
    "c.ts": deep("1+".repeat(20000) + "1"),
    "limit.ts": deep("1+".repeat(480) + "1"),
  };
  const { sites, skipped } = run(request("scan", files, [FEE]));
  assert.deepEqual(sites.map((site) => [site.path, site.confidence]), [["a.ts", "exact"], ["limit.ts", "exact"]]);
  assert.deepEqual(skipped.map((item) => [item.path, item.code]), [["b.ts", "parse_error"], ["c.ts", "parse_error"]]);
});

test("a serializer that is not plain JSON.stringify is not edited", () => {
  const post = (body, before = "") => `${before}export const go = () => fetch("${API}/payments", { method: "POST", body: ${body} });\n`;
  const results = fixEach([post('JSON.stringify({ source: 1 }, ["source"])'), post("JSON.stringify({ source: 1 })", "const JSON = { stringify: String };\n"), post("JSON.stringify({ source: 1 }, null, 2)")], [SOURCE]);
  assert.deepEqual(results.map((item) => [item.confidence, item.codes]), [[["probable"], []], [["exact"], ["conditions_not_met"]], [["exact"], ["edited"]]]);
});

test("version pins", () => {
  const send = "export const go = () => fetch(`${API}/payments`, { headers: H });\n";
  const code = (text) => `const API = "${API}";\n${text}\n${send}`;
  const [constant, shared, exported, environment, unsent, other] = fixEach(
    [
      code('const V = "2026-01-15";\nconst H = { "AcmePay-Version": V };'),
      code('const V = "2026-01-15";\nconsole.log(V);\nconst H = { "AcmePay-Version": V };'),
      code('export const V = "2026-01-15";\nconst H = { "AcmePay-Version": V };'),
      code('const H = { "AcmePay-Version": process.env.V ?? "2026-01-15" };'),
      'export const H = { "AcmePay-Version": "2026-01-15" };\n',
      code('const H = { "AcmePay-Version": "2020-01-01" };'),
    ],
    [PIN],
  );
  assert.deepEqual(constant.codes, ["edited"]);
  assert.match(constant.text, /const V = "2026-10-01"/);
  assert.deepEqual([shared.codes, exported.codes], [["ambiguous_value"], ["ambiguous_value"]]);
  assert.deepEqual([environment.confidence, unsent.confidence, other.confidence], [["probable"], ["probable"], []]);
  const { pins } = run(request("scan", { "a.ts": 'export const H = { "AcmePay-Version": "2020-01-01" };\n' }, [PIN]));
  assert.deepEqual(pins, [{ path: "a.ts", line: 1, source: "http_header", value: "2020-01-01" }]);
});

test("client option pins need the SDK's constructor", () => {
  const change = optionPin(["acme:Client", "acme:default"], "apiVersion", "1", "2");
  const extra = { sdk: sdk("acme", { "index.d.ts": "export declare class Client { constructor(options: { apiVersion?: string }); }\nexport default Client;\n" }) };
  const files = { "a.ts": 'import Client from "acme";\nnew Client({ apiVersion: \'1\' });\nclass Mine { constructor(o: object) {} }\nnew Mine({ apiVersion: "1" });\n' };
  const { codes, text } = fix(files, [change], extra);
  assert.deepEqual(codes, ["edited"]);
  assert.equal(text["a.ts"], files["a.ts"].replace("'1'", "'2'"));
});

test("parameters and map values, as the detector names them", () => {
  const LIMIT = httpChange("request.field_removed", "GET", "/payments", "query:limit");
  const TEAM = httpChange("request.field_removed", "GET", "/payments", "header:x-team");
  const PAGE = httpChange("request.field_required", "GET", "/payments", "query:page");
  const RATE = httpChange("response.field_removed", "GET", "/rates", "/rates/*/fee", moveField(["fee"], ["cost"], ["rates", "*"]));
  const ROW = httpChange("response.type_changed", "GET", "/list", "/data/*");
  const cases = [
    [LIMIT, "fetch(`${API}/payments?limit=3`)", ["exact"]],
    [LIMIT, "axios.get(`${API}/payments`, { params: { limit: 3 } })", ["exact"]],
    [LIMIT, "axios.get(`${API}/payments`, { params: given })", ["probable"]],
    [LIMIT, "fetch(`${API}/payments?q=3`, { headers: { limit: '3' } })", []],
    [TEAM, "fetch(`${API}/payments`, { headers: { 'X-Team': 'a' } })", ["exact"]],
    [TEAM, "fetch(`${API}/payments`, { headers: { ...BASE, q: 'a' } })", ["exact"]],
    [TEAM, "fetch(`${API}/payments`, { headers: given })", ["probable"]],
    [TEAM, "fetch(`${API}/payments`, given)", ["probable"]],
    [TEAM, "axios.create({ baseURL: API }).get('/payments')", ["probable"]],
    [TEAM, "fetch(`${API}/payments?x-team=a`, { headers: { 'X-Other': 'a' } })", []],
    [PAGE, "fetch(`${API}/payments?limit=3`)", ["exact"]],
    [PAGE, "fetch(`${API}/payments?page=3`)", []],
    [RATE, "(await (await fetch(`${API}/rates`)).json()).rates.usd.fee", ["exact"]],
    [RATE, "(await (await fetch(`${API}/rates`)).json()).rates[given].fee", ["exact"]],
    [RATE, "(await (await fetch(`${API}/rates`)).json()).rates.usd.net", []],
    [RATE, "Object.values((await (await fetch(`${API}/rates`)).json()).rates).map((rate: any) => rate.fee)", ["possible"]],
    [ROW, "(await (await fetch(`${API}/list`)).json()).data[given]", ["exact"]],
    [ROW, "(await (await fetch(`${API}/list`)).json()).data.length", []],
  ];
  for (const [change, code, expected] of cases) {
    const text = `import axios from "axios";\nconst API = "${API}";\nconst BASE = { "X-Team": "a" };\nexport const f = async (given: any) => ${code};\n`;
    const { sites } = run(request("scan", { "a.ts": text }, [change]));
    assert.deepEqual(sites.map((site) => site.confidence), expected, code);
  }
});

test("a map value and a variable index are edited like any other element", () => {
  const RATE = httpChange("response.field_removed", "GET", "/rates", "/rates/*/fee", moveField(["fee"], ["cost"], ["rates", "*"]));
  const read = (line) => `const API = "${API}";\nexport async function f(key: string) {\n  const page = await (await fetch(\`\${API}/rates\`)).json();\n  ${line}\n}\n`;
  const [edited, written] = fixEach([read("return page.rates[key].fee;"), read("page.rates.usd.fee = 1; return page.rates[key].fee;")], [RATE], {}, isExactOrDisturbed);
  assert.deepEqual([edited.codes, edited.text], [["edited"], read("return page.rates[key].cost;")]);
  assert.deepEqual([written.codes, written.text], [["conditions_not_met", "conditions_not_met"], written.before]);
});
