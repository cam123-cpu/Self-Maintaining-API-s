import assert from "node:assert/strict";
import { test } from "node:test";

import "./setup.mjs";

const { AcmePay } = await import("acmepay");
const { Desk, undoAll } = await import("../src/desk.ts");
const { Cache, forget } = await import("../src/cache.ts");

test("undo reaches AcmePay and the log", async () => {
  const client = new AcmePay();
  const desk = new Desk(client);
  await desk.undo("re_1");
  assert.deepEqual([client.gone, desk.log], [["re_1"], ["undo re_1"]]);
});

test("status keeps the two IDs apart", async () => {
  assert.equal(await new Desk(new AcmePay()).status("pay_1", "re_1"), "done for pay_1");
});

test("undo several", async () => {
  const client = new AcmePay();
  assert.equal(await undoAll(client, ["re_1", "re_2"]), 2);
  assert.deepEqual(client.gone, ["re_1", "re_2"]);
});

test("the cache is ours", () => {
  const cache = new Cache();
  cache.put("a", "1");
  assert.equal(forget(cache, "a"), true);
});
