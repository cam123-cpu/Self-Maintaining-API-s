// A stand-in for the SDK. Like the real old version it finds the options in second or third place.
import assert from "node:assert/strict";

const isOptions = (value) => value !== undefined && "stripeAccount" in value;

function retrieve(total) {
  return async (id, second, third) => {
    assert.ok(!(isOptions(second) && third !== undefined), "options in two places");
    const [params, options] = isOptions(second) ? [undefined, second] : [second, third];
    return { id: options ? `${options.stripeAccount}/${id}` : id, total, expand: params?.expand };
  };
}

export default class Stripe {
  customers = { retrieve: retrieve(0) };
  invoices = { retrieve: retrieve(900) };
}
