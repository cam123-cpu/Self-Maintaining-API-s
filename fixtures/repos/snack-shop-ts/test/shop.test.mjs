import assert from "node:assert/strict";
import { beforeEach, test } from "node:test";

import { fee, line } from "../src/orders.ts";
import { charge, createLink, feeFor } from "../src/payments.ts";

const OLD = "2026-01-15";
const FIELDS = {
  payments: { [OLD]: ["amount", "source", "payment_method"], "2026-10-01": ["amount", "payment_method"] },
  "payment-links": { [OLD]: ["amount", "expires_in"], "2026-10-01": ["amount", "expires_at"] },
};
let payments;

/** AcmePay's API in memory. It is as strict as each version of the real contract. */
async function fakeFetch(url, { method = "GET", headers, body } = {}) {
  const version = headers["AcmePay-Version"];
  const [, resource, id] = url.match(/^https:\/\/api\.acmepay\.example\/v1\/([a-z-]+)(?:\/(\d+))?$/);
  const show = (payment) => {
    const cost = payment.amount / 50;
    return { id: payment.id, charges: { fee: cost }, ...(version === OLD ? { fee: cost } : {}) };
  };
  if (method === "GET") return { json: async () => show(payments[Number(id)]) };
  const sent = JSON.parse(body);
  for (const key of Object.keys(sent)) assert.ok(FIELDS[resource][version].includes(key), `unknown field ${key}`);
  if (resource === "payment-links") return { json: async () => ({ url: `https://pay.example/${sent.amount}` }) };
  payments.push({ id: String(payments.length), amount: sent.amount, token: sent.payment_method ?? sent.source });
  return { json: async () => show(payments.at(-1)) };
}

beforeEach(() => {
  payments = [];
  globalThis.fetch = fakeFetch;
});

test("a charge sends the card", async () => {
  await charge("tok_visa", 500);
  assert.equal(payments[0].token, "tok_visa");
});

test("the fee of a payment", async () => {
  assert.equal(await feeFor(await charge("tok_visa", 500)), 10);
});

test("a payment link", async () => {
  assert.equal(await createLink(700, 60), "https://pay.example/700");
});

test("order lines have their own source and fee", () => {
  assert.equal(line("chips", 250).source, "kitchen");
  assert.equal(fee({ fee: 3 }), 3);
});
