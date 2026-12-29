import stripe


class Accounts:
    def __init__(self, client: stripe.StripeClient) -> None:
        self.client = client

    def email(self, customer_id: str) -> str:
        customer = self.client.v1.customers.retrieve(customer=customer_id)
        return customer["email"]

    def rename(self, customer_id: str, name: str) -> dict:
        return self.client.v1.customers.update(customer=customer_id, params={"name": name})

    def intent(self, intent_id: str) -> dict:
        return self.client.v1.payment_intents.retrieve(
            intent=intent_id,
            params={"expand": ["customer"]},
        )

    def lookup(self, **filters: str) -> dict:
        return self.client.v1.customers.retrieve(**filters)


def is_reversal(item: object) -> bool:
    return isinstance(item, stripe.Reversal)
