import Stripe from "stripe";

const stripe = new Stripe("placeholder");

/** Load a customer of one connected shop. */
export async function shopCustomer(id, account) {
  const customer = await stripe.customers.retrieve(id, { stripeAccount: account });
  return customer.id;
}

export async function invoiceTotal(id, account) {
  const invoice = await stripe.invoices.retrieve(id, {
    stripeAccount: account,
    timeout: 5000,
  });
  return invoice.total;
}

export async function withHistory(id) {
  return stripe.customers.retrieve(id, { expand: ["subscriptions"] });
}
