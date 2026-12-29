"""The five Python cases of docs/ARCHITECTURE.md section 11, with small fake SDKs."""

import textwrap

from sma import scan
from sma.contracts import (
    MoveResponseField,
    OldArg,
    PassArg,
    Release,
    RenameRequestField,
    RenameSymbol,
    RewriteArgs,
)
from tests.scan.builders import (
    apply,
    fix_exact,
    header_pin,
    http,
    release,
    shifted,
    snapshot,
    spec,
    symbol,
    wheel,
)

GITHUB = "https://api.github.com"


def code(text: str) -> str:
    return textwrap.dedent(text).lstrip("\n")


def check(files: dict[str, str], expected: dict[str, str], rel: Release) -> None:
    """Exactly `expected` changes, a second scan finds nothing, and the new contract is met."""
    before = snapshot(files)
    report = scan.scan(before, rel)
    assert report.complete
    assert {site.path for site in report.sites} == set(expected)
    assert {site.confidence for site in report.sites} == {"exact"}
    edits, abstentions = fix_exact(before, rel)
    assert abstentions == []
    after = apply(files, edits)
    assert after == files | expected
    changed = snapshot(after)
    assert scan.scan(changed, rel).sites == ()
    results = scan.check_contract(changed, [shifted(site, edits) for site in report.sites], rel)
    assert [(item.status, item.detail) for item in results if item.status != "passed"] == []


REVERSAL = symbol(
    "stripe._reversal", "Reversal", ["stripe:Reversal"], RenameSymbol(new_name="TransferReversal"), "class"
)
CUSTOMER = symbol(
    "stripe._customer_service",
    "CustomerService.retrieve",
    ["stripe:StripeClient().v1.customers.retrieve", "stripe:StripeClient().customers.retrieve"],
    RewriteArgs(
        old_args=(OldArg(ref="customer", keyword="customer"),),
        new_args=(PassArg(ref="customer"),),
        keep_keywords=("params", "options"),
    ),
)
NEW_STRIPE = {
    "stripe/__init__.py": "from stripe._transfer_reversal import TransferReversal as TransferReversal\n",
    "stripe/_transfer_reversal.py": "class TransferReversal:\n    amount: int\n",
    "stripe/_customer_service.py": (
        "class CustomerService:\n    def retrieve(self, customer, params=None, options=None):\n        ...\n"
    ),
}


def test_stripe_py_v16_reversal_rename(store) -> None:
    files = {
        "a.py": "import stripe\n\n\ndef check(x):\n    return isinstance(x, stripe.Reversal)\n",
        "b.py": (
            "from stripe import Reversal\n"
            "\n"
            "\n"
            "def check(x: Reversal) -> bool:\n"
            "    return isinstance(x, Reversal)\n"
        ),
        "c.py": "import stripe as s\nfrom stripe import Reversal as R\n\nKINDS = (s.Reversal, R)\n",
        "negative.py": code("""
            import stripe
            import other
            from other import Reversal

            class Model:
                Reversal = 1

            print(Reversal, other.Reversal, Model.Reversal, stripe.Refund)
            print("Reversal", stripe.Transfer.Reversal)
            """),
        "local.py": "class Reversal:\n    pass\n\n\nimport stripe\n\nx = Reversal()\n",
        "migrated.py": (
            "import stripe\n"
            "from stripe import TransferReversal\n"
            "\n"
            "y = (stripe.TransferReversal, TransferReversal)\n"
        ),
    }
    expected = {
        "a.py": files["a.py"].replace("Reversal", "TransferReversal"),
        "b.py": files["b.py"].replace("Reversal", "TransferReversal"),
        "c.py": files["c.py"].replace("Reversal", "TransferReversal"),
    }
    check(files, expected, release("python_sdk", [REVERSAL], "stripe", new=wheel(NEW_STRIPE)))


def test_stripe_py_v16_positional_path(store) -> None:
    files = {
        "a.py": (
            "import stripe\n"
            "\n"
            'client = stripe.StripeClient("k")\n'
            'customer = client.v1.customers.retrieve(customer="cus_123")\n'
        ),
        "b.py": code("""
            from stripe import StripeClient


            class Billing:
                def __init__(self, key):
                    self.client = StripeClient(key)

                def load(self, customer_id, make):
                    first = self.client.customers.retrieve(customer=customer_id, options={"a": 1})
                    return first, self.client.v1.customers.retrieve(
                        customer=make("x"),
                        params={"expand": []},
                    )
            """),
        "c.py": code("""
            import stripe


            def client() -> stripe.StripeClient:
                return stripe.StripeClient("k")


            def load(c: stripe.StripeClient, i):
                first = client().v1.customers.retrieve(customer=f"cus_{i}")
                return first, c.customers.retrieve(customer=i.id)
            """),
        "negative.py": code("""
            import stripe

            client = stripe.StripeClient("k")
            client.v1.charges.retrieve(customer="a")
            client.v1.customers.list(customer="a")
            store = dict(customers=1)
            store.retrieve(customer="a")


            class Own:
                def retrieve(self, customer):
                    return customer


            Own().retrieve(customer="a")
            stripe.Customer.retrieve(customer="a")
            """),
        "migrated.py": (
            'import stripe\n\nstripe.StripeClient("k").v1.customers.retrieve("cus_123", options={})\n'
        ),
    }
    expected = {name: files[name].replace("customer=", "") for name in ("a.py", "b.py", "c.py")}
    check(files, expected, release("python_sdk", [CUSTOMER], "stripe", new=wheel(NEW_STRIPE)))


SAY = "twilio.twiml.voice_response:VoiceResponse().say()"


def test_twilio_py_v8_ssml(store) -> None:
    changes = [
        symbol(
            "twilio.twiml.voice_response",
            f"Say.ssml_{old}",
            [f"{SAY}.ssml_{old}"],
            RenameSymbol(new_name=new),
        )
        for old, new in (("emphasis", "emphasis"), ("break", "break_"))
    ]
    new = wheel(
        {
            "twilio/twiml/voice_response.py": "class Say:\n"
            "    def emphasis(self, words, level=None, **kwargs):\n        ...\n"
            "    def break_(self, strength=None, **kwargs):\n        ...\n"
        }
    )
    files = {
        "a.py": (
            "from twilio.twiml.voice_response import VoiceResponse\n"
            "\n"
            "resp = VoiceResponse()\n"
            'say = resp.say("Hello")\n'
            'say.ssml_emphasis("you")\n'
            "say.ssml_break()\n"
        ),
        "b.py": (
            "import twilio.twiml.voice_response\n"
            "\n"
            "\n"
            "def greet():\n"
            '    twilio.twiml.voice_response.VoiceResponse().say("a").ssml_emphasis("b")\n'
        ),
        "c.py": (
            "from twilio.twiml import voice_response as vr\n"
            "\n"
            "with vr.VoiceResponse() as r:\n"
            '    r.say("é").ssml_break()\n'
        ),
        "negative.py": code("""
            from twilio.twiml.voice_response import VoiceResponse


            class Say:
                def ssml_emphasis(self, text):
                    return text


            Say().ssml_emphasis("a")
            r = VoiceResponse()
            r.say("ssml_emphasis")
            ssml_emphasis = 1
            print(ssml_emphasis, {"ssml_break": 2}["ssml_break"])
            r.play("a").ssml_break()
            """),
        "migrated.py": (
            "from twilio.twiml.voice_response import VoiceResponse\n"
            "\n"
            'VoiceResponse().say("a").emphasis("b")\n'
        ),
    }
    expected = {
        name: files[name].replace("ssml_emphasis", "emphasis").replace("ssml_break", "break_")
        for name in ("a.py", "b.py", "c.py")
    }
    check(files, expected, release("python_sdk", changes, "twilio", new=new))


def json_response(properties: dict) -> dict:
    content = {"application/json": {"schema": {"type": "object", "properties": properties}}}
    return {"responses": {"200": {"content": content}}}


NUMBER = {"type": "integer"}
CORE = {"type": "object", "properties": {"core": {"type": "object", "properties": {"remaining": NUMBER}}}}
ISSUES = "/repos/{owner}/{repo}/issues"


def github_spec(new: bool) -> bytes:
    assignee = {"assignees": {"type": "array", "items": {"type": "string"}}} if new else {"assignee": {}}
    body = {"type": "object", "required": ["title"], "properties": {"title": {}, "body": {}, **assignee}}
    issue = {"requestBody": {"content": {"application/json": {"schema": body}}}, "responses": {}}
    rate = json_response({"resources": CORE} if new else {"resources": CORE, "rate": {}})
    return spec(
        {
            ISSUES: {"post": issue, "get": {}},
            "/rate_limit": {"get": rate},
            "/repos/{owner}/{repo}": {"get": {}},
        }
    )


def github(*changes: dict) -> Release:
    return release(
        "openapi",
        changes,
        "github",
        github_spec(False),
        github_spec(True),
        ("2022-11-28", "2026-03-10"),
        (GITHUB,),
    )


def test_github_api_2026_assignee(store) -> None:
    transform = RenameRequestField(old_name="assignee", new_name="assignees", wrap="list")
    rel = github(
        http("request.field_removed", "POST", ISSUES, "/assignee", transform),
        header_pin("X-GitHub-Api-Version", "2022-11-28", "2026-03-10"),
    )
    files = {
        "a.py": code("""
            import requests

            def open_issue(owner, repo, t, login):
                url = f"https://api.github.com/repos/{owner}/{repo}/issues"
                headers = {'X-GitHub-Api-Version': '2022-11-28'}
                return requests.post(url, headers=headers, json={'title': t, 'assignee': login})
            """),
        "b.py": code("""
            import requests

            session = requests.Session()
            session.headers.update({"x-github-api-version": "2022-11-28"})
            BASE = "https://api.github.com/repos/acme/shop"

            def open_issue(user):
                body = {"title": "é 😀", "assignee": user.login}
                return session.post(BASE + "/issues", json=body)
            """),
        "c.py": code("""
            import httpx

            VERSION = "2022-11-28"

            async def open_issue(full_name):
                async with httpx.AsyncClient(
                    base_url="https://api.github.com",
                    headers={"X-GitHub-Api-Version": VERSION},
                ) as client:
                    url = "/repos/{}/issues".format(full_name)
                    await client.post(url, json={"title": "a", "assignee": "me"})
            """),
        "negative.py": code("""
            import requests

            API = "https://api.github.com"
            requests.post("https://gitlab.example/repos/a/b/issues", json={"assignee": "a"})
            requests.get(f"{API}/repos/a/b/issues", params={"assignee": "a"})
            requests.patch(f"{API}/repos/a/b/issues", json={"assignee": "a"})
            requests.post(f"{API}/repos/a/b/issues", json={"title": "a", "body": "assignee"})
            requests.post(f"{API}/repos/a/b/issues/1/assignees", json={"assignee": "a"})
            print({"assignee": "a", "Api-Version": "2022-11-28"})
            """),
        "migrated.py": (
            "import requests\n"
            "\n"
            'requests.post("https://api.github.com/repos/a/b/issues", '
            'headers={"X-GitHub-Api-Version": "2026-03-10"}, '
            'json={"title": "t", "assignees": ["a"]})\n'
        ),
    }
    expected = {
        "a.py": files["a.py"].replace("'assignee': login", "'assignees': [login]"),
        "b.py": files["b.py"].replace('"assignee": user.login', '"assignees": [user.login]'),
        "c.py": files["c.py"].replace('"assignee": "me"', '"assignees": ["me"]'),
    }
    expected = {name: text.replace("2022-11-28", "2026-03-10") for name, text in expected.items()}
    check(files, expected, rel)


def test_github_api_2026_rate(store) -> None:
    transform = MoveResponseField(from_path=("rate",), to_path=("resources", "core"))
    rel = github(http("response.field_removed", "GET", "/rate_limit", "/rate", transform))
    files = {
        "a.py": (
            "import requests\n"
            "\n"
            "API = 'https://api.github.com'\n"
            "remaining = requests.get(f'{API}/rate_limit', headers={}).json()['rate']['remaining']\n"
        ),
        "b.py": code("""
            import requests

            class Client:
                base = "https://api.github.com"

                def __init__(self):
                    self.session = requests.Session()

                def _url(self, path):
                    return f"{self.base}{path}"

                def remaining(self):
                    response = self.session.get(self._url("/rate_limit"))
                    data = response.json()
                    return data["rate"]["remaining"]
            """),
        "c.py": code("""
            import json
            import urllib.request

            def limits():
                with urllib.request.urlopen("https://api.github.com/rate_limit") as response:
                    return json.loads(response.read())

            print(limits()["rate"]["remaining"])
            """),
        "negative.py": code("""
            import requests

            row = {"rate": 1}
            print(row["rate"])
            repo = requests.get("https://api.github.com/repos/a/b").json()
            print(repo["rate"], repo["resources"]["core"])
            limit = requests.get("https://api.github.com/rate_limit").json()
            print(limit["resources"]["rate"])
            requests.post("https://api.github.com/rate_limit").json()["rate"]
            requests.get("https://other.example/rate_limit").json()["rate"]
            """),
        "migrated.py": (
            "import requests\n"
            "\n"
            'print(requests.get("https://api.github.com/rate_limit").json()["resources"]["core"]["remaining"])\n'
        ),
    }
    expected = {
        "a.py": files["a.py"].replace("['rate']", "['resources']['core']"),
        "b.py": files["b.py"].replace('["rate"]', '["resources"]["core"]'),
        "c.py": files["c.py"].replace('["rate"]', '["resources"]["core"]'),
    }
    check(files, expected, rel)
