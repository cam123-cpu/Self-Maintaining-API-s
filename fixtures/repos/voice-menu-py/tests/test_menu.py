from menu.calls import order_code, welcome
from menu.plain import heading


def test_welcome():
    assert welcome("Zoë") == 'Grüß Gott,<emphasis level="moderate">Zoë</emphasis><break time="500ms"/>'


def test_order_code():
    assert order_code("A7") == 'Ihr Code: ☕<say-as interpret-as="characters">A7</say-as>'


def test_heading():
    assert heading("Tee") == "*Tee*"
