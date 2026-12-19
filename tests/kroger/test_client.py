from __future__ import annotations

from typing import TYPE_CHECKING, Any, NoReturn
from unittest.mock import MagicMock, call

import pytest

from safeway_coupons.brands import Brand
from safeway_coupons.errors import (
    AuthenticationFailure,
    BrowserSessionError,
    ClipError,
    ClipLimitReached,
    MultiFactorAuthenticationRequired,
    NotSignedIn,
    OfferUnavailable,
)
from safeway_coupons.kroger import client as client_module
from safeway_coupons.kroger.browser import ApiResponse
from safeway_coupons.kroger.client import (
    CLIP_API,
    CLIP_CALL_ORIGIN,
    COUPONS_API,
    KrogerClient,
)
from safeway_coupons.kroger.models import Coupon
from safeway_coupons.stores import store_client, store_login

from .utils import (
    CARD_FULL_REASON,
    ApiRequest,
    FakeKrogerSite,
    KrogerBrowserMock,
    coupon,
    coupons_response,
    error_response,
    json_response,
    load_coupons,
)

if TYPE_CHECKING:
    from pathlib import Path

    from safeway_coupons.account import Account
    from safeway_coupons.kroger.browser import KrogerBrowserSession


def coupons(count: int, start: int = 0) -> list[dict[str, Any]]:
    return [coupon(str(i)) for i in range(start, start + count)]


def offer(coupon_id: str = "1") -> Coupon:
    return Coupon.model_validate(coupon(coupon_id))


# Listing coupons


def test_offers_query(
    kroger_client: KrogerClient, kroger_site: FakeKrogerSite
) -> None:
    kroger_site.coupons = coupons(3)
    with kroger_client as client:
        assert [o.id for o in client.offers()] == ["0", "1", "2"]
    assert kroger_site.requests == [
        ApiRequest(
            "GET",
            f"{COUPONS_API}?projections=coupons.compact"
            "&filter.status=unclipped&page.size=200&page.offset=0",
        )
    ]


def test_offers_pagination(
    kroger_client: KrogerClient, kroger_site: FakeKrogerSite
) -> None:
    kroger_site.coupons = coupons(450)
    with kroger_client as client:
        offers = client.offers()
    assert [o.id for o in offers] == [str(i) for i in range(450)]
    assert [r.param("page.offset") for r in kroger_site.list_requests] == [
        "0",
        "200",
        "400",
    ]
    for request in kroger_site.list_requests:
        assert request.param("page.size") == "200"
        assert [v for k, v in request.query if k == "filter.status"] == [
            "unclipped"
        ]


def test_offers_stop_when_has_more_false(
    kroger_client: KrogerClient, kroger_site: FakeKrogerSite
) -> None:
    kroger_site.coupons = coupons(400)
    with kroger_client as client:
        assert len(client.offers()) == 400
    # The second page is full, but the site says there are no more
    assert len(kroger_site.list_requests) == 2


def test_offers_continue_without_has_more(
    kroger_client: KrogerClient, kroger_site: FakeKrogerSite
) -> None:
    kroger_site.coupons = coupons(400)
    kroger_site.send_has_more = False
    with kroger_client as client:
        assert len(client.offers()) == 400
    # Full pages continue until an empty (short) page
    assert [r.param("page.offset") for r in kroger_site.list_requests] == [
        "0",
        "200",
        "400",
    ]


def test_offers_stop_when_no_new_coupons(
    kroger_client: KrogerClient, kroger_site: FakeKrogerSite
) -> None:
    kroger_site.coupons = coupons(300)
    kroger_site.ignore_offset = True
    with kroger_client as client:
        offers = client.offers()
    assert [o.id for o in offers] == [str(i) for i in range(200)]
    assert len(kroger_site.list_requests) == 2


def test_offers_deduplicated(
    kroger_client: KrogerClient, kroger_site: FakeKrogerSite
) -> None:
    kroger_site.list_responses = [
        coupons_response(coupons(72), has_more=True),
        # Overlaps the first page
        coupons_response(coupons(72, start=70), offset=72, has_more=True),
        coupons_response(coupons(2, start=141), offset=144, has_more=False),
    ]
    with kroger_client as client:
        offers = client.offers()
    assert [o.id for o in offers] == [str(i) for i in range(143)]
    assert len(kroger_site.list_requests) == 3


def test_offers_max_pages(
    monkeypatch: pytest.MonkeyPatch,
    kroger_client: KrogerClient,
    kroger_site: FakeKrogerSite,
) -> None:
    monkeypatch.setattr(client_module, "MAX_PAGES", 3)
    kroger_site.coupons = coupons(1000)
    with kroger_client as client:
        assert len(client.offers()) == 600
    assert len(kroger_site.list_requests) == 3


def test_offers_sorted_by_amount(
    kroger_client: KrogerClient, kroger_site: FakeKrogerSite
) -> None:
    kroger_site.coupons = [
        coupon("a", 1),
        coupon("points", 500, title="Get 500 POINTS"),
        coupon("b", 2),
        coupon("c", 1),
        coupon("d", 0.5),
        coupon("percent", 50, title="Save 50%"),
        coupon("e", 2),
        coupon("clipped", 3, addedToCard=True),
    ]
    with kroger_client as client:
        offers = client.offers()
    # Most valuable first, in the site's order for equal amounts
    assert [o.id for o in offers] == [
        "b",
        "e",
        "a",
        "c",
        "d",
        "points",
        "percent",
    ]


def test_offers_log(
    caplog: pytest.LogCaptureFixture,
    kroger_client: KrogerClient,
    kroger_site: FakeKrogerSite,
) -> None:
    kroger_site.coupons = [
        coupon("1"),
        coupon("2", addedToCard=True),
        coupon("3"),
    ]
    with kroger_client as client:
        client.offers()
    assert (
        "Found 2 unclipped coupons, with 1 already clipped" in caplog.messages
    )


def test_offers_real_coupons(
    kroger_client: KrogerClient, kroger_site: FakeKrogerSite
) -> None:
    kroger_site.coupons = load_coupons()
    with kroger_client as client:
        offers = client.offers()
    assert [o.id for o in offers] == [
        "4259309",
        "4245886",
        "4245811",
        "4259689",
        "4257003",
        "4258683",
    ]


def test_offers_not_signed_in(
    kroger_account: Account,
    kroger_client: KrogerClient,
    kroger_site: FakeKrogerSite,
) -> None:
    kroger_site.list_responses = [
        error_response(
            401, "AUTH_REQUIRED", "The request must be authenticated"
        )
    ]
    with kroger_client as client, pytest.raises(NotSignedIn) as exc_info:
        client.offers()
    assert exc_info.value.account == kroger_account


@pytest.mark.parametrize(
    ("response", "message"),
    [
        pytest.param(
            error_response(500, "InternalError", "Something broke"),
            "Unable to list coupons: HTTP 500 InternalError: Something broke",
            id="500",
        ),
        pytest.param(
            ApiResponse(status=403, text="<html>Access Denied</html>"),
            "Unable to list coupons: HTTP 403 Access Denied",
            id="403_html",
        ),
        pytest.param(
            ApiResponse(status=410, text=""),
            "Unable to list coupons: HTTP 410",
            id="410_empty",
        ),
        pytest.param(
            error_response(429, reason="Too many requests"),
            "Unable to list coupons: HTTP 429 Too many requests",
            id="429_reason_only",
        ),
    ],
)
def test_offers_http_error(
    kroger_client: KrogerClient,
    kroger_site: FakeKrogerSite,
    response: ApiResponse,
    message: str,
) -> None:
    kroger_site.list_responses = [response]
    with (
        kroger_client as client,
        pytest.raises(BrowserSessionError) as exc_info,
    ):
        client.offers()
    assert str(exc_info.value) == message


@pytest.mark.parametrize(
    "response",
    [
        pytest.param(ApiResponse(status=200, text="<html>"), id="not_json"),
        pytest.param(ApiResponse(status=200, text=""), id="empty"),
        pytest.param(json_response(200, ["coupons"]), id="not_object"),
    ],
)
def test_offers_invalid_response(
    kroger_client: KrogerClient,
    kroger_site: FakeKrogerSite,
    response: ApiResponse,
) -> None:
    kroger_site.list_responses = [response]
    with (
        kroger_client as client,
        pytest.raises(BrowserSessionError) as exc_info,
    ):
        client.offers()
    assert str(exc_info.value) == "Unexpected coupon list response"
    assert exc_info.value.__cause__ is not None


def test_offers_skips_coupons_without_id(
    kroger_client: KrogerClient, kroger_site: FakeKrogerSite
) -> None:
    kroger_site.list_responses = [
        json_response(
            200, {"data": {"coupons": [{"title": "No ID"}, coupon("1")]}}
        )
    ]
    with kroger_client as client:
        assert [o.id for o in client.offers()] == ["1"]


def test_offers_boost_only_last(
    kroger_client: KrogerClient, kroger_site: FakeKrogerSite
) -> None:
    kroger_site.coupons = [
        coupon("boost", 5, specialSavings=[{"name": "BME"}]),
        coupon("points", 500, title="Get 500 POINTS"),
        coupon("dollar", 1),
    ]
    with kroger_client as client:
        offers = client.offers()
    assert [o.id for o in offers] == ["dollar", "points", "boost"]


# Clipping coupons


def test_clip(
    kroger_client: KrogerClient,
    kroger_site: FakeKrogerSite,
    mock_kroger_browser: KrogerBrowserMock,
) -> None:
    with kroger_client as client:
        client.clip(offer("4245811"))
    assert kroger_site.requests == [
        ApiRequest("POST", CLIP_API, {"action": "CLIP", "couponId": "4245811"})
    ]
    assert kroger_site.clipped_ids == ["4245811"]
    mock_kroger_browser.api.assert_called_once_with(
        mock_kroger_browser.session,
        "POST",
        CLIP_API,
        data={"action": "CLIP", "couponId": "4245811"},
        call_origin=CLIP_CALL_ORIGIN,
    )


@pytest.mark.parametrize(
    "response",
    [
        pytest.param(ApiResponse(status=200, text=""), id="200_empty"),
        pytest.param(json_response(200, {"data": {}}), id="200_json"),
        pytest.param(ApiResponse(status=204, text=""), id="204"),
    ],
)
def test_clip_ok(
    kroger_client: KrogerClient,
    kroger_site: FakeKrogerSite,
    response: ApiResponse,
) -> None:
    kroger_site.clip_responses["1"] = response
    with kroger_client as client:
        client.clip(offer())


@pytest.mark.parametrize(
    "response",
    [
        pytest.param(
            error_response(422, "CouponAlreadyAdded", "Already added"),
            id="object",
        ),
        pytest.param(
            json_response(422, {"errors": [{"code": "CouponAlreadyAdded"}]}),
            id="list",
        ),
    ],
)
def test_clip_already_clipped(
    kroger_client: KrogerClient,
    kroger_site: FakeKrogerSite,
    response: ApiResponse,
) -> None:
    kroger_site.clip_responses["1"] = response
    with kroger_client as client, pytest.raises(OfferUnavailable) as exc_info:
        client.clip(offer())
    assert exc_info.value.message == "already clipped"


@pytest.mark.parametrize(
    ("code", "boost_only"),
    [
        ("CouponNotAvailable", False),
        ("CouponExpired", False),
        ("CantLoadCoupon", False),
        ("SomethingElse", True),
    ],
)
def test_clip_unavailable(
    kroger_client: KrogerClient,
    kroger_site: FakeKrogerSite,
    code: str,
    *,
    boost_only: bool,
) -> None:
    kroger_site.clip_responses["1"] = error_response(422, code)
    special = [{"name": "BME"}] if boost_only else []
    coupon_offer = Coupon.model_validate(coupon("1", specialSavings=special))
    with kroger_client as client, pytest.raises(OfferUnavailable) as exc_info:
        client.clip(coupon_offer)
    assert exc_info.value.message == f"HTTP 422 {code}"


@pytest.mark.parametrize(
    "response",
    [
        pytest.param(
            error_response(422, "TooManyCouponsOnCard", CARD_FULL_REASON),
            id="object",
        ),
        pytest.param(
            json_response(
                422,
                {
                    "errors": [
                        {
                            "code": "TooManyCouponsOnCard",
                            "reason": CARD_FULL_REASON,
                        }
                    ]
                },
            ),
            id="list",
        ),
    ],
)
def test_clip_card_full(
    kroger_client: KrogerClient,
    kroger_site: FakeKrogerSite,
    response: ApiResponse,
) -> None:
    kroger_site.clip_responses["1"] = response
    with kroger_client as client, pytest.raises(ClipLimitReached) as exc_info:
        client.clip(offer())
    assert str(exc_info.value) == (
        "Coupon limit reached"
        f" (HTTP 422 TooManyCouponsOnCard: {CARD_FULL_REASON})"
    )


def test_clip_not_signed_in(
    kroger_account: Account,
    kroger_client: KrogerClient,
    kroger_site: FakeKrogerSite,
) -> None:
    kroger_site.clip_responses["1"] = error_response(
        401, "AUTH_REQUIRED", "The request must be authenticated"
    )
    with kroger_client as client, pytest.raises(NotSignedIn) as exc_info:
        client.clip(offer())
    assert exc_info.value.account == kroger_account
    assert (
        str(exc_info.value)
        == "Fred Meyer account ness@onett.example is not signed in"
    )


@pytest.mark.parametrize(
    ("response", "message"),
    [
        pytest.param(
            ApiResponse(status=403, text="<html>Access Denied</html>"),
            "Fred Meyer refused requests (HTTP 403 Access Denied)."
            " Try again later.",
            id="403",
        ),
        pytest.param(
            error_response(429, "TooManyRequests", "Slow down"),
            "Fred Meyer refused requests"
            " (HTTP 429 TooManyRequests: Slow down). Try again later.",
            id="429",
        ),
    ],
)
def test_clip_blocked(
    kroger_client: KrogerClient,
    kroger_site: FakeKrogerSite,
    response: ApiResponse,
    message: str,
) -> None:
    kroger_site.clip_responses["1"] = response
    with (
        kroger_client as client,
        pytest.raises(BrowserSessionError) as exc_info,
    ):
        client.clip(offer())
    assert str(exc_info.value) == message


@pytest.mark.parametrize(
    ("response", "summary"),
    [
        pytest.param(
            error_response(400, "BadRequest", "Invalid coupon"),
            "HTTP 400 BadRequest: Invalid coupon",
            id="400",
        ),
        pytest.param(
            error_response(404, "CouponNotFound"),
            "HTTP 404 CouponNotFound",
            id="404",
        ),
        pytest.param(
            error_response(422, "InvalidCoupon", "Coupon is invalid"),
            "HTTP 422 InvalidCoupon: Coupon is invalid",
            id="422_other",
        ),
        pytest.param(
            error_response(500, "InternalError", "Something broke"),
            "HTTP 500 InternalError: Something broke",
            id="500",
        ),
        pytest.param(
            ApiResponse(status=503, text="<html>Unavailable</html>"),
            "HTTP 503 Unavailable",
            id="503_html",
        ),
    ],
)
def test_clip_error(
    kroger_client: KrogerClient,
    kroger_site: FakeKrogerSite,
    response: ApiResponse,
    summary: str,
) -> None:
    kroger_site.clip_responses["1"] = response
    with kroger_client as client, pytest.raises(ClipError) as exc_info:
        client.clip(offer())
    assert exc_info.value.message == summary
    assert str(exc_info.value) == (
        f"Clip error for Coupon 1: [Test Brand] Save $1.00 on Test Food"
        f" ({summary})"
    )


def test_clip_browser_error(
    kroger_client: KrogerClient, mock_kroger_browser: KrogerBrowserMock
) -> None:
    error = BrowserSessionError(message="Target page has been closed")
    mock_kroger_browser.api.side_effect = error
    coupon_offer = offer()
    with kroger_client as client, pytest.raises(ClipError) as exc_info:
        client.clip(coupon_offer)
    assert exc_info.value.offer is coupon_offer
    assert exc_info.value.__cause__ is error
    assert str(exc_info.value) == (
        "Clip error for Coupon 1: [Test Brand] Save $1.00 on Test Food"
        " (Target page has been closed)"
    )


# Signing in and the browser session


def test_context_manager(
    kroger_account: Account,
    kroger_client: KrogerClient,
    mock_kroger_browser: KrogerBrowserMock,
) -> None:
    with pytest.raises(RuntimeError, match="must be used as a context"):
        _ = kroger_client.browser
    with kroger_client as client:
        assert client is kroger_client
        session = mock_kroger_browser.session
        assert client.browser is session
        assert session.account == kroger_account
        assert session.account.brand == Brand.FredMeyer
        assert session.headless is True
        mock_kroger_browser.enter.assert_called_once_with(session)
        mock_kroger_browser.sign_in.assert_called_once_with(session)
        mock_kroger_browser.exit.assert_not_called()
    mock_kroger_browser.exit.assert_called_once_with(session, None, None, None)
    with pytest.raises(RuntimeError, match="must be used as a context"):
        _ = kroger_client.browser


def test_context_manager_headed(
    kroger_account: Account, mock_kroger_browser: KrogerBrowserMock
) -> None:
    with KrogerClient(kroger_account, headless=False):
        assert mock_kroger_browser.session.headless is False


def test_context_manager_closes_on_error(
    kroger_client: KrogerClient, mock_kroger_browser: KrogerBrowserMock
) -> None:
    error = NotSignedIn(kroger_client.account)
    with pytest.raises(NotSignedIn) as exc_info, kroger_client:
        raise error
    assert exc_info.value is error
    mock_kroger_browser.exit.assert_called_once_with(
        mock_kroger_browser.session, None, None, None
    )


def test_context_manager_browser_start_error(
    kroger_account: Account,
    kroger_client: KrogerClient,
    mock_kroger_browser: KrogerBrowserMock,
    tmp_path: Path,
) -> None:
    screenshot = tmp_path / "screenshot.png"
    error = BrowserSessionError(
        message="Unable to load coupons", attachments=[screenshot]
    )

    def _enter(self: KrogerBrowserSession) -> NoReturn:
        mock_kroger_browser.sessions.append(self)
        raise error

    mock_kroger_browser.enter.side_effect = _enter
    with pytest.raises(AuthenticationFailure) as exc_info, kroger_client:
        pass
    assert type(exc_info.value) is AuthenticationFailure
    assert exc_info.value.account == kroger_account
    assert exc_info.value.attachments == [screenshot]
    assert exc_info.value.__cause__ is error
    mock_kroger_browser.sign_in.assert_not_called()
    # A session which fails to start closes itself
    mock_kroger_browser.exit.assert_not_called()


def _mfa_error(account: Account, attachments: list[Path]) -> Exception:
    error = BrowserSessionError(attachments=attachments)
    error.__cause__ = MultiFactorAuthenticationRequired(account)
    return error


def test_sign_in_mfa_required(
    kroger_account: Account,
    kroger_client: KrogerClient,
    mock_kroger_browser: KrogerBrowserMock,
    tmp_path: Path,
) -> None:
    screenshot = tmp_path / "screenshot.png"
    error = _mfa_error(kroger_account, [screenshot])
    mock_kroger_browser.sign_in.side_effect = error
    with (
        pytest.raises(MultiFactorAuthenticationRequired) as exc_info,
        kroger_client,
    ):
        pass
    assert exc_info.value is error.__cause__
    assert exc_info.value.attachments == [screenshot]
    assert exc_info.value.__suppress_context__ is True
    assert exc_info.value.__cause__ is None
    mock_kroger_browser.exit.assert_called_once()


def test_sign_in_authentication_failure_passthrough(
    kroger_account: Account,
    kroger_client: KrogerClient,
    mock_kroger_browser: KrogerBrowserMock,
) -> None:
    error = NotSignedIn(kroger_account)
    mock_kroger_browser.sign_in.side_effect = error
    with pytest.raises(NotSignedIn) as exc_info, kroger_client:
        pass
    assert exc_info.value is error
    mock_kroger_browser.exit.assert_called_once()


def test_sign_in_browser_error(
    kroger_account: Account,
    kroger_client: KrogerClient,
    mock_kroger_browser: KrogerBrowserMock,
    tmp_path: Path,
) -> None:
    screenshot = tmp_path / "screenshot.png"
    error = BrowserSessionError(
        message="Sign in failed: Wrong password", attachments=[screenshot]
    )
    mock_kroger_browser.sign_in.side_effect = error
    with pytest.raises(AuthenticationFailure) as exc_info, kroger_client:
        pass
    assert type(exc_info.value) is AuthenticationFailure
    assert exc_info.value.account == kroger_account
    assert exc_info.value.attachments == [screenshot]
    assert exc_info.value.__cause__ is error
    assert (
        str(exc_info.value)
        == "Authentication Failure (Sign in failed: Wrong password)"
    )
    mock_kroger_browser.exit.assert_called_once()


def test_sign_in_unexpected_error(
    kroger_account: Account,
    kroger_client: KrogerClient,
    mock_kroger_browser: KrogerBrowserMock,
) -> None:
    error = RuntimeError("boom")
    mock_kroger_browser.sign_in.side_effect = error
    with pytest.raises(AuthenticationFailure) as exc_info, kroger_client:
        pass
    assert type(exc_info.value) is AuthenticationFailure
    assert exc_info.value.attachments is None
    assert exc_info.value.__cause__ is error
    mock_kroger_browser.exit.assert_called_once()


def test_sign_in_interrupted(
    kroger_client: KrogerClient, mock_kroger_browser: KrogerBrowserMock
) -> None:
    mock_kroger_browser.sign_in.side_effect = KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt), kroger_client:
        pass
    mock_kroger_browser.exit.assert_called_once()


@pytest.mark.parametrize("dry_run", [False, True])
def test_login(
    kroger_account: Account,
    mock_kroger_browser: KrogerBrowserMock,
    *,
    dry_run: bool,
) -> None:
    KrogerClient(kroger_account, dry_run=dry_run).login()
    session = mock_kroger_browser.session
    assert mock_kroger_browser.sign_in.call_args_list == [
        call(session, check=dry_run)
    ]
    mock_kroger_browser.exit.assert_called_once_with(session, None, None, None)


def test_login_headed_waits_for_user(
    monkeypatch: pytest.MonkeyPatch,
    kroger_account: Account,
    mock_kroger_browser: KrogerBrowserMock,
) -> None:
    mock_input = MagicMock(return_value="")
    monkeypatch.setattr("builtins.input", mock_input)
    KrogerClient(kroger_account, headless=False).login()
    mock_input.assert_called_once()
    assert mock_kroger_browser.session.headless is False
    mock_kroger_browser.exit.assert_called_once()


def test_login_mfa_required(
    kroger_account: Account,
    mock_kroger_browser: KrogerBrowserMock,
    tmp_path: Path,
) -> None:
    screenshot = tmp_path / "screenshot.png"
    error = _mfa_error(kroger_account, [screenshot])
    mock_kroger_browser.sign_in.side_effect = error
    client = KrogerClient(kroger_account)
    with pytest.raises(MultiFactorAuthenticationRequired) as exc_info:
        client.login()
    assert exc_info.value is error.__cause__
    assert exc_info.value.attachments == [screenshot]
    mock_kroger_browser.exit.assert_called_once()


def test_login_not_signed_in(
    kroger_account: Account, mock_kroger_browser: KrogerBrowserMock
) -> None:
    error = NotSignedIn(kroger_account)
    mock_kroger_browser.sign_in.side_effect = error
    client = KrogerClient(kroger_account, dry_run=True)
    with pytest.raises(NotSignedIn) as exc_info:
        client.login()
    assert exc_info.value is error
    mock_kroger_browser.exit.assert_called_once()


def test_login_unexpected_error(
    kroger_account: Account, mock_kroger_browser: KrogerBrowserMock
) -> None:
    error = RuntimeError("boom")
    mock_kroger_browser.sign_in.side_effect = error
    client = KrogerClient(kroger_account)
    with pytest.raises(AuthenticationFailure) as exc_info:
        client.login()
    assert exc_info.value.__cause__ is error
    mock_kroger_browser.exit.assert_called_once()


@pytest.mark.parametrize("dry_run", [False, True])
def test_store_login(
    kroger_account: Account,
    mock_kroger_browser: KrogerBrowserMock,
    *,
    dry_run: bool,
) -> None:
    kroger_account.brand = Brand.QFC
    store_login(kroger_account, headless=True, dry_run=dry_run)
    session = mock_kroger_browser.session
    assert session.account.brand == Brand.QFC
    mock_kroger_browser.sign_in.assert_called_once_with(session, check=dry_run)


def test_store_client(kroger_account: Account) -> None:
    client = store_client(kroger_account, headless=False)
    assert isinstance(client, KrogerClient)
    assert client.account == kroger_account
    assert client.headless is False
    assert client.dry_run is False
