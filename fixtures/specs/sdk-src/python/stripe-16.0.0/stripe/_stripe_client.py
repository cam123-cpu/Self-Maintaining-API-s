from stripe._v1_services import V1Services


class StripeClient:
    v1: V1Services

    def __init__(self, api_key: str) -> None: ...
