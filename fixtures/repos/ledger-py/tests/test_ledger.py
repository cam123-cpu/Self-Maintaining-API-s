import pytest
from acmepay import AcmePay

from ledger.refunds import Ledger, card


@pytest.fixture
def client():
    return AcmePay()


def test_undo_reaches_acmepay_and_the_books(client):
    ledger = Ledger(client)
    ledger.undo("re_1")
    assert client.refunds.gone == ["re_1"] and ledger.entries == [("undo", "re_1")]
    ledger.remove("re_1")
    assert ledger.entries == []


def test_refund_keeps_the_two_ids_apart(client):
    expected = {"payment": "pay_1", "refund": "re_1"}
    assert Ledger(client).refund("pay_1", "re_1") == expected
    assert Ledger(client).named("pay_1", "re_1") == expected


def test_card():
    assert card("tok_1").token == "tok_1"
