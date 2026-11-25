"""Coupon clipping client for Kroger family websites."""

from __future__ import annotations

import json
import re
import urllib.parse
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Self

from pydantic import ValidationError

from safeway_coupons.console import log
from safeway_coupons.errors import (
    AuthenticationFailure,
    BrowserSessionError,
    ClipError,
    ClipLimitReached,
    NotSignedIn,
    OfferUnavailable,
)

from .browser import KrogerBrowserSession
from .models import (
    ApiErrorResponse,
    ClipRequest,
    Coupon,
    CouponsResponse,
)

if TYPE_CHECKING:
    from collections.abc import Generator
    from types import TracebackType

    from safeway_coupons.account import Account
    from safeway_coupons.stores import Store

    from .browser import ApiResponse

COUPONS_API = "/atlas/v1/savings-coupons/v2/coupons"
CLIP_API = "/atlas/v1/savings-coupons/v1/clip-unclip"
# The largest page size the site's own pages use, to list coupons with as
# few requests as possible
PAGE_SIZE = 200
MAX_PAGES = 50

ALREADY_CLIPPED = "CouponAlreadyAdded"
CARD_FULL = "TooManyCouponsOnCard"
# Coupons the site won't clip right now, which aren't errors in this tool
UNAVAILABLE = {"CouponNotAvailable", "CouponExpired", "CantLoadCoupon"}

# Sent by the site's own list and clip requests
LIST_CALL_ORIGIN = json.dumps(
    {"page": "coupons", "component": "ALL_COUPONS"}, separators=(",", ":")
)
CLIP_CALL_ORIGIN = json.dumps(
    {"page": "coupon", "component": "coupons"}, separators=(",", ":")
)


@dataclass
class KrogerClient:
    account: Account
    store: Store = field(kw_only=True)
    headless: bool = field(default=True, kw_only=True)
    dry_run: bool = field(default=False, kw_only=True)
    _browser: KrogerBrowserSession | None = field(default=None, init=False)

    def _session(self) -> KrogerBrowserSession:
        return KrogerBrowserSession(
            account=self.account, store=self.store, headless=self.headless
        )

    def login(self) -> None:
        """Sign in, or with `dry_run`, only check for a signed in session."""
        with self._auth_errors(), self._session() as browser:
            browser.sign_in(check=self.dry_run)
            if not self.headless:
                input(
                    "Complete any interaction in the browser window,"
                    " then press Enter here to continue: "
                )

    def __enter__(self) -> Self:
        browser = self._session()
        with self._auth_errors():
            browser.__enter__()
            # On error, close the session with the exception, so the page is
            # saved as a screenshot for the error report
            with ExitStack() as stack:
                stack.push(browser)
                browser.sign_in()
                stack.pop_all()
        self._browser = browser
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        if self._browser:
            self._browser.close()
            self._browser = None

    @contextmanager
    def _auth_errors(self) -> Generator[None]:
        """Report any failure to sign in as an authentication failure."""
        try:
            yield
        except AuthenticationFailure:
            raise
        except BrowserSessionError as e:
            # Pass on specific failures, such as a verification code being
            # needed, with the browser session's screenshot
            if isinstance(e.__cause__, AuthenticationFailure):
                e.__cause__.attachments = e.attachments
                raise e.__cause__ from None
            raise AuthenticationFailure(
                self.account, attachments=e.attachments
            ) from e
        except Exception as e:
            raise AuthenticationFailure(self.account) from e

    @property
    def browser(self) -> KrogerBrowserSession:
        if not self._browser:
            raise RuntimeError(
                "KrogerClient must be used as a context manager"
            )
        return self._browser

    def offers(self) -> list[Coupon]:
        """Return all coupons, most valuable first.

        Coupons only Boost members can clip are last, since they fail for
        other accounts.
        """
        coupons: dict[str, Coupon] = {}
        clipped_count: int | None = None
        offset = 0
        for _ in range(MAX_PAGES):
            # Only unclipped coupons, so a card full of clipped coupons doesn't
            # take extra requests to list
            query = urllib.parse.urlencode(
                [
                    ("projections", "coupons.compact"),
                    ("filter.status", "unclipped"),
                    ("page.size", str(PAGE_SIZE)),
                    ("page.offset", str(offset)),
                ]
            )
            response = self.browser.api(
                "GET", f"{COUPONS_API}?{query}", call_origin=LIST_CALL_ORIGIN
            )
            if response.status == 401:
                raise NotSignedIn(self.account)
            if not response.ok:
                raise BrowserSessionError(
                    message=(
                        "Unable to list coupons:"
                        f" {self.error_summary(response)}"
                    )
                )
            try:
                result = CouponsResponse.model_validate(response.json())
            except (ValueError, ValidationError) as e:
                raise BrowserSessionError(
                    message="Unexpected coupon list response"
                ) from e
            page_coupons = result.data.coupons
            new = {c.id: c for c in page_coupons if c.id not in coupons}
            coupons |= new
            if clipped_count is None:
                clipped_count = result.meta.coupons.clipped_count
            # The site may return fewer coupons than asked for per page, so
            # page by the number returned, and trust hasMore when it's given
            offset += len(page_coupons)
            has_more = result.meta.coupons.page.has_more
            if (
                not new
                or has_more is False
                or (has_more is None and len(page_coupons) < PAGE_SIZE)
            ):
                break
        log.info(
            "Found %d unclipped coupons%s",
            len(coupons),
            ""
            if clipped_count is None
            else f", with {clipped_count} already clipped",
        )
        # Cards hold a limited number of coupons, so clip the best first
        return sorted(
            coupons.values(), key=lambda c: (c.boost_only, -c.amount)
        )

    def clip(self, offer: Coupon) -> None:
        request = ClipRequest(coupon_id=offer.id)
        try:
            response = self.browser.api(
                "POST",
                CLIP_API,
                data=request.model_dump(mode="json", by_alias=True),
                call_origin=CLIP_CALL_ORIGIN,
            )
        except Exception as e:
            raise ClipError(offer) from e
        if response.ok:
            return
        code = self.error_code(response)
        if code == ALREADY_CLIPPED:
            # The coupon list can be out of date
            raise OfferUnavailable(offer, message="already clipped")
        if code == CARD_FULL:
            raise ClipLimitReached(
                message=self.error_summary(response) or None
            )
        if response.status == 401:
            raise NotSignedIn(self.account)
        if response.status in {403, 429}:
            raise BrowserSessionError(
                message=(
                    f"{self.store.name} refused requests"
                    f" ({self.error_summary(response)}). Try again later."
                )
            )
        if code in UNAVAILABLE or (
            offer.boost_only and 400 <= response.status < 500
        ):
            raise OfferUnavailable(offer, message=self.error_summary(response))
        raise ClipError(offer, message=self.error_summary(response))

    @staticmethod
    def _error(response: ApiResponse) -> ApiErrorResponse | None:
        try:
            return ApiErrorResponse.model_validate(response.json())
        except (ValueError, ValidationError):
            return None

    @classmethod
    def error_code(cls, response: ApiResponse) -> str | None:
        error = cls._error(response)
        return error.errors.code if error else None

    @classmethod
    def error_summary(cls, response: ApiResponse) -> str:
        if not response.status:
            return f"request failed: {response.text[:200]}"
        summary = f"HTTP {response.status}"
        if (error := cls._error(response)) and (
            details := ": ".join(
                str(d) for d in (error.errors.code, error.errors.reason) if d
            )
        ):
            return f"{summary} {details}"
        # Such as an HTML page from bot protection
        if text := " ".join(re.sub(r"<[^>]*>", " ", response.text).split()):
            summary += f" {text[:120]}"
        return summary
