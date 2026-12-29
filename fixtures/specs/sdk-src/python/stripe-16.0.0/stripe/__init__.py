"""Stand-in for tests, not the real package. Signatures follow the published stripe 16.0.0, read on 2026-12-28."""

from stripe._customer import Customer as Customer
from stripe._customer_service import CustomerService as CustomerService
from stripe._payment_intent_service import PaymentIntentService as PaymentIntentService
from stripe._stripe_client import StripeClient as StripeClient
from stripe._transfer import Transfer as Transfer
from stripe._transfer_reversal import TransferReversal as TransferReversal
from stripe._v1_services import V1Services as V1Services

api_key: str | None = None
