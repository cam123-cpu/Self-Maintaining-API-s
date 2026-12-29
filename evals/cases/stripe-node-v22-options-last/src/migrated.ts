import Stripe from "stripe";

export function connected(stripe: Stripe, id: string, account: string) {
  return stripe.customers.retrieve(id, undefined, { stripeAccount: account });
}

export function both(stripe: Stripe, id: string, account: string) {
  return stripe.customers.retrieve(id, { expand: ["subscriptions"] }, { stripeAccount: account });
}
