// A stand-in for the SDK. It takes the old and the new form of each call and refuses any mix of them.
import assert from "node:assert/strict";

export class AcmePay {
  gone = [];

  get refunds() {
    const cancel = async (id) => {
      assert.match(id, /^re_/);
      this.gone.push(id);
    };
    const retrieve = async (first, second) => {
      const [refund, payment] = typeof second === "string" ? [second, first] : [first, second.payment_id];
      assert.match(refund, /^re_/);
      assert.match(payment, /^pay_/);
      return { id: refund, status: `done for ${payment}` };
    };
    return { del: cancel, cancel, retrieve };
  }
}

export default AcmePay;
