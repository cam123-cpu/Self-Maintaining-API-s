import assert from "node:assert/strict";
import { test } from "node:test";

import "./setup.mjs";

const { invoiceTotal, shopCustomer, withHistory } = await import("../src/accounts.js");
const { entry } = await import("../src/directory.js");

test("the connected account is used", async () => {
  assert.equal(await shopCustomer("cus_1", "acct_1"), "acct_1/cus_1");
  assert.equal(await invoiceTotal("in_1", "acct_1"), 900);
});

test("parameters stay parameters", async () => {
  assert.deepEqual((await withHistory("cus_1")).expand, ["subscriptions"]);
});

test("the directory is ours", () => {
  assert.equal(entry("ada"), "ada@local");
});
