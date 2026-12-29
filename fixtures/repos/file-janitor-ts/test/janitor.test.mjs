import assert from "node:assert/strict";
import { test } from "node:test";

import "./setup.mjs";

const { default: OpenAI } = await import("openai");
const { detach, isReady, sweep } = await import("../src/janitor.ts");
const { tidy } = await import("../src/local.ts");

test("sweep reports what is gone", async () => {
  assert.deepEqual(await sweep(new OpenAI(), ["file_1", "file_locked"]), ["file_1"]);
});

test("the two IDs are not swapped", async () => {
  const client = new OpenAI();
  assert.equal(await isReady(client, "vs_1", "file_1"), true);
  await detach(client, "vs_1", "file_1");
  assert.deepEqual(client.detached, [{ file: "file_1", store: "vs_1" }]);
});

test("the shelf is ours", () => {
  assert.deepEqual(tidy("a"), ["removed a", "übrig/a"]);
});
