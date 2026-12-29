import Stripe from "stripe";

export function expanded(stripe: Stripe, id: string) {
  return stripe.customers.retrieve(id, { expand: ["subscriptions"] });
}

export function plain(stripe: Stripe, id: string) {
  return stripe.customers.retrieve(id);
}

class Directory {
  readonly customers = { retrieve: (id: string, options: object) => ({ id, options }) };
}

const directory = new Directory();

export const local = directory.customers.retrieve("cus_1", { stripeAccount: "acct_1" });

export const help = "stripe.customers.retrieve(id, { stripeAccount: account })";

export const settings = { stripeAccount: "acct_1" };
