"""Fake credentials are joined at run time, so no secret scanner sees one in this file."""

import base64

import pytest

from sma.safety.redact import find_secrets, redact

R40 = "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8s9T0"
DASHES = "-" * 5
KEY_BODY = "\nMIIEow" + R40 + "\n"

SECRETS = {
    "private_key": f"{DASHES}BEGIN RSA PRIVATE KEY{DASHES}{KEY_BODY}{DASHES}END RSA PRIVATE KEY{DASHES}",
    "github_token": "gh" + "p_" + R40[:36],
    "gitlab_token": "glp" + "at-" + R40[:20],
    "aws_access_key": "AK" + "IA" + "Q3EXAMPLE7XYZ123"[:16],
    "anthropic_key": "sk-" + "ant-api03-" + R40,
    "openai_key": "sk-" + "proj-" + R40,
    "stripe_key": "sk_" + "live_" + R40[:24],
    "webhook_secret": "whs" + "ec_" + R40[:32],
    "slack_token": "xox" + "b-1234567890-" + R40[:12],
    "slack_webhook": "https://hooks." + "slack.com/services/T000/B000/" + R40[:24],
    "google_key": "AI" + "za" + R40[:35],
    "npm_token": "npm" + "_" + R40[:36],
    "pypi_token": "py" + "pi-" + R40 + R40,
    "sendgrid_key": "S" + "G." + R40[:22] + "." + R40,
    "twilio_key": "S" + "K" + "0123456789abcdef" * 2,
    "jwt": ".".join(["ey" + "J" + R40[:20], "ey" + "J" + R40[:30], R40[:20]]),
    "url_password": "hunter" + "2pass",
    "authorization_header": "Bearer " + R40[:30],
    "assigned_secret": R40[:30],
}
CONTEXT = {
    "url_password": "postgres://admin:{}@db.internal/x",
    "assigned_secret": "client_secret = '{}'",
}


@pytest.mark.parametrize("rule", SECRETS)
def test_each_rule_finds_and_removes_its_secret(rule: str) -> None:
    text = "before " + CONTEXT.get(rule, "{}").format(SECRETS[rule]) + " after"
    assert rule in find_secrets(text)
    cleaned = redact(text)
    assert SECRETS[rule] not in cleaned and R40[:16] not in cleaned
    assert cleaned.startswith("before ") and cleaned.endswith(" after")
    assert find_secrets(cleaned) == ()


def test_new_github_app_token_is_removed_whole() -> None:
    token = "gh" + "s_12345_" + SECRETS["jwt"] * 5
    assert redact(f"token={token}\n") == "token=[redacted:github_token]\n"


def test_unfinished_private_key_is_removed_to_the_end() -> None:
    assert redact(f"x {DASHES}BEGIN PRIVATE KEY{DASHES}{KEY_BODY}") == "x [redacted:private_key]"


def test_encoded_secret_is_found() -> None:
    encoded = base64.b64encode(("key " + SECRETS["github_token"]).encode()).decode()
    assert "encoded_secret" in find_secrets(f"x = '{encoded}'")
    assert encoded.rstrip("=") not in redact(f"x = '{encoded}'")


@pytest.mark.parametrize(
    "text",
    [
        "token = os.environ['ACME_TOKEN']",
        'password = "changeme"',
        'api_key = "your-api-key-goes-here"',
        'body = {"amount": amount, "payment_method": token}',
        "https://api.acmepay.example/v1/payments?expand=a:b",
        "sk-learn and risk-based task_runner",
        "sha256: " + "0123456789abcdef" * 4,
        "import { SecretTokenProviderFactoryInterface } from './secret-token-provider-factory'",
        "https://example.com/@scope/name",
    ],
)
def test_ordinary_text_is_left_alone(text: str) -> None:
    assert find_secrets(text) == ()
    assert redact(text) == text


def test_long_hostile_input_is_quick() -> None:
    for piece in ("-----BEGIN ", "eyJaaaaaaaaa.", "secret" * 3, "a:", "://a:", "A" * 50):
        find_secrets(piece * (200_000 // len(piece)))


@pytest.mark.parametrize(
    "form",
    [
        'api_key: str = "%s"',
        'api_key: str | None = "%s"',
        'API_KEY: Final[str]="%s"',
        'api_key = b"%s"',
        'api_key = f"%s"',
        'api_key = """%s"""',
        "const apiKey: string = `%s`;",
        "private apiKey!: string = '%s'",
        'headers["api_key"] = "%s"',
        'api_key = (\n    "%s"\n)',
        'api_key = os.getenv("K", "%s")',
        'api_key = os.environ.get("K") or "%s"',
        'api_key: SecretStr = SecretStr("%s")',
        'def f(api_key="%s")',
        '"https://x/?api_key=%s"',
    ],
)
def test_a_secret_is_found_however_it_is_assigned(form: str) -> None:
    value = R40[:26]
    assert find_secrets(form % value) == ("assigned_secret",)
    assert value not in redact(form % value)


@pytest.mark.parametrize(
    "text",
    [
        'token: str = "payment_method"',
        "token = getToken2FromPrimaryStore(x)",
        'api_key: str = Field(default="your-api-key-goes-here")',
        "password: str = Form(...)",
        'api_key = config.get("stripe_api_key_2024_v1")',
    ],
)
def test_ordinary_assignments_are_not_secrets(text: str) -> None:
    assert find_secrets(text) == ()
