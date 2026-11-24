"""Supported stores, and the interface each store's client provides."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Annotated, Any, Protocol, Self, TypeVar

from pydantic import BeforeValidator

if TYPE_CHECKING:
    from collections.abc import Sequence
    from types import TracebackType

    from .account import Account


class Platform(StrEnum):
    """A family of store websites that share one implementation."""

    Safeway = "safeway"
    Kroger = "kroger"


@dataclass(frozen=True)
class Store:
    key: str
    name: str
    platform: Platform
    site_url: str

    @property
    def host(self) -> str:
        return self.site_url.split("://", 1)[-1].strip("/")

    def client(self, account: Account, *, headless: bool) -> StoreClient[Any]:
        """Return a client for clipping coupons, signing in as needed."""
        if self.platform == Platform.Kroger:
            from .kroger.client import KrogerClient  # noqa: PLC0415

            return KrogerClient(account, store=self, headless=headless)
        from .client.client import SafewayClient  # noqa: PLC0415

        return SafewayClient(account, headless=headless)

    def login(
        self, account: Account, *, headless: bool, dry_run: bool
    ) -> None:
        """Sign in, or with `dry_run`, only check for a signed in session."""
        if self.platform == Platform.Kroger:
            from .kroger.client import KrogerClient  # noqa: PLC0415

            KrogerClient(
                account, store=self, headless=headless, dry_run=dry_run
            ).login()
            return
        from .client.auth import LoginSession  # noqa: PLC0415

        LoginSession(account, headless=headless, dry_run=dry_run)


STORES: dict[str, Store] = {
    store.key: store
    for store in (
        Store(
            key="safeway",
            name="Safeway",
            platform=Platform.Safeway,
            site_url="https://www.safeway.com/",
        ),
        Store(
            key="fredmeyer",
            name="Fred Meyer",
            platform=Platform.Kroger,
            site_url="https://www.fredmeyer.com/",
        ),
        Store(
            key="qfc",
            name="QFC",
            platform=Platform.Kroger,
            site_url="https://www.qfc.com/",
        ),
    )
}

DEFAULT_STORE = "safeway"


def validate_store_key(value: object) -> str:
    """Return a known store key, case insensitively."""
    if not isinstance(value, str) or (key := value.lower()) not in STORES:
        raise ValueError(f"must be one of: {', '.join(STORES)}")
    return key


StoreKeyT = Annotated[str, BeforeValidator(validate_store_key)]


class StoreOffer(Protocol):
    """A coupon offered by a store."""

    @property
    def offer_id(self) -> str: ...

    @property
    def unclipped(self) -> bool:
        """Whether this offer can be clipped (isn't already clipped)."""
        ...

    @property
    def supported(self) -> bool:
        """Whether this offer is of a type this tool knows how to clip."""
        ...

    @property
    def type_name(self) -> str:
        """Offer type, used to group offers in summaries."""
        ...


OfferT = TypeVar("OfferT", bound=StoreOffer)


class StoreClient(Protocol[OfferT]):
    """A signed in session for listing and clipping a store's offers.

    Used as a context manager, so a client can keep a browser session open
    while clipping.
    """

    def __enter__(self) -> Self: ...

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> bool | None: ...

    def offers(self) -> Sequence[OfferT]: ...

    def clip(self, offer: OfferT) -> None: ...
