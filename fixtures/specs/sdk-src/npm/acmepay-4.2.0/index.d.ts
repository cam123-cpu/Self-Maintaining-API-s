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
  riskScore(paymentId: string): Promise<number>;
}

export declare class Refunds {
  del(refundId: string): Promise<Refund>;
  retrieve(paymentId: string, refundId: string): Promise<Refund>;
}

export declare class AcmePay {
  constructor(apiKey: string, options: { transport: Transport });
  payments: Payments;
  refunds: Refunds;
}

export default AcmePay;
