import { createClient } from "./local-client";

const client = createClient();

export function undo(refundId: string) {
  return client.refunds.del(refundId);
}

export function read(paymentId: string, refundId: string) {
  return client.refunds.retrieve(paymentId, refundId);
}
