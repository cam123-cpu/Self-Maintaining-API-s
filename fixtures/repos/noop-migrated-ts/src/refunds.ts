import AcmePay from "acmepay";

export function undo(client: AcmePay, refundId: string) {
  return client.refunds.cancel(refundId);
}

export function read(client: AcmePay, paymentId: string, refundId: string) {
  return client.refunds.retrieve(refundId, { payment_id: paymentId });
}
