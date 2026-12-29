import Stripe from "stripe";

export enum ErrorType {
  Card = "card",
  Network = "network",
}

export namespace Shop {
  export namespace ErrorType {
    export interface StripeCardError {
      reason: string;
    }
  }
}

export function kind(error: Shop.ErrorType.StripeCardError): ErrorType {
  return error.reason ? ErrorType.Card : ErrorType.Network;
}

export const help = "Stripe.ErrorType.StripeCardError";

export function customer(value: Stripe.Customer) {
  return value.id;
}
