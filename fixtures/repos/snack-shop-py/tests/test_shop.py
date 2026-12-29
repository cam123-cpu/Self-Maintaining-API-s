import pytest
import requests
from fake_acmepay import FakeAcmePay

from shop.links import share
from shop.orders import line, total
from shop.payments import charge, fee_for, total_fees


@pytest.fixture
def api():
    requests.handler = FakeAcmePay()
    return requests.handler


def test_charge_sends_the_card(api):
    payment_id = charge("tok_visa", 500)
    assert api.payments[int(payment_id)]["token"] == "tok_visa"


def test_fees(api):
    first, second = charge("tok_a", 500), charge("tok_b", 1000)
    assert (fee_for(first), fee_for(second), total_fees()) == (10, 20, 30)


def test_share(api):
    assert share(700) == "https://pay.example/700"


def test_order_lines():
    lines = [line("chips", 250), line("cola", 150, source="fridge")]
    assert total(lines) == 400 and lines[1]["source"] == "fridge"
