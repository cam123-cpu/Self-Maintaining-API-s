import os

from stripe import StripeClient

client = StripeClient(os.environ["STRIPE_KEY"])


def load(customer_id):
    return client.v1.customers.retrieve(customer=customer_id)


def load_expanded(customer_id):
    return client.v1.customers.retrieve(customer=customer_id, params={"expand": ["sources"]})


def rename(customer_id, name):
    return client.v1.customers.update(customer=customer_id, params={"name": name})


class Billing:
    def __init__(self, key):
        self.stripe = StripeClient(key)

    def intent(self, intent_id):
        return self.stripe.v1.payment_intents.retrieve(intent=intent_id)


def load_dynamic(**kwargs):
    return client.v1.customers.retrieve(**kwargs)
