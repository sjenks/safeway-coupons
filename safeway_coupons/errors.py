from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

    import requests

    from .account import Account
    from .stores import StoreOffer


@dataclass
class Error(Exception):
    attachments: list[Path] | None = field(default=None, kw_only=True)


@dataclass
class AccountLockedError(Error):
    account: Account

    def __str__(self) -> str:
        return f"{self.account.description} is in use by another process"


@dataclass
class AuthenticationFailure(Error):  # noqa: N818
    account: Account

    def __str__(self) -> str:
        return f"Authentication Failure ({self.__cause__})"


@dataclass
class PasswordAuthenticationFailure(AuthenticationFailure):
    def __str__(self) -> str:
        return (
            f"Password sign in for {self.account.description} failed."
            " Please ensure the configured password is correct."
        )


@dataclass
class MultiFactorAuthenticationRequired(AuthenticationFailure):
    command: str = field(default="--login-only", kw_only=True)

    def __str__(self) -> str:
        return (
            f"{self.account.description} needs an MFA verification code to"
            f" sign in. Sign in with {self.command} from a terminal."
        )


@dataclass
class NotSignedIn(AuthenticationFailure):
    def __str__(self) -> str:
        return f"{self.account.description} is not signed in"


@dataclass
class BrowserSessionError(Error):
    message: str | None = field(default=None, kw_only=True)

    def __str__(self) -> str:
        return self.message or str(self.__cause__ or "Browser session error")


@dataclass
class HTTPError(Error):
    response: requests.Response

    def __str__(self) -> str:
        return str(self.__cause__)


@dataclass
class ClipError(Error):
    offer: StoreOffer
    message: str | None = field(default=None, kw_only=True)
    response: requests.Response | None = field(default=None, kw_only=True)

    def __str__(self) -> str:
        info = str(self.message or self.__cause__)
        return f"Clip error for {self.offer}" + (f" ({info})" if info else "")


@dataclass
class OfferUnavailable(ClipError):  # noqa: N818
    """An offer that can't be clipped now, which isn't counted as an error."""

    def __str__(self) -> str:
        info = str(self.message or self.__cause__ or "")
        return f"Skipped {self.offer}" + (f" ({info})" if info else "")


@dataclass
class ClipLimitReached(Error):  # noqa: N818
    """The account can't hold any more clipped coupons."""

    message: str | None = field(default=None, kw_only=True)

    def __str__(self) -> str:
        return "Coupon limit reached" + (
            f" ({self.message})" if self.message else ""
        )


@dataclass
class TooManyClipErrors(Error):  # noqa: N818
    clipped_offers: list[StoreOffer]
    errors: list[ClipError]

    def __str__(self) -> str:
        return (
            f"Exited after {len(self.errors)} clip errors "
            f"(Last: {self.__cause__})"
        )
