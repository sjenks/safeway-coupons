from __future__ import annotations

import json
import logging
import sys
from collections import defaultdict
from pathlib import Path
from typing import TYPE_CHECKING, Any
from unittest.mock import MagicMock, PropertyMock, call, patch

import pytest
from patchright.sync_api import TimeoutError as PlaywrightTimeoutError

from safeway_coupons.brands import Brand
from safeway_coupons.browser import BrowserSession
from safeway_coupons.console import MAIN_LOGGER
from safeway_coupons.errors import (
    BrowserSessionError,
    MultiFactorAuthenticationRequired,
    NotSignedIn,
)
from safeway_coupons.kroger.browser import (
    FETCH_SCRIPT,
    FETCH_TIMEOUT_MS,
    ApiResponse,
    KrogerBrowserSession,
)
from safeway_coupons.kroger.client import CLIP_API

if TYPE_CHECKING:
    from collections.abc import Iterator

    from safeway_coupons.account import Account

COUPONS_URL = "https://www.fredmeyer.com/savings/cl/coupons/"
PREFERENCES_PATH = "/atlas/v1/modality/preferences?filter.restrictLafToFc=true"
LAF_OBJECT = [
    {
        "modality": {"type": "PICKUP", "handoffLocation": {"storeId": "123"}},
        "sources": [{"storeId": "123", "facilityId": "456"}],
    }
]


@pytest.fixture
def page() -> MagicMock:
    page = MagicMock(name="page")
    page.url = COUPONS_URL
    page.context.cookies.return_value = []
    # A separate locator for each selector
    locators: defaultdict[str, MagicMock] = defaultdict(MagicMock)
    page.locator.side_effect = lambda selector: locators[selector]
    page.locators = locators
    locators[".CouponActionButton"].evaluate_all.return_value = []
    # The page doesn't say there are no coupons
    page.get_by_text.return_value.filter.return_value.count.return_value = 0
    page.title.return_value = "Digital Coupons"
    page.get_by_role.return_value.count.return_value = 0
    # The authentication state is unavailable
    page.evaluate.return_value = {"status": 404, "text": ""}
    return page


@pytest.fixture
def sign_in_page(page: MagicMock) -> MagicMock:
    """A page where opening the sign in page redirects to its form."""

    def _goto(*_: Any, **__: Any) -> None:
        page.url = "https://login.kroger.com/signin"

    page.goto.side_effect = _goto
    page.locators["#signInName"].is_visible.return_value = True
    errors = page.locators[".error.pageLevel, .error.itemLevel"]
    errors.filter.return_value.all_inner_texts.return_value = []
    return page


@pytest.fixture
def patch_page(page: MagicMock) -> Iterator[None]:
    with patch.object(
        KrogerBrowserSession,
        "page",
        new_callable=PropertyMock,
        return_value=page,
    ):
        yield


@pytest.fixture
def session(kroger_account: Account, patch_page: None) -> KrogerBrowserSession:
    return KrogerBrowserSession(account=kroger_account)


@pytest.fixture
def headed_session(
    kroger_account: Account, patch_page: None
) -> KrogerBrowserSession:
    return KrogerBrowserSession(account=kroger_account, headless=False)


def set_buttons(page: MagicMock, texts: list[str]) -> None:
    page.locators[".CouponActionButton"].evaluate_all.return_value = texts


def set_cookies(page: MagicMock, **cookies: str) -> None:
    page.context.cookies.return_value = [
        {"name": name, "value": value, "domain": ".fredmeyer.com"}
        for name, value in cookies.items()
    ]


def fetch_result(status: int, body: Any) -> dict[str, Any]:
    text = body if isinstance(body, str) else json.dumps(body)
    return {"status": status, "text": text}


def preferences_body(laf_object: Any = LAF_OBJECT) -> dict[str, Any]:
    return {"data": {"modalityPreferences": {"lafObject": laf_object}}}


# ApiResponse


@pytest.mark.parametrize(
    ("status", "ok"),
    [
        (199, False),
        (200, True),
        (204, True),
        (299, True),
        (300, False),
        (401, False),
        (422, False),
        (500, False),
    ],
)
def test_api_response_ok(status: int, *, ok: bool) -> None:
    assert ApiResponse(status=status, text="").ok is ok


def test_api_response_json() -> None:
    assert ApiResponse(status=200, text='{"a": [1]}').json() == {"a": [1]}
    assert ApiResponse(status=200, text="").json() is None
    with pytest.raises(json.JSONDecodeError):
        ApiResponse(status=200, text="<html>").json()


# Session properties


def test_session_properties(session: KrogerBrowserSession) -> None:
    assert session.coupons_url == COUPONS_URL
    assert session.state_subdir == Path("accounts", "ness", "browser-chrome")
    assert session.store_headers == {}


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        pytest.param(COUPONS_URL, True, id="coupons"),
        pytest.param("https://www.fredmeyer.com/", True, id="home"),
        pytest.param(
            "https://login.kroger.com/eciamp.onmicrosoft.com/signin",
            False,
            id="sign_in",
        ),
        pytest.param("https://www.qfc.com/", False, id="other_store"),
        pytest.param("about:blank", False, id="blank"),
    ],
)
def test_on_store_site(
    session: KrogerBrowserSession, page: MagicMock, url: str, *, expected: bool
) -> None:
    page.url = url
    assert session.on_store_site() is expected


# Sign in state


@pytest.mark.parametrize(
    ("texts", "cookie", "expected"),
    [
        pytest.param(["Clip", "Clip"], None, True, id="clip"),
        pytest.param(["Unclip", "Clip"], None, True, id="unclip"),
        pytest.param([" CLIP "], "no", True, id="clip_case"),
        pytest.param(
            ["Sign In To Clip", "Sign In To Clip"],
            "yes",
            False,
            id="signed_out_buttons",
        ),
        pytest.param([], "yes", True, id="cookie_yes"),
        pytest.param([], "True", True, id="cookie_true"),
        pytest.param([], "1", True, id="cookie_1"),
        pytest.param([], "", False, id="cookie_empty"),
        pytest.param([], None, False, id="no_cookie"),
        pytest.param(["Loading"], "yes", True, id="unknown_buttons_cookie"),
        pytest.param(["Loading"], None, False, id="unknown_buttons"),
    ],
)
def test_is_signed_in(
    session: KrogerBrowserSession,
    page: MagicMock,
    texts: list[str],
    cookie: str | None,
    *,
    expected: bool,
) -> None:
    set_buttons(page, texts)
    if cookie is not None:
        set_cookies(page, loggedIn=cookie)
    assert session.is_signed_in() is expected


def test_is_signed_in_buttons_unavailable(
    session: KrogerBrowserSession, page: MagicMock
) -> None:
    page.locators[
        ".CouponActionButton"
    ].evaluate_all.side_effect = RuntimeError(
        "Execution context was destroyed"
    )
    set_cookies(page, loggedIn="yes")
    assert session.coupon_button_texts() == []
    assert session.is_signed_in() is True


# API requests


def test_api_headers(session: KrogerBrowserSession, page: MagicMock) -> None:
    session.store_headers = {
        "x-laf-object": "[]",
        "x-modality": '{"type":"PICKUP"}',
        "x-facility-id": "456",
    }
    assert session.api_headers() == {
        "accept": "application/json, text/plain, */*",
        "x-laf-object": "[]",
        "x-modality": '{"type":"PICKUP"}',
        "x-facility-id": "456",
        "x-kroger-channel": "WEB",
    }
    assert session.api_headers(json_body=True)["content-type"] == (
        "application/json"
    )
    page.evaluate.assert_not_called()


def test_api_headers_channel_once(session: KrogerBrowserSession) -> None:
    # A recorded value may read "WEB, WEB", since the site sets it twice
    session.store_headers = {
        "x-laf-object": "[]",
        "x-kroger-channel": "WEB, WEB",
    }
    headers = session.api_headers(json_body=True)
    assert [k for k in headers if k.lower() == "x-kroger-channel"] == [
        "x-kroger-channel"
    ]
    assert headers["x-kroger-channel"] == "WEB"


def test_api_headers_looks_up_store(
    session: KrogerBrowserSession, page: MagicMock
) -> None:
    session.store_headers = {"x-modality": '{"type":"PICKUP"}'}
    page.evaluate.return_value = fetch_result(200, preferences_body())
    laf_object = json.dumps(LAF_OBJECT, separators=(",", ":"))
    headers = session.api_headers()
    assert headers["x-laf-object"] == laf_object
    assert headers["x-modality"] == '{"type":"PICKUP"}'
    assert headers["x-kroger-channel"] == "WEB"
    page.evaluate.assert_called_once_with(
        FETCH_SCRIPT,
        {
            "url": f"https://www.fredmeyer.com{PREFERENCES_PATH}",
            "method": "POST",
            "headers": {
                "accept": "application/json, text/plain, */*",
                "content-type": "application/json",
                "x-kroger-channel": "WEB",
            },
            "body": "{}",
            "timeout": FETCH_TIMEOUT_MS,
        },
    )
    # The store is looked up once
    assert session.store_headers["x-laf-object"] == laf_object
    session.api_headers()
    page.evaluate.assert_called_once()


@pytest.mark.parametrize(
    "result",
    [
        pytest.param(
            fetch_result(200, {"data": {"modalityPreferences": {}}}),
            id="no_laf_object",
        ),
        pytest.param(fetch_result(200, preferences_body(None)), id="null"),
        pytest.param(fetch_result(200, preferences_body([])), id="empty"),
        pytest.param(fetch_result(200, {"data": None}), id="no_data"),
        pytest.param(fetch_result(200, "<html>"), id="not_json"),
        pytest.param(fetch_result(200, ""), id="empty_body"),
        pytest.param(fetch_result(500, preferences_body()), id="http_error"),
    ],
)
def test_fetch_store_headers_error(
    session: KrogerBrowserSession, page: MagicMock, result: dict[str, Any]
) -> None:
    page.evaluate.return_value = result
    with pytest.raises(BrowserSessionError) as exc_info:
        session.fetch_store_headers()
    assert str(exc_info.value) == (
        f"Unable to determine the selected store (HTTP {result['status']})."
        " Choose a store on https://www.fredmeyer.com/"
        " with --login-only --no-headless."
    )


def test_api_headers_store_lookup_error(
    session: KrogerBrowserSession, page: MagicMock
) -> None:
    page.evaluate.return_value = fetch_result(401, "")
    with pytest.raises(BrowserSessionError, match="selected store"):
        session.api_headers()
    assert session.store_headers == {}


def test_fetch(session: KrogerBrowserSession, page: MagicMock) -> None:
    page.evaluate.return_value = fetch_result(200, {"ok": True})
    with patch.object(session, "load_coupons_page") as load_coupons_page:
        response = session.fetch(
            "GET", "/atlas/v1/test?a=1", headers={"accept": "*/*"}
        )
    assert response == ApiResponse(status=200, text='{"ok": true}')
    page.evaluate.assert_called_once_with(
        FETCH_SCRIPT,
        {
            "url": "https://www.fredmeyer.com/atlas/v1/test?a=1",
            "method": "GET",
            "headers": {"accept": "*/*"},
            "body": None,
            "timeout": FETCH_TIMEOUT_MS,
        },
    )
    load_coupons_page.assert_not_called()


def test_fetch_returns_to_store_site(
    session: KrogerBrowserSession, page: MagicMock
) -> None:
    page.url = "https://login.kroger.com/signin"
    page.evaluate.return_value = fetch_result(200, "")
    with patch.object(session, "load_coupons_page") as load_coupons_page:
        session.fetch("GET", "/atlas/v1/test")
    load_coupons_page.assert_called_once_with()


def test_api_json_body(session: KrogerBrowserSession, page: MagicMock) -> None:
    session.store_headers = {"x-laf-object": "[]"}
    page.evaluate.return_value = fetch_result(200, "")
    response = session.api(
        "POST", CLIP_API, data={"action": "CLIP", "couponId": "1"}
    )
    assert response.ok
    page.evaluate.assert_called_once_with(
        FETCH_SCRIPT,
        {
            "url": f"https://www.fredmeyer.com{CLIP_API}",
            "method": "POST",
            "headers": {
                "accept": "application/json, text/plain, */*",
                "x-laf-object": "[]",
                "x-kroger-channel": "WEB",
                "content-type": "application/json",
            },
            "body": '{"action": "CLIP", "couponId": "1"}',
            "timeout": FETCH_TIMEOUT_MS,
        },
    )


def test_api_get(kroger_account: Account, page: MagicMock) -> None:
    page.url = "https://www.qfc.com/savings/cl/coupons/"
    page.evaluate.return_value = fetch_result(401, "")
    with patch.object(
        KrogerBrowserSession,
        "page",
        new_callable=PropertyMock,
        return_value=page,
    ):
        kroger_account.brand = Brand.QFC
        session = KrogerBrowserSession(account=kroger_account)
        session.store_headers = {"x-laf-object": "[]"}
        response = session.api("GET", "/atlas/v1/test")
    assert response == ApiResponse(status=401, text="")
    page.evaluate.assert_called_once_with(
        FETCH_SCRIPT,
        {
            "url": "https://www.qfc.com/atlas/v1/test",
            "method": "GET",
            "headers": {
                "accept": "application/json, text/plain, */*",
                "x-laf-object": "[]",
                "x-kroger-channel": "WEB",
            },
            "body": None,
            "timeout": FETCH_TIMEOUT_MS,
        },
    )


# Store context recorded from the page's own requests


def page_handlers(
    kroger_account: Account,
) -> tuple[KrogerBrowserSession, MagicMock, dict[str, Any]]:
    """Return a session, its page, and the page's event handlers."""
    base_page = MagicMock(name="page")
    with patch.object(
        BrowserSession,
        "page",
        new_callable=PropertyMock,
        return_value=base_page,
    ):
        session = KrogerBrowserSession(account=kroger_account)
        assert session.page is base_page
    handlers = {c.args[0]: c.args[1] for c in base_page.on.call_args_list}
    assert set(handlers) == {"framenavigated", "request", "response"}
    return session, base_page, handlers


def request(url: str, **headers: str) -> MagicMock:
    return MagicMock(url=url, headers=headers)


def test_page_records_store_headers(kroger_account: Account) -> None:
    session, _, handlers = page_handlers(kroger_account)
    on_request = handlers["request"]
    on_request(
        request(
            "https://www.fredmeyer.com/atlas/v1/product/v2/products",
            **{"x-modality": "M1", "x-kroger-channel": "WEB, WEB"},
        )
    )
    assert session.store_headers == {"x-modality": "M1"}
    on_request(
        request(
            "https://www.fredmeyer.com/atlas/v1/savings-coupons/v2/coupons",
            **{
                "x-laf-object": "[]",
                "x-modality": "M2",
                "x-modality-type": "PICKUP",
                "x-facility-id": "456",
                "x-geo-location-v1": "geo",
                "x-kroger-channel": "WEB, WEB",
                "cookie": "secret",
                "user-agent": "Chrome",
            },
        )
    )
    expected = {
        "x-laf-object": "[]",
        "x-modality": "M2",
        "x-modality-type": "PICKUP",
        "x-facility-id": "456",
        "x-geo-location-v1": "geo",
    }
    assert session.store_headers == expected
    # Requests outside the API, or without store headers, are ignored
    on_request(
        request(
            "https://www.fredmeyer.com/content/v1/x", **{"x-modality": "M3"}
        )
    )
    on_request(request("https://www.fredmeyer.com/atlas/v1/x"))
    assert session.store_headers == expected


def test_page_logs(
    caplog: pytest.LogCaptureFixture, kroger_account: Account
) -> None:
    caplog.set_level(logging.DEBUG, logger=MAIN_LOGGER)
    session, base_page, handlers = page_handlers(kroger_account)
    handlers["request"](
        request(
            "https://www.fredmeyer.com/atlas/v1/savings-coupons/v2/coupons",
            **{"x-laf-object": "[]"},
        )
    )
    assert session.store_headers == {"x-laf-object": "[]"}
    base_page.main_frame.url = COUPONS_URL
    handlers["framenavigated"](base_page.main_frame)
    handlers["framenavigated"](MagicMock(name="iframe", url="about:blank"))
    assert caplog.messages == [
        "Recorded store context from the page",
        f"Navigated: {COUPONS_URL}",
    ]


# Loading the coupons page


def test_enter_loads_coupons_page(session: KrogerBrowserSession) -> None:
    with (
        patch.object(session, "load_coupons_page") as load_coupons_page,
        patch.object(session, "close") as close,
    ):
        assert session.__enter__() is session
    load_coupons_page.assert_called_once_with()
    close.assert_not_called()


def test_enter_closes_on_error(session: KrogerBrowserSession) -> None:
    error = BrowserSessionError(message="Unable to load coupons")
    with (
        patch.object(session, "load_coupons_page", side_effect=error),
        patch.object(
            KrogerBrowserSession, "__exit__", return_value=None
        ) as exit_,
        pytest.raises(BrowserSessionError) as exc_info,
    ):
        session.__enter__()
    assert exc_info.value is error
    # Closed with the error, so a screenshot is saved for it
    exit_.assert_called_once()
    assert error in exit_.call_args.args


def test_load_coupons_page_retries(
    session: KrogerBrowserSession, page: MagicMock
) -> None:
    page.goto.side_effect = [PlaywrightTimeoutError("timeout"), None, None]
    with patch.object(
        session, "wait_for_coupons", side_effect=[False, True]
    ) as wait_for_coupons:
        session.load_coupons_page()
    assert (
        page.goto.call_args_list
        == [call(COUPONS_URL, wait_until="domcontentloaded")] * 3
    )
    assert wait_for_coupons.call_count == 2


def test_load_coupons_page_fails(
    session: KrogerBrowserSession, page: MagicMock
) -> None:
    with (
        patch.object(session, "wait_for_coupons", return_value=False),
        pytest.raises(BrowserSessionError) as exc_info,
    ):
        session.load_coupons_page(attempts=2)
    assert page.goto.call_count == 2
    assert str(exc_info.value) == f"Unable to load coupons from {COUPONS_URL}"


def test_wait_for_coupons(
    session: KrogerBrowserSession, page: MagicMock
) -> None:
    set_buttons(page, ["Sign In To Clip"])
    assert session.wait_for_coupons() is True
    page.wait_for_timeout.assert_not_called()


def test_wait_for_coupons_none_shown(
    session: KrogerBrowserSession, page: MagicMock
) -> None:
    page.get_by_text.return_value.filter.return_value.count.return_value = 1
    assert session.wait_for_coupons() is True


def test_wait_for_coupons_polls(
    session: KrogerBrowserSession, page: MagicMock
) -> None:
    page.wait_for_timeout.side_effect = lambda _: set_buttons(page, ["Clip"])
    assert session.wait_for_coupons() is True
    page.wait_for_timeout.assert_called_once_with(1000)


def test_wait_for_coupons_timeout(
    session: KrogerBrowserSession, page: MagicMock
) -> None:
    assert session.wait_for_coupons(timeout=0) is False


def test_wait_for_sign_in(
    session: KrogerBrowserSession, page: MagicMock
) -> None:
    page.url = "https://login.kroger.com/signin"

    def _wait(timeout: float) -> None:
        page.url = COUPONS_URL

    page.wait_for_timeout.side_effect = _wait
    assert session.wait_for_sign_in(timeout=60) is True
    page.wait_for_timeout.assert_called_once_with(1000)
    page.wait_for_load_state.assert_called_once_with("domcontentloaded")


def test_wait_for_sign_in_slow_load(
    session: KrogerBrowserSession, page: MagicMock
) -> None:
    page.wait_for_load_state.side_effect = PlaywrightTimeoutError("slow")
    assert session.wait_for_sign_in(timeout=60) is True


def test_wait_for_sign_in_timeout(
    session: KrogerBrowserSession, page: MagicMock
) -> None:
    page.url = "https://login.kroger.com/signin"
    assert session.wait_for_sign_in(timeout=0) is False


# Signing in


def test_sign_in_already_signed_in(
    caplog: pytest.LogCaptureFixture,
    session: KrogerBrowserSession,
    page: MagicMock,
) -> None:
    set_buttons(page, ["Clip"])
    session.sign_in()
    session.sign_in(check=True)
    page.goto.assert_not_called()
    assert caplog.messages.count("Already signed in") == 2


def test_sign_in_check_signed_out(
    kroger_account: Account, session: KrogerBrowserSession, page: MagicMock
) -> None:
    set_buttons(page, ["Sign In To Clip"])
    with pytest.raises(NotSignedIn) as exc_info:
        session.sign_in(check=True)
    assert exc_info.value.account == kroger_account
    page.goto.assert_not_called()


def test_sign_in_no_password_headless(
    session: KrogerBrowserSession, sign_in_page: MagicMock, page: MagicMock
) -> None:
    session.account.password = None
    with pytest.raises(BrowserSessionError, match="no password configured"):
        session.sign_in()
    page.locators["#signInName"].fill.assert_not_called()


def test_sign_in(
    session: KrogerBrowserSession, sign_in_page: MagicMock, page: MagicMock
) -> None:
    page.locators["#kr_remember_me_adi_true"].is_checked.return_value = False
    with (
        patch.object(
            session, "is_signed_in", side_effect=[False, True]
        ) as is_signed_in,
        patch.object(
            session, "wait_for_sign_in", return_value=True
        ) as wait_for_sign_in,
        patch.object(session, "load_coupons_page") as load_coupons_page,
    ):
        session.sign_in()
    page.goto.assert_called_once_with(
        "https://www.fredmeyer.com/signin?redirectUrl=/savings/cl/coupons/",
        wait_until="domcontentloaded",
    )
    page.locators["#signInName"].fill.assert_called_once_with(
        "ness@onett.example"
    )
    page.locators["#kr_remember_me_adi_true"].check.assert_called_once_with(
        timeout=5000
    )
    page.locators["#password"].fill.assert_called_once_with("pk_fire")
    page.locators["button#continue"].click.assert_called_once_with(
        no_wait_after=True
    )
    wait_for_sign_in.assert_called_once_with(timeout=60)
    load_coupons_page.assert_called_once_with()
    assert is_signed_in.call_count == 2


def test_sign_in_remember_me_already_checked(
    session: KrogerBrowserSession, page: MagicMock
) -> None:
    page.locators["#kr_remember_me_adi_true"].is_checked.return_value = True
    session.check_remember_me()
    page.locators["#kr_remember_me_adi_true"].check.assert_not_called()


def test_sign_in_remember_me_hidden(
    session: KrogerBrowserSession, page: MagicMock
) -> None:
    checkbox = page.locators["#kr_remember_me_adi_true"]
    checkbox.is_checked.return_value = False
    checkbox.check.side_effect = PlaywrightTimeoutError("not visible")
    session.check_remember_me()
    page.locators[
        "label[for='kr_remember_me_adi_true']"
    ].click.assert_called_once_with(timeout=5000)


def test_sign_in_not_completed(
    session: KrogerBrowserSession, sign_in_page: MagicMock, page: MagicMock
) -> None:
    with (
        patch.object(session, "is_signed_in", return_value=False),
        patch.object(session, "wait_for_sign_in", return_value=True),
        patch.object(session, "load_coupons_page"),
        pytest.raises(BrowserSessionError, match="Sign in did not complete"),
    ):
        session.sign_in()


def test_sign_in_error_shown(
    session: KrogerBrowserSession, sign_in_page: MagicMock, page: MagicMock
) -> None:
    errors = page.locators[".error.pageLevel, .error.itemLevel"]
    errors.filter.return_value.all_inner_texts.return_value = [
        " Your email or password is incorrect. ",
        "",
    ]
    with (
        patch.object(session, "is_signed_in", return_value=False),
        pytest.raises(BrowserSessionError) as exc_info,
    ):
        session.sign_in()
    assert str(exc_info.value) == (
        "Sign in failed: Your email or password is incorrect."
    )


def test_sign_in_verification_needed_headless(
    session: KrogerBrowserSession, sign_in_page: MagicMock, page: MagicMock
) -> None:
    with (
        patch.object(session, "is_signed_in", return_value=False),
        patch.object(session, "wait_for_sign_in", return_value=False),
        pytest.raises(MultiFactorAuthenticationRequired),
    ):
        session.sign_in()


def test_sign_in_headed_without_password(
    headed_session: KrogerBrowserSession,
    sign_in_page: MagicMock,
    page: MagicMock,
) -> None:
    headed_session.account.password = None
    with (
        patch.object(
            headed_session, "is_signed_in", side_effect=[False, True]
        ),
        patch.object(
            headed_session, "wait_for_sign_in", return_value=True
        ) as wait_for_sign_in,
        patch.object(headed_session, "load_coupons_page"),
    ):
        headed_session.sign_in()
    page.locators["#signInName"].fill.assert_called_once_with(
        "ness@onett.example"
    )
    page.locators["#password"].fill.assert_not_called()
    page.locators["#password"].click.assert_called_once_with()
    page.locators["button#continue"].click.assert_not_called()
    # Allow time to type a password
    wait_for_sign_in.assert_called_once_with(timeout=300)


def test_sign_in_remember_me_missing(
    session: KrogerBrowserSession, page: MagicMock
) -> None:
    page.locators["#kr_remember_me_adi_true"].count.return_value = 0
    session.check_remember_me()
    page.locators["#kr_remember_me_adi_true"].check.assert_not_called()


def test_sign_in_remember_me_error(
    caplog: pytest.LogCaptureFixture,
    session: KrogerBrowserSession,
    page: MagicMock,
) -> None:
    caplog.set_level(logging.DEBUG, logger=MAIN_LOGGER)
    checkbox = page.locators["#kr_remember_me_adi_true"]
    checkbox.count.side_effect = RuntimeError("Element is detached")
    session.check_remember_me()
    assert (
        "Unable to check keep me signed in: Element is detached"
        in caplog.messages
    )


@pytest.mark.parametrize(
    ("completed", "error"),
    [
        pytest.param(True, None, id="completed"),
        pytest.param(False, "Sign in was not completed", id="not_completed"),
    ],
)
def test_sign_in_verification_code_headed(
    monkeypatch: pytest.MonkeyPatch,
    headed_session: KrogerBrowserSession,
    sign_in_page: MagicMock,
    *,
    completed: bool,
    error: str | None,
) -> None:
    monkeypatch.setattr(sys, "stdin", MagicMock(isatty=lambda: True))
    mock_input = MagicMock(return_value="")
    monkeypatch.setattr("builtins.input", mock_input)
    with (
        patch.object(
            headed_session, "is_signed_in", side_effect=[False, True]
        ),
        patch.object(headed_session, "sign_in_error", return_value=None),
        patch.object(
            headed_session, "wait_for_sign_in", side_effect=[False, completed]
        ) as wait_for_sign_in,
        patch.object(headed_session, "load_coupons_page"),
    ):
        if error:
            with pytest.raises(BrowserSessionError, match=error):
                headed_session.sign_in()
        else:
            headed_session.sign_in()
    mock_input.assert_called_once()
    assert wait_for_sign_in.call_args_list == [
        call(timeout=60),
        call(timeout=60),
    ]


def test_sign_in_verification_code_no_terminal(
    monkeypatch: pytest.MonkeyPatch,
    headed_session: KrogerBrowserSession,
    sign_in_page: MagicMock,
) -> None:
    monkeypatch.setattr(sys, "stdin", MagicMock(isatty=lambda: False))
    mock_input = MagicMock(return_value="")
    monkeypatch.setattr("builtins.input", mock_input)
    with (
        patch.object(headed_session, "is_signed_in", return_value=False),
        patch.object(headed_session, "sign_in_error", return_value=None),
        patch.object(headed_session, "wait_for_sign_in", return_value=False),
        pytest.raises(MultiFactorAuthenticationRequired),
    ):
        headed_session.sign_in()
    mock_input.assert_not_called()


def test_sign_in_without_form(
    session: KrogerBrowserSession, page: MagicMock
) -> None:
    # The site remembers the sign in, and returns without showing its form
    set_buttons(page, ["Clip"])
    with patch.object(session, "is_signed_in", side_effect=[False, True]):
        session.sign_in()
    page.goto.assert_called_once()
    page.locators["#signInName"].fill.assert_not_called()


def test_sign_in_form_not_loaded(
    session: KrogerBrowserSession, sign_in_page: MagicMock
) -> None:
    sign_in_page.locators["#signInName"].is_visible.return_value = False
    with pytest.raises(BrowserSessionError, match="Sign in page didn't load"):
        session.sign_in()


def test_access_denied(session: KrogerBrowserSession, page: MagicMock) -> None:
    page.title.return_value = "Access Denied"
    with pytest.raises(
        BrowserSessionError, match="Fred Meyer denied access to"
    ):
        session.load_coupons_page()
    page.goto.assert_called_once()


@pytest.mark.parametrize("authenticated", [True, False])
def test_authentication_state(
    session: KrogerBrowserSession, page: MagicMock, *, authenticated: bool
) -> None:
    # The site's own state is used over what the buttons show
    set_buttons(page, ["Sign In To Clip" if authenticated else "Clip"])
    page.evaluate.return_value = fetch_result(
        200, {"authenticated": authenticated}
    )
    assert session.is_signed_in() is authenticated


def test_sign_in_no_loyalty_card(
    session: KrogerBrowserSession, page: MagicMock
) -> None:
    page.evaluate.return_value = fetch_result(
        200, {"authenticated": True, "userInfo": {"hasLoyaltyCard": False}}
    )
    with pytest.raises(BrowserSessionError, match="has no loyalty card"):
        session.sign_in()


@pytest.mark.parametrize(
    ("status", "loaded"), [(None, True), (200, True), (403, False)]
)
def test_wait_for_coupons_none_shown_status(
    session: KrogerBrowserSession,
    page: MagicMock,
    status: int | None,
    *,
    loaded: bool,
) -> None:
    # The page also says there are no coupons if its request failed
    page.get_by_text.return_value.filter.return_value.count.return_value = 1
    session.coupons_status = status
    assert session.wait_for_coupons() is loaded
