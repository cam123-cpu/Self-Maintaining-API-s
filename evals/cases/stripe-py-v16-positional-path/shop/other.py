import stripe

from shop.customers import client


class Directory:
    def retrieve(self, customer):
        return customer


directory = Directory()


def local(customer_id):
    return directory.retrieve(customer=customer_id)


def positional(customer_id):
    return client.v1.customers.retrieve(customer_id)


def old_style(customer_id):
    return stripe.Customer.retrieve(customer_id)


def note(customer_id):
    return dict(customer=customer_id)


HELP = "client.v1.customers.retrieve(customer='cus_1')"
