from __future__ import annotations

import itertools
from typing import TYPE_CHECKING, Any, NoReturn
from unittest.mock import PropertyMock, patch

import pytest

from safeway_coupons.account import Account, EmailConfig, NotifyConfig
from safeway_coupons.brands import Brand
from safeway_coupons.kroger.browser import KrogerBrowserSession
from safeway_coupons.kroger.client import KrogerClient
from safeway_coupons.models.fields import Password

from .utils import FakeKrogerSite, KrogerBrowserMock

if TYPE_CHECKING:
    from collections.abc import Iterator

    from safeway_coupons.kroger.browser import ApiResponse


def _no_browser() -> NoReturn:
    pytest.fail("Unit tests must not start a browser")


@pytest.fixture(autouse=True)
def no_browser_launch() -> Iterator[None]:
    """Fail any test that would start a real browser."""
    with patch.object(
        KrogerBrowserSession,
        "browser_context",
        new_callable=PropertyMock,
        side_effect=_no_browser,
    ):
        yield


@pytest.fixture(autouse=True)
def fake_clock() -> Iterator[None]:
    """Advance a second each time the browser session checks the time.

    Mock pages don't really wait, so polling for something which never
    happens would otherwise spin until the real timeout.
    """
    clock = itertools.count()
    with patch("safeway_coupons.kroger.browser.time") as mock_time:
        mock_time.monotonic.side_effect = lambda: float(next(clock))
        yield


@pytest.fixture
def kroger_account() -> Account:
    return Account(
        name="ness",
        brand=Brand.FredMeyer,
        username="ness@onett.example",
        password=Password.encode("pk_fire"),
        notify=NotifyConfig(
            email=EmailConfig(
                to="ness@onett.example", mail_from="ness@onett.example"
            )
        ),
    )


@pytest.fixture
def kroger_site() -> FakeKrogerSite:
    return FakeKrogerSite()


@pytest.fixture
def mock_kroger_browser(
    kroger_site: FakeKrogerSite,
) -> Iterator[KrogerBrowserMock]:
    """Patch the browser session to use `kroger_site` without a browser."""
    sessions: list[KrogerBrowserSession] = []

    def _enter(self: KrogerBrowserSession) -> KrogerBrowserSession:
        sessions.append(self)
        return self

    def _api(
        self: KrogerBrowserSession,
        method: str,
        path: str,
        *,
        data: Any = None,
        call_origin: str | None = None,
    ) -> ApiResponse:
        return kroger_site.api(method, path, data=data)

    with (
        patch.object(
            KrogerBrowserSession,
            "__enter__",
            autospec=True,
            side_effect=_enter,
        ) as enter,
        # Called by close() too. Return None so exceptions aren't suppressed
        patch.object(
            KrogerBrowserSession, "__exit__", autospec=True, return_value=None
        ) as exit_,
        patch.object(
            KrogerBrowserSession, "sign_in", autospec=True
        ) as sign_in,
        patch.object(
            KrogerBrowserSession, "api", autospec=True, side_effect=_api
        ) as api,
    ):
        yield KrogerBrowserMock(
            enter=enter,
            exit=exit_,
            sign_in=sign_in,
            api=api,
            sessions=sessions,
        )


@pytest.fixture
def kroger_client(
    kroger_account: Account, mock_kroger_browser: KrogerBrowserMock
) -> KrogerClient:
    return KrogerClient(kroger_account)
