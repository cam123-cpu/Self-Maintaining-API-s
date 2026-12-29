from typing import Any


class TwiML:
    def append(self, verb: "TwiML") -> "TwiML": ...

    def nest(self, verb: "TwiML") -> "TwiML": ...
