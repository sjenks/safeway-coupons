"""The interface each store platform's client provides."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol, Self, TypeVar

from .brands import Platform

if TYPE_CHECKING:
    from collections.abc import Sequence
    from types import TracebackType

    from .account import Account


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


def store_client(account: Account, *, headless: bool) -> StoreClient[Any]:
    """Return a client for clipping coupons, signing in as needed."""
    if account.brand.platform == Platform.Kroger:
        from .kroger.client import KrogerClient  # noqa: PLC0415

        return KrogerClient(account, headless=headless)
    from .client.client import SafewayClient  # noqa: PLC0415

    return SafewayClient(account, headless=headless)


def store_login(account: Account, *, headless: bool, dry_run: bool) -> None:
    """Sign in, or with `dry_run`, only check for a signed in session."""
    if account.brand.platform == Platform.Kroger:
        from .kroger.client import KrogerClient  # noqa: PLC0415

        KrogerClient(account, headless=headless, dry_run=dry_run).login()
        return
    from .client.auth import LoginSession  # noqa: PLC0415

    LoginSession(account, headless=headless, dry_run=dry_run)
