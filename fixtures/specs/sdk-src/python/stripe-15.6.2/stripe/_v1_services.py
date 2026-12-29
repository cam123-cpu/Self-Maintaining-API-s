from stripe._customer_service import CustomerService
from stripe._payment_intent_service import PaymentIntentService


class V1Services:
    customers: CustomerService
    payment_intents: PaymentIntentService
