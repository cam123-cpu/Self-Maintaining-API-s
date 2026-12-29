# AcmePay changelog (fictional)

## API version 2026-10-01

Send the header `AcmePay-Version: 2026-10-01` to use this version.

- Send `payment_method` instead of `source`. Version 2026-01-15 already accepts it.
- `fee` is now `charges.fee`. Both are returned until October.
- `risk_score` is no longer returned. There is no replacement.
- Replace `expires_in` with `expires_at`, an ISO 8601 timestamp.
- `statement_descriptor` is now required when you create a payout.
- Refund objects have a `status`.
- Lists are now sorted by creation time, newest first.

## Python SDK 5.0.0

- `Source` is now called `PaymentSource`.
- `client.refunds.remove(id)` is now `client.refunds.cancel(id)`.
- `client.refunds.retrieve(payment_id, refund_id)` is now `client.refunds.retrieve(refund_id, payment_id=...)`.
- `client.payments.risk_score(id)` was removed. There is no replacement.

## TypeScript SDK 5.0.0

- `client.refunds.del(id)` is now `client.refunds.cancel(id)`.
- `client.refunds.retrieve(paymentId, refundId)` is now `client.refunds.retrieve(refundId, { payment_id })`.
- `client.payments.riskScore(id)` was removed. There is no replacement.
