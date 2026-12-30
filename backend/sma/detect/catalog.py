"""The fixed list of providers. Nothing outside this list can be fetched or diffed."""

from dataclasses import dataclass
from typing import Final, Literal

from sma.contracts import Surface
from sma.errors import UnknownProvider

_GITHUB = (
    "https://raw.githubusercontent.com/github/rest-api-description/969698b2f8d0d511d3ed208a3868d0772d4f5df6"
    "/descriptions/api.github.com/api.github.com."
)


@dataclass(frozen=True)
class SourceFile:
    """One version of a spec or SDK archive, pinned by hash. `url` is None for files in this repository."""

    version: str
    sha256: str
    url: str | None = None
    fixture: str | None = None  # path below `fixtures/specs/`


@dataclass(frozen=True)
class Product:
    provider: str
    surface: Surface
    package: str
    base_urls: tuple[str, ...] = ()
    import_name: str | None = None  # python_sdk only
    files: tuple[SourceFile, ...] = ()
    # How a file proves what it is (`detect/identity.py`). "declared": it states its own name and version.
    # "pinned": it does not, so only files whose SHA-256 is in `files` or `excerpts` are accepted.
    identity: Literal["declared", "pinned"] = "declared"
    title: str | None = None  # openapi with a declared identity: `info.title`
    excerpts: tuple[SourceFile, ...] = ()  # pinned like `files`, but never picked by `file()`

    def file(self, version: str) -> SourceFile | None:
        return next((item for item in self.files if item.version == version), None)

    def pins(self, version: str) -> tuple[str, ...]:
        """The SHA-256 of every file that is known to be this version. An excerpt fits only an excerpt."""
        return tuple(item.sha256 for item in (*self.files, *self.excerpts) if item.version == version)


# Hosts the fetcher may contact. No redirects are followed.
FETCH_HOSTS: Final = frozenset({"raw.githubusercontent.com", "files.pythonhosted.org", "registry.npmjs.org"})

PRODUCTS: Final[tuple[Product, ...]] = (
    Product(
        "acmepay",
        "openapi",
        "acmepay-api",
        base_urls=("https://api.acmepay.example/v1",),
        title="AcmePay API",
        files=(
            SourceFile(
                "2026-01-15",
                "4e2ca53c03d51e49e0f2ba5c9066dce2d4fd8f1db564f6460c60a584ef2f8736",
                fixture="acmepay/openapi-2026-01-15.yaml",
            ),
            SourceFile(
                "2026-10-01",
                "674e9e5a1bee0003fe482ec442ac7b8f392282b88caac62e91cd61333ef0e5cb",
                fixture="acmepay/openapi-2026-10-01.yaml",
            ),
        ),
    ),
    Product(
        "acmepay",
        "python_sdk",
        "acmepay",
        import_name="acmepay",
        files=(
            SourceFile(
                "4.2.0",
                "0d6fe6a418eadb1c1acfd23890a667525e4ad8e7a8d6b2e51795fef16f93118b",
                fixture="sdk/acmepay-4.2.0-py3-none-any.whl",
            ),
            SourceFile(
                "5.0.0",
                "12ab2b9f65a99100b83b0d2af2113844011d39436fa92d711283ebc27d614a76",
                fixture="sdk/acmepay-5.0.0-py3-none-any.whl",
            ),
        ),
    ),
    Product(
        "acmepay",
        "ts_sdk",
        "acmepay",
        files=(
            SourceFile(
                "4.2.0",
                "9e8106304ead87705c1771be702964749c6c222311a9d7b2d650ab534501436d",
                fixture="sdk/acmepay-4.2.0.tgz",
            ),
            SourceFile(
                "5.0.0",
                "b38d582008cd8ab0a18b85788c9a93eeca71d5d4a2dc81eb9f895df515d543d6",
                fixture="sdk/acmepay-5.0.0.tgz",
            ),
        ),
    ),
    Product(
        "github",
        "openapi",
        "github-rest-api",
        base_urls=("https://api.github.com",),
        identity="pinned",  # every version of the file says `info.version: 1.1.4`
        files=(
            SourceFile(
                "2022-11-28",
                "cd5e8999815ddd9e98e711615dce3003cf3a2bf1fda851f11e607829c42fe809",
                f"{_GITHUB}2022-11-28.json",
            ),
            SourceFile(
                "2026-03-10",
                "8a634bfb82cca96f3daf1bd69f1af36d3970b68568c035f8d4b5c8111e945e54",
                f"{_GITHUB}2026-03-10.json",
            ),
        ),
        excerpts=(
            SourceFile(
                "2022-11-28",
                "f268c6494db2af518e62e9112b51b720a415de191276e415a2c317129b7a86c9",
                fixture="github/2022-11-28.excerpt.json",
            ),
            SourceFile(
                "2026-03-10",
                "c86d64e3569c8be596ad5f7d7116e87c158433dd029afdc47aa633efaa665c2a",
                fixture="github/2026-03-10.excerpt.json",
            ),
        ),
    ),
    Product("stripe", "openapi", "stripe-api", base_urls=("https://api.stripe.com/v1",), title="Stripe API"),
    Product("stripe", "python_sdk", "stripe", import_name="stripe"),
    Product("stripe", "ts_sdk", "stripe"),
    Product("twilio", "python_sdk", "twilio", import_name="twilio"),
    Product("twilio", "ts_sdk", "twilio"),
    Product("openai", "python_sdk", "openai", import_name="openai"),
    Product("openai", "ts_sdk", "openai"),
    Product("express", "ts_sdk", "express"),
)


def find_product(provider: str, surface: str) -> Product:
    for product in PRODUCTS:
        if (product.provider, product.surface) == (provider, surface):
            return product
    raise UnknownProvider(f"provider {provider!r} has no {surface} entry in the catalog")


def find_sources(provider: str, from_version: str, to_version: str) -> tuple[Product, SourceFile, SourceFile]:
    """The product that has both versions. Raises UnknownProvider."""
    if all(product.provider != provider for product in PRODUCTS):
        raise UnknownProvider(f"provider {provider!r} is not in the catalog")
    for product in PRODUCTS:
        old, new = product.file(from_version), product.file(to_version)
        if product.provider == provider and old is not None and new is not None:
            return product, old, new
    raise UnknownProvider(f"the catalog has no files of {provider!r} for these two versions")
