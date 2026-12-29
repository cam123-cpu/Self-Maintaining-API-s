import pytest
import stripe

from billing.accounts import Accounts, is_reversal
from billing.local import initials


@pytest.fixture
def accounts():
    return Accounts(stripe.StripeClient())


def test_customer(accounts):
    assert accounts.email("cus_1") == "cus_1@shop.example"
    assert accounts.rename("cus_1", "Ada")["name"] == "Ada"


def test_intent(accounts):
    assert accounts.intent("pi_1")["expand"] == ["customer"]


def test_lookup(accounts):
    assert accounts.lookup(customer="cus_2")["id"] == "cus_2"


def test_is_reversal():
    assert is_reversal(stripe.TransferReversal()) and not is_reversal("re_1")


def test_initials():
    assert initials("ada") == "AD"
