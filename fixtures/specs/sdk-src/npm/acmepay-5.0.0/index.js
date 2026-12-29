"use strict";

class Payments {
  constructor(transport) {
    this.transport = transport;
  }

  retrieve(paymentId) {
    return this.transport("GET", `/payments/${paymentId}`);
  }
}

class Refunds {
  constructor(transport) {
    this.transport = transport;
  }

  cancel(refundId) {
    return this.transport("DELETE", `/refunds/${refundId}`);
  }

  retrieve(refundId, { payment_id }) {
    return this.transport("GET", `/payments/${payment_id}/refunds/${refundId}`);
  }
}

class AcmePay {
  constructor(apiKey, { transport }) {
    this.payments = new Payments(transport);
    this.refunds = new Refunds(transport);
  }
}

module.exports = AcmePay;
module.exports.default = AcmePay;
module.exports.AcmePay = AcmePay;
