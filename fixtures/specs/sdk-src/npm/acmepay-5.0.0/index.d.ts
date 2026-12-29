/** TypeScript SDK of AcmePay, a fictional payment provider. */
export type Transport = (method: string, path: string, body?: unknown) => Promise<any>;

export interface Payment {
  id: string;
  amount: number;
}

export interface Refund {
  id: string;
  status: string;
}

export declare class Payments {
  retrieve(paymentId: string): Promise<Payment>;
}

export interface RefundRetrieveParams {
  payment_id: string;
}

export declare class Refunds {
  cancel(refundId: string): Promise<Refund>;
  retrieve(refundId: string, params: RefundRetrieveParams): Promise<Refund>;
}

export declare class AcmePay {
  constructor(apiKey: string, options: { transport: Transport });
  payments: Payments;
  refunds: Refunds;
}

export default AcmePay;
