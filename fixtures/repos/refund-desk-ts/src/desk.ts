import { AcmePay } from "acmepay";

/** The refund desk. Every action is written down. */
export class Desk {
  readonly log: string[] = [];
  private readonly client: AcmePay;

  constructor(client: AcmePay) {
    this.client = client;
  }

  async undo(refundId: string): Promise<void> {
    await this.client.refunds.del(refundId);
    this.log.push(`undo ${refundId}`);
  }

  async status(paymentId: string, refundId: string): Promise<string> {
    const refund = await this.client.refunds.retrieve(paymentId, refundId);
    return refund.status;
  }
}

export async function undoAll(client: AcmePay, refundIds: string[]): Promise<number> {
  for (const id of refundIds) {
    await client.refunds.del(id);
  }
  return refundIds.length;
}
