"use strict";

class Payments {
  constructor(transport) {
    this.transport = transport;
  }

  retrieve(paymentId) {
    return this.transport("GET", `/payments/${paymentId}`);
  }

  async riskScore(paymentId) {
    return (await this.retrieve(paymentId)).risk_score;
  }
}

class Refunds {
  constructor(transport) {
    this.transport = transport;
  }

  del(refundId) {
    return this.transport("DELETE", `/refunds/${refundId}`);
  }

  retrieve(paymentId, refundId) {
    return this.transport("GET", `/payments/${paymentId}/refunds/${refundId}`);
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
