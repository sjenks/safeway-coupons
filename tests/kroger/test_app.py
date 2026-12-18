from __future__ import annotations

import os
from typing import TYPE_CHECKING
from unittest.mock import call

import pytest

from safeway_coupons.account import AccountsFile
from safeway_coupons.brands import Brand
from safeway_coupons.models.fields import Password

from .utils import CARD_FULL_REASON, coupon, error_response

if TYPE_CHECKING:
    from pathlib import Path
    from unittest.mock import MagicMock

    from tests.utils import MainRunner, MockMail

    from .utils import FakeKrogerSite, KrogerBrowserMock

pytestmark = pytest.mark.usefixtures("mock_kroger_browser")


def write_accounts(brand: str) -> Path:
    accounts_file = AccountsFile.default_path()
    accounts_file.parent.mkdir(parents=True, exist_ok=True)
    accounts_file.write_text(
        os.linesep.join(
            (
                "[accounts.ness]",
                f'brand = "{brand}"',
                'username = "ness@onett.example"',
                f'password = "{Password.encode("pk_fire")}"',
                "",
                "[accounts.ness.notify.email]",
                'to = "paula@twoson.example"',
                'from = "ness@onett.example"',
            )
        )
    )
    accounts_file.chmod(0o600)
    return accounts_file


@pytest.fixture
def fredmeyer_config() -> Path:
    return write_accounts("fredmeyer")


@pytest.fixture
def site_coupons(kroger_site: FakeKrogerSite) -> FakeKrogerSite:
    kroger_site.coupons = [
        coupon("dollar", 1),
        coupon("points", 500, title="Get 500 POINTS"),
        coupon("clipped", 3, addedToCard=True),
        coupon("two", 2),
        coupon("cents", 0.5, title="Save 50¢"),
        coupon("best", 2.5),
        coupon("unsupported", 4, canBeAddedToCard=False),
    ]
    return kroger_site


@pytest.mark.usefixtures("fredmeyer_config")
def test_clip_fred_meyer(
    caplog: pytest.LogCaptureFixture,
    main_runner: MainRunner,
    mail: MockMail,
    site_coupons: FakeKrogerSite,
    mock_kroger_browser: KrogerBrowserMock,
    mock_browser_driver_enter: MagicMock,
    mock_sleep: MagicMock,
) -> None:
    # The card holds 4 coupons, one of which is already clipped
    site_coupons.card_limit = 4
    main_runner("--no-sleep", "--no-sleep")
    session = mock_kroger_browser.session
    assert session.account.brand == Brand.FredMeyer
    assert session.headless is True
    mock_kroger_browser.sign_in.assert_called_once_with(session)
    mock_kroger_browser.exit.assert_called_once_with(session, None, None, None)
    mock_browser_driver_enter.assert_not_called()
    mock_sleep.assert_not_called()
    # Most valuable first, stopping when the card is full
    assert site_coupons.clip_request_ids == ["best", "two", "dollar", "cents"]
    assert site_coupons.clipped_ids == ["best", "two", "dollar"]
    assert (
        "Clipping coupons for Fred Meyer account ness@onett.example"
        in caplog.messages
    )
    assert (
        "Found 6 unclipped coupons, with 1 already clipped" in caplog.messages
    )
    assert "Skipping 1 offers with unknown offer types" in caplog.messages
    assert (
        "(4/5)  Coupon limit reached"
        f" (HTTP 422 TooManyCouponsOnCard: {CARD_FULL_REASON}), stopping"
    ) in caplog.messages
    assert "Clipped 3 coupons" in caplog.messages
    (message,) = mail.messages
    assert message["Subject"] == "Fred Meyer coupons: 3 clipped"
    assert message["To"] == "paula@twoson.example"
    assert message["From"] == "ness@onett.example"
    assert message.get_content().splitlines() == [
        "Fred Meyer account: ness@onett.example",
        "Clipped 3 total:",
        "    DigitalCoupon: 3 coupons",
        (
            "Stopped early: Coupon limit reached"
            f" (HTTP 422 TooManyCouponsOnCard: {CARD_FULL_REASON})."
            " Use or unclip coupons to make room for more."
        ),
    ]


@pytest.mark.usefixtures("fredmeyer_config")
def test_clip_fred_meyer_all(
    main_runner: MainRunner,
    mail: MockMail,
    site_coupons: FakeKrogerSite,
) -> None:
    # The site may list coupons that were already clipped as unclipped
    site_coupons.clip_responses["two"] = error_response(
        422, "CouponAlreadyAdded", "Already added"
    )
    main_runner("--no-sleep", "--no-sleep", "--max-clip", "4")
    # Already clipped coupons don't count toward the maximum
    assert site_coupons.clip_request_ids == [
        "best",
        "two",
        "dollar",
        "cents",
        "points",
    ]
    assert site_coupons.clipped_ids == ["best", "dollar", "cents", "points"]
    assert len(mail.messages) == 1


@pytest.mark.usefixtures("fredmeyer_config")
def test_clip_fred_meyer_dry_run(
    caplog: pytest.LogCaptureFixture,
    main_runner: MainRunner,
    mail: MockMail,
    site_coupons: FakeKrogerSite,
    mock_kroger_browser: KrogerBrowserMock,
) -> None:
    main_runner("-p", "--no-sleep", "--no-sleep")
    mock_kroger_browser.sign_in.assert_called_once_with(
        mock_kroger_browser.session
    )
    assert site_coupons.clip_requests == []
    assert len(site_coupons.list_requests) == 1
    assert "Clipped 5 coupons" in caplog.messages
    assert not mail.messages


@pytest.mark.usefixtures("fredmeyer_config")
def test_clip_fred_meyer_nothing_to_do(
    caplog: pytest.LogCaptureFixture,
    main_runner: MainRunner,
    mail: MockMail,
    kroger_site: FakeKrogerSite,
) -> None:
    kroger_site.coupons = [coupon("clipped", addedToCard=True)]
    main_runner("--no-sleep", "--no-sleep")
    assert kroger_site.clip_requests == []
    assert "Nothing to do" in caplog.messages
    assert not mail.messages


@pytest.mark.usefixtures("fredmeyer_config")
def test_clip_fred_meyer_signed_out(
    caplog: pytest.LogCaptureFixture,
    main_runner: MainRunner,
    mail: MockMail,
    kroger_site: FakeKrogerSite,
    mock_kroger_browser: KrogerBrowserMock,
) -> None:
    kroger_site.list_responses = [
        error_response(
            401, "AUTH_REQUIRED", "The request must be authenticated"
        )
    ]
    main_runner("--no-sleep", "--no-sleep", match=1)
    mock_kroger_browser.exit.assert_called_once()
    assert (
        "Error for Fred Meyer account ness@onett.example:"
        " Fred Meyer account ness@onett.example is not signed in"
    ) in caplog.messages
    (message,) = mail.messages
    assert message["Subject"] == "Fred Meyer coupons: NotSignedIn error"
    assert message.get_content().splitlines() == [
        "Fred Meyer account: ness@onett.example",
        "Error: Fred Meyer account ness@onett.example is not signed in",
    ]


@pytest.mark.usefixtures("fredmeyer_config")
def test_clip_fred_meyer_too_many_clip_errors(
    main_runner: MainRunner,
    mail: MockMail,
    kroger_site: FakeKrogerSite,
) -> None:
    kroger_site.coupons = [coupon(str(i)) for i in range(8)]
    for i in range(1, 6):
        kroger_site.clip_responses[str(i)] = error_response(
            500, "InternalError", "Something broke"
        )
    main_runner("--no-sleep", "--no-sleep", match=1)
    assert kroger_site.clip_request_ids == ["0", "1", "2", "3", "4", "5"]
    (message,) = mail.messages
    assert message["Subject"] == "Fred Meyer coupons: TooManyClipErrors error"
    assert message.get_content().splitlines() == [
        "Fred Meyer account: ness@onett.example",
        (
            "Error: Exited after 5 clip errors (Last: Clip error for Coupon 5:"
            " [Test Brand] Save $1.00 on Test Food"
            " (HTTP 500 InternalError: Something broke))"
        ),
        "Clipped coupons:",
        "",
        "Coupon 0: [Test Brand] Save $1.00 on Test Food",
    ]


def test_clip_qfc(
    main_runner: MainRunner,
    mail: MockMail,
    site_coupons: FakeKrogerSite,
    mock_kroger_browser: KrogerBrowserMock,
) -> None:
    write_accounts("QFC")
    main_runner("--no-sleep", "--no-sleep")
    assert mock_kroger_browser.session.account.brand == Brand.QFC
    assert site_coupons.clipped_ids == [
        "best",
        "two",
        "dollar",
        "cents",
        "points",
    ]
    (message,) = mail.messages
    assert message["Subject"] == "QFC coupons: 5 clipped"
    assert message.get_content().splitlines()[0] == (
        "QFC account: ness@onett.example"
    )


@pytest.mark.usefixtures("fredmeyer_config")
@pytest.mark.parametrize(
    ("argv", "check", "status"),
    [
        pytest.param([], False, "Signing in", id="live"),
        pytest.param(["-p"], True, "Checking sign in", id="dry_run"),
    ],
)
def test_login_only_fred_meyer(
    caplog: pytest.LogCaptureFixture,
    main_runner: MainRunner,
    mail: MockMail,
    kroger_site: FakeKrogerSite,
    mock_kroger_browser: KrogerBrowserMock,
    mock_browser_driver: MagicMock,
    argv: list[str],
    status: str,
    *,
    check: bool,
) -> None:
    main_runner("--login-only", *argv)
    session = mock_kroger_browser.session
    assert mock_kroger_browser.sign_in.call_args_list == [
        call(session, check=check)
    ]
    mock_kroger_browser.exit.assert_called_once()
    mock_browser_driver.sign_in.assert_not_called()
    assert kroger_site.requests == []
    assert f"{status} for Fred Meyer account ness@onett.example" in (
        caplog.messages
    )
    assert not mail.messages
