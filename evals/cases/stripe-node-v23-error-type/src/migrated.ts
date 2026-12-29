import Stripe from "stripe";

export function message(error: Stripe.errors.StripeCardError): string {
  return error.message;
}
