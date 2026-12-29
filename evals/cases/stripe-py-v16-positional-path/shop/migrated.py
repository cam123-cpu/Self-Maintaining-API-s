from stripe import StripeClient


def load(key, customer_id):
    return StripeClient(key).v1.customers.retrieve(customer_id, params={"expand": ["sources"]})
