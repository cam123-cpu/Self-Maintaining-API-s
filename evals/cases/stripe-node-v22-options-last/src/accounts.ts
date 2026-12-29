import Stripe from "stripe";

const stripe = new Stripe(process.env.STRIPE_KEY ?? "");

export function connected(id: string, account: string) {
  return stripe.customers.retrieve(id, { stripeAccount: account });
}

export function patient(id: string) {
  return stripe.customers.retrieve(id, { timeout: 20000, maxNetworkRetries: 2 });
}

export function invoice(id: string, key: string) {
  return stripe.invoices.retrieve(id, { idempotencyKey: key });
}

export function unknown(id: string, options: Stripe.RequestOptions) {
  return stripe.customers.retrieve(id, options);
}

export function mixed(id: string, options: Stripe.RequestOptions) {
  return stripe.invoices.retrieve(id, { ...options });
}
