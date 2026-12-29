import Stripe from "stripe";

export function message(error: Stripe.ErrorType.StripeCardError): string {
  return error.decline_code ?? error.message;
}

export type AnyError = Stripe.ErrorType.StripeError | null;

export function codes(errors: Array<Stripe.ErrorType.StripeError>) {
  return errors.map((error) => error.code);
}
