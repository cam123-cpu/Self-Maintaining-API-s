import stripe


def next_total(customer_id):
    invoice = stripe.Invoice.upcoming(customer=customer_id)
    return invoice.amount_due


def preview(customer_id, price):
    return stripe.Invoice.create_preview(customer=customer_id, subscription_details={"items": [{"price": price}]})


class Diary:
    def upcoming(self, customer):
        return [customer]


def events(diary: Diary, customer_id):
    return diary.upcoming(customer=customer_id)
