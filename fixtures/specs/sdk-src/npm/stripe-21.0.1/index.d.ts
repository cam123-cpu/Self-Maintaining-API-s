// Stand-in for tests, not the real package. Signatures follow the published stripe 21.0.1, read on 2026-12-28.
export declare class Stripe {
  constructor(apiKey: string, options?: { apiVersion?: string });
  customers: Stripe.CustomersResource;
  invoices: Stripe.InvoicesResource;
}

export declare namespace Stripe {
  interface RequestOptions {
    apiKey?: string;
    idempotencyKey?: string;
    stripeAccount?: string;
    apiVersion?: string;
    maxNetworkRetries?: number;
    timeout?: number;
  }

  interface Customer {
    id: string;
    email: string | null;
  }

  interface Invoice {
    id: string;
    total: number;
  }

  interface RetrieveParams {
    expand?: string[];
  }

  class CustomersResource {
    retrieve(id: string, params?: RetrieveParams, options?: RequestOptions): Promise<Customer>;
    retrieve(id: string, options?: RequestOptions): Promise<Customer>;
  }

  class InvoicesResource {
    retrieve(id: string, params?: RetrieveParams, options?: RequestOptions): Promise<Invoice>;
    retrieve(id: string, options?: RequestOptions): Promise<Invoice>;
  }

  namespace errors {
    class StripeError extends Error {
      code?: string;
    }
    class StripeCardError extends StripeError {
      decline_code?: string;
    }
  }
}

export default Stripe;
