"""A stand-in for `requests`. Every call goes to `handler`, which the test sets. Nothing uses the network."""

handler = None


class Response:
    def __init__(self, data):
        self._data = data

    def json(self):
        return self._data


def request(method, url, headers=None, json=None, timeout=None):
    assert timeout, "every call needs a timeout"
    return Response(handler(method, url, dict(headers or {}), json))


def get(url, **kwargs):
    return request("GET", url, **kwargs)


def post(url, **kwargs):
    return request("POST", url, **kwargs)


def patch(url, **kwargs):
    return request("PATCH", url, **kwargs)
