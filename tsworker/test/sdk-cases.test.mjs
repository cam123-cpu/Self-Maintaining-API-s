// The five TypeScript and JavaScript cases of docs/ARCHITECTURE.md section 11, with small fake SDKs.
import assert from "node:assert/strict";
import { test } from "node:test";
import { fix, rename, request, run, sdk, symbolChange, textsAt } from "./helpers.mjs";

const OPENAI = sdk("openai", {
  "index.d.ts": 'import { Files } from "./resources/files";\nimport { VectorStores } from "./resources/vector-stores";\nexport declare class OpenAI {\n  constructor(options?: { apiKey?: string });\n  files: Files;\n  vectorStores: VectorStores;\n}\nexport default OpenAI;\n',
  "resources/files.d.ts": "export declare class Files {\n  del(id: string): Promise<{ id: string }>;\n  retrieve(id: string): Promise<{ id: string }>;\n}\n",
  "resources/vector-stores/index.d.ts": 'import { Files } from "./files";\nexport declare class VectorStores {\n  files: Files;\n  del(id: string): Promise<void>;\n  retrieve(id: string): Promise<{ id: string }>;\n}\n',
  "resources/vector-stores/files.d.ts": "export declare class Files {\n  retrieve(storeId: string, fileId: string, options?: { timeout?: number }): Promise<void>;\n  retrieve(fileId: string, params: { vector_store_id: string }): Promise<void>;\n}\n",
});
const DEL = symbolChange("openai/resources/files", "Files.del", ["openai:OpenAI().files.del", "openai:default().files.del"], rename("delete"));
const PATHS = symbolChange("openai/resources/vector-stores/files", "Files.retrieve", ["openai:OpenAI().vectorStores.files.retrieve", "openai:default().vectorStores.files.retrieve"], {
  type: "rewrite_args",
  old_args: [
    { ref: "store", position: 0, keyword: null, required: true, value: "string", object_keys: [] },
    { ref: "file", position: 1, keyword: null, required: true, value: "string", object_keys: [] },
  ],
  new_args: [{ type: "pass", ref: "file", keyword: null }, { type: "object", entries: [{ key: "vector_store_id", ref: "store" }] }],
  keep_keywords: [],
});

test("openai-node-v5-del", () => {
  const files = {
    "a.ts": 'import OpenAI from "openai";\nconst client = new OpenAI();\nexport async function clean(id: string) {\n  await client.files.del(id);\n}\n',
    "b.ts": 'import { OpenAI as Api } from "openai";\nexport class Store {\n  constructor(private readonly api: Api) {}\n  drop(id: string) {\n    const { files } = this.api;\n    return files.del(id);\n  }\n}\n',
    "c.ts": 'import OpenAI from "openai";\nconst { del } = new OpenAI().files;\nexport const drop = (id: string) => del(id);\n',
    "negative.ts":
      'import OpenAI from "openai";\nclass Redis {\n  del(key: string) {\n    return key;\n  }\n}\nconst redis = new Redis();\nconst client = new OpenAI();\nredis.del("a");\nclient.vectorStores.del("b");\nconst del = 1;\nconst options = { del };\nconsole.log(options.del, "del");\nnew Map<string, number>().delete("del");\n',
    "migrated.ts": 'import OpenAI from "openai";\nexport const drop = (id: string) => new OpenAI().files.delete(id);\n',
  };
  const { sites, codes, text } = fix(files, [DEL], { sdk: OPENAI });
  assert.deepEqual(sites.map((site) => [site.path, site.confidence]), [["a.ts", "exact"], ["b.ts", "exact"], ["c.ts", "exact"]]);
  assert.deepEqual(codes, ["edited", "edited", "edited"]);
  assert.equal(text["a.ts"], files["a.ts"].replace(".del(", ".delete("));
  assert.equal(text["b.ts"], files["b.ts"].replace(".del(", ".delete("));
  assert.equal(text["c.ts"], files["c.ts"].replace("{ del }", "{ delete: del }"));
  assert.equal(text["negative.ts"], files["negative.ts"]);
  assert.equal(text["migrated.ts"], files["migrated.ts"]);
});

test("openai-node-v5-path-params", () => {
  const files = {
    "a.ts": 'import OpenAI from "openai";\nconst client = new OpenAI();\nexport const read = () => client.vectorStores.files.retrieve("vs_123", "file_456");\n',
    "b.ts": 'import OpenAI from "openai";\nexport async function read(client: OpenAI, store: { id: string }, pick: () => string) {\n  await client.vectorStores.files.retrieve(store.id, pick());\n  await client.vectorStores.files.retrieve(\n    `vs_${store.id}`,\n    store.id,\n  );\n}\n',
    "unsure.ts": 'import OpenAI from "openai";\nexport async function read(client: OpenAI, a: any, list: [string, string], pick: () => string) {\n  await client.vectorStores.files.retrieve(a, "f");\n  await client.vectorStores.files.retrieve(...list);\n  await client.vectorStores.files.retrieve(pick(), pick());\n  await client.vectorStores.files.retrieve("vs", /* the file */ "f");\n  await client.vectorStores.files.retrieve("vs", "f", { timeout: 1 });\n}\n',
    "negative.ts": 'import OpenAI from "openai";\nconst client = new OpenAI();\nclient.files.retrieve("a");\nclient.vectorStores.retrieve("a");\nconst other = { files: { retrieve: (a: string, b: string) => a + b } };\nother.files.retrieve("a", "b");\nconst local = { vectorStores: other };\nlocal.vectorStores.files.retrieve("a", "b");\nexport const text = \'client.vectorStores.files.retrieve("a", "b")\';\n',
    "migrated.ts": 'import OpenAI from "openai";\nnew OpenAI().vectorStores.files.retrieve("file_456", { vector_store_id: "vs_123" });\n',
  };
  const { sites, codes, text } = fix(files, [PATHS], { sdk: OPENAI });
  assert.match(text["a.ts"], /retrieve\("file_456", \{ vector_store_id: "vs_123" \}\)/);
  assert.match(text["b.ts"], /retrieve\(pick\(\), \{ vector_store_id: store\.id \}\)/);
  assert.match(text["b.ts"], /retrieve\(\n {4}store\.id,\n {4}\{ vector_store_id: `vs_\$\{store\.id\}` \},\n {2}\)/);
  assert.equal(text["unsure.ts"], files["unsure.ts"]);
  assert.deepEqual(codes.slice(3), ["conditions_not_met", "dynamic_arguments", "side_effects", "comment_would_be_lost", "conditions_not_met"]);
  assert.equal(sites.filter((site) => ["negative.ts", "migrated.ts"].includes(site.path)).length, 0);
});

const STRIPE = sdk("stripe", {
  "index.d.ts":
    'declare module "stripe" {\n  export class Stripe {\n    constructor(key: string, config?: { apiVersion?: string });\n    customers: Stripe.CustomersResource;\n    charges: Stripe.ChargesResource;\n  }\n  export namespace Stripe {\n    interface RequestOptions { stripeAccount?: string; idempotencyKey?: string }\n    class CustomersResource {\n      retrieve(id: string, options?: RequestOptions): Promise<string>;\n      retrieve(id: string, params?: { expand?: string[] }, options?: RequestOptions): Promise<string>;\n    }\n    class ChargesResource {\n      retrieve(id: string, options?: RequestOptions): Promise<string>;\n    }\n    namespace ErrorType { class StripeCardError { code: string } }\n    namespace errors { class StripeCardError { code: string } }\n  }\n  export default Stripe;\n}\n',
});
const OPTIONS_LAST = symbolChange("stripe", "Stripe.CustomersResource.retrieve", ["stripe:default().customers.retrieve", "stripe:Stripe().customers.retrieve"], {
  type: "rewrite_args",
  old_args: [
    { ref: "id", position: 0, keyword: null, required: true, value: "string", object_keys: [] },
    { ref: "options", position: 1, keyword: null, required: true, value: "object", object_keys: ["stripeAccount", "idempotencyKey"] },
  ],
  new_args: [{ type: "pass", ref: "id", keyword: null }, { type: "undefined" }, { type: "pass", ref: "options", keyword: null }],
  keep_keywords: [],
});

test("stripe-node-v22-options-last", () => {
  const head = 'import Stripe from "stripe";\nconst stripe = new Stripe("k");\n';
  const files = {
    "a.ts": `${head}stripe.customers.retrieve("cus_123", { stripeAccount: "acct_123" });\n`,
    "b.ts": `${head}export const read = (id: string, stripeAccount: string) => stripe.customers.retrieve(id, { stripeAccount, idempotencyKey: \`k-\${id}\` });\n`,
    "c.ts": 'import { Stripe } from "stripe";\nexport function read(api: Stripe) {\n  return api.customers.retrieve("cus_123", { stripeAccount: "acct_123" });\n}\n',
    "unsure.ts": `${head}export const read = (options: { stripeAccount: string }, key: string) => [\n  stripe.customers.retrieve("a", options),\n  stripe.customers.retrieve("a", { ...options }),\n  stripe.customers.retrieve("a", { [key]: "b" }),\n  stripe.customers.retrieve("a", { stripeAccount: "b", expand: [] } as never),\n];\n`,
    "negative.ts": `${head}stripe.customers.retrieve("a");\nstripe.customers.retrieve("a", { expand: ["b"] });\nstripe.charges.retrieve("a", { stripeAccount: "b" });\nconst own = { customers: { retrieve: (a: string, b: object) => [a, b] } };\nown.customers.retrieve("a", { stripeAccount: "b" });\nstripe.customers.retrieve("a", { expand: [] }, { stripeAccount: "b" });\n`,
    "migrated.ts": `${head}stripe.customers.retrieve("cus_123", undefined, { stripeAccount: "acct_123" });\n`,
  };
  const { sites, codes, text } = fix(files, [OPTIONS_LAST], { sdk: STRIPE });
  for (const name of ["a.ts", "b.ts", "c.ts"]) assert.equal(text[name], files[name].replace(/(retrieve\([^,]+, )\{/, "$1undefined, {"));
  assert.deepEqual(codes, ["edited", "edited", "edited", "conditions_not_met", "dynamic_arguments", "dynamic_arguments", "conditions_not_met"]);
  assert.equal(sites.filter((site) => ["negative.ts", "migrated.ts"].includes(site.path)).length, 0);
});

const ERROR_TYPE = symbolChange("stripe", "Stripe.ErrorType", ["stripe:default.ErrorType", "stripe:Stripe.ErrorType"], rename("errors"), "namespace");

test("stripe-node-v23-error-type", () => {
  const files = {
    "a.ts": 'import Stripe from "stripe";\nexport function handle(err: Stripe.ErrorType.StripeCardError) {\n  return err.code;\n}\n',
    "b.ts": 'import { Stripe as S } from "stripe";\nexport const isCard = (err: unknown) => err instanceof S.ErrorType.StripeCardError;\n',
    "c.ts": 'import type Stripe from "stripe";\nexport type Card = Array<Stripe.ErrorType.StripeCardError>;\n',
    "negative.ts": 'import Stripe from "stripe";\nnamespace Mine {\n  export namespace ErrorType {\n    export type StripeCardError = string;\n  }\n}\nexport let a: Mine.ErrorType.StripeCardError;\nexport type ErrorType = "ErrorType";\nexport const o = { ErrorType: 1 };\no.ErrorType;\nexport const s: typeof Stripe | null = null;\n',
    "migrated.ts": 'import Stripe from "stripe";\nexport let e: Stripe.errors.StripeCardError;\n',
  };
  const { sites, text } = fix(files, [ERROR_TYPE], { sdk: STRIPE });
  assert.deepEqual(textsAt(files, sites), ["ErrorType", "ErrorType", "ErrorType"]);
  for (const name of ["a.ts", "b.ts", "c.ts"]) assert.equal(text[name], files[name].replace("ErrorType", "errors"));
  assert.equal(text["negative.ts"], files["negative.ts"]);
  assert.equal(text["migrated.ts"], files["migrated.ts"]);
});

const TWILIO = sdk("twilio", {
  "index.d.ts": 'import VoiceResponse = require("./lib/twiml/VoiceResponse");\ndeclare namespace twilio {\n  namespace twiml {\n    export { VoiceResponse };\n  }\n}\ndeclare function twilio(sid: string): unknown;\nexport = twilio;\n',
  "lib/twiml/VoiceResponse.d.ts": "declare class VoiceResponse {\n  say(text: string): VoiceResponse.Say;\n}\ndeclare namespace VoiceResponse {\n  class Say {\n    ssmlEmphasis(text: string): void;\n    emphasis(text: string): void;\n  }\n}\nexport = VoiceResponse;\n",
});
const SSML = symbolChange("twilio/lib/twiml/VoiceResponse", "Say.ssmlEmphasis", ["twilio:default.twiml.VoiceResponse().say().ssmlEmphasis"], rename("emphasis"));

test("twilio-node-v4-ssml", () => {
  const files = {
    "a.js": 'const twilio = require("twilio");\nconst resp = new twilio.twiml.VoiceResponse();\nconst say = resp.say("Hello");\nsay.ssmlEmphasis("you");\n',
    "b.js": 'const { twiml } = require("twilio");\nfunction greet() {\n  new twiml.VoiceResponse().say("Hi").ssmlEmphasis("you");\n}\nmodule.exports = { greet };\n',
    "c.mjs": 'import twilio from "twilio";\nexport const greet = (r = new twilio.twiml.VoiceResponse()) => r.say("a").ssmlEmphasis("b");\n',
    "negative.js": 'const twilio = require("twilio");\nclass Say {\n  ssmlEmphasis(t) {\n    return t;\n  }\n}\nnew Say().ssmlEmphasis("a");\nconst o = { ssmlEmphasis: 1 };\nconsole.log(o.ssmlEmphasis, "ssmlEmphasis");\nnew twilio.twiml.VoiceResponse().say("ssmlEmphasis");\n',
    "migrated.js": 'const twilio = require("twilio");\nnew twilio.twiml.VoiceResponse().say("a").emphasis("b");\n',
  };
  const { sites, text } = fix(files, [SSML], { sdk: TWILIO });
  assert.deepEqual(sites.map((site) => [site.path, site.confidence, site.language]), ["a.js", "b.js", "c.mjs"].map((path) => [path, "exact", "javascript"]));
  for (const name of ["a.js", "b.js", "c.mjs"]) assert.equal(text[name], files[name].replace("ssmlEmphasis", "emphasis"));
  assert.equal(text["negative.js"], files["negative.js"]);
});

test("without type files nothing is exact", () => {
  const files = { "a.js": 'const twilio = require("twilio");\nconst say = new twilio.twiml.VoiceResponse().say("a");\nsay.ssmlEmphasis("b");\n' };
  const { sites } = run(request("scan", files, [SSML]));
  assert.deepEqual(sites.map((site) => site.confidence), ["probable"]);
});
