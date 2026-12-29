import stripe
from shop.models import Reversal


class Ledger:
    Reversal = Reversal


def make(ledger: Ledger):
    return Reversal(), ledger.Reversal


def fetch(transfer_id, reversal_id):
    return stripe.Transfer.retrieve_reversal(transfer_id, reversal_id)


TEXT = "stripe.Reversal is a class"
