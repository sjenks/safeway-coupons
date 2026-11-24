from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import TYPE_CHECKING
from unittest.mock import PropertyMock, call, patch

import pytest

from safeway_coupons import SafewayCoupons
from safeway_coupons.account import Account, AccountsFile, NotifyConfig
from safeway_coupons.errors import ClipError, ClipLimitReached, NotSignedIn
from safeway_coupons.models.fields import Password
from safeway_coupons.models.safeway.offers import Offer, OfferMap
from safeway_coupons.stores import STORES, Store

from .accounts import STORES_ACCOUNTS_TOML
from .utils import ClipsTestConfig, create_offer

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path
    from typing import Self
    from unittest.mock import MagicMock

    import responses

    from .utils import CapLogHelper, MainRunner, MockMail


@pytest.mark.usefixtures("http_responses")
def test_safeway_coupons(
    main_runner: MainRunner,
    accounts_config: Path,
    available_offers: OfferMap,
    clips: ClipsTestConfig,
) -> None:
    available_offers.offers |= {"1138": create_offer("1138")}
    main_runner(
        "-c",
        str(accounts_config),
        "--no-email",
        "--no-sleep",
        "--no-sleep",
    )
    assert set(clips.clipped_offer_ids) == {"1138"}
    assert not clips.failed_offer_ids


@pytest.mark.usefixtures("http_responses")
def test_safeway_coupons_few_clip_errors(
    main_runner: MainRunner,
    accounts_config: Path,
    available_offers: OfferMap,
    clips: ClipsTestConfig,
) -> None:
    available_offers.offers |= {str(i): create_offer(str(i)) for i in range(5)}
    clips.fail_response_offer_ids.add("1")
    main_runner(
        "-c",
        str(accounts_config),
        "--no-email",
        "--no-sleep",
        "--no-sleep",
    )
    assert set(clips.clipped_offer_ids) == {"0", "2", "3", "4"}
    assert set(clips.failed_offer_ids) == {"1"}


@pytest.mark.usefixtures("http_responses")
@pytest.mark.parametrize(
    "clip_fail_type", ["fail_http_offer_ids", "fail_response_offer_ids"]
)
def test_safeway_coupons_too_many_clip_errors(
    caplog_helper: CapLogHelper,
    main_runner: MainRunner,
    accounts_config: Path,
    available_offers: OfferMap,
    clips: ClipsTestConfig,
    clip_fail_type: str,
) -> None:
    available_offers.offers |= {str(i): create_offer(str(i)) for i in range(5)}
    for i in range(1, 4):
        getattr(clips, clip_fail_type).add(str(i))
    with patch.object(
        SafewayCoupons, "max_clip_errors", PropertyMock(return_value=2)
    ):
        main_runner(
            "-c",
            str(accounts_config),
            "--no-email",
            "--no-sleep",
            "--no-sleep",
            match=1,
        )
    assert set(clips.clipped_offer_ids) == {"0"}
    assert set(clips.failed_offer_ids) == {"1", "2"}
    assert (
        len(
            caplog_helper.match_records(
                "Error for account ness@onett.example:"
                " Exited after 2 clip errors (Last: "
            )
        )
        == 1
    )


@pytest.mark.usefixtures("http_responses")
def test_safeway_coupons_invalid_offer_type(
    main_runner: MainRunner,
    accounts_config: Path,
    available_offers: OfferMap,
    clips: ClipsTestConfig,
) -> None:
    offer_with_unknown_type = Offer.model_validate(
        create_offer("2187").model_dump(mode="json") | {"offer_pgm": "XX"}
    )
    available_offers.offers |= {
        "1138": create_offer("1138"),
        offer_with_unknown_type.offer_id: offer_with_unknown_type,
    }
    main_runner(
        "-c",
        str(accounts_config),
        "--no-email",
        "--no-sleep",
        "--no-sleep",
    )
    assert set(clips.clipped_offer_ids) == {"1138"}
    assert clips.failed_offer_ids == []


@pytest.mark.usefixtures("http_responses")
@pytest.mark.parametrize(
    ("sleep_level", "max_sleep"), [(0, 25.0), (1, 1.0), (2, 0.0)]
)
def test_safeway_coupons_sleep_time(
    main_runner: MainRunner,
    accounts_config: Path,
    available_offers: OfferMap,
    clips: ClipsTestConfig,
    mock_sleep: MagicMock,
    sleep_level: int,
    max_sleep: float,
) -> None:
    offers_count = 100
    available_offers.offers |= {
        str(i): create_offer(str(i)) for i in range(offers_count)
    }
    main_runner(
        "-c",
        str(accounts_config),
        "--no-email",
        *(["--no-sleep"] * sleep_level),
    )
    if max_sleep:
        assert mock_sleep.call_count == offers_count
        assert max(i.args[0] for i in mock_sleep.call_args_list) <= max_sleep
    else:
        mock_sleep.assert_not_called()
    assert set(clips.clipped_offer_ids) == {
        str(i) for i in range(offers_count)
    }
    assert not clips.failed_offer_ids


@pytest.fixture
def two_accounts_config() -> Path:
    config = AccountsFile.default_path()
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(
        os.linesep.join(
            (
                "[accounts.ness]",
                'username = "ness@onett.example"',
                f'password = "{Password.encode("pk_fire")}"',
                "",
                "[accounts.paula]",
                'username = "paula@twoson.example"',
                f'password = "{Password.encode("pk_fire")}"',
            )
        )
    )
    return config


def test_dry_run_signs_in(
    main_runner: MainRunner,
    accounts_config: Path,
    mail: MockMail,
    available_offers: OfferMap,
    http_responses: responses.RequestsMock,
    mock_browser_driver: MagicMock,
) -> None:
    available_offers.offers |= {"1138": create_offer("1138")}
    main_runner("-p")
    mock_browser_driver.sign_in.assert_called_once_with(check=False)
    assert [c.request.method for c in http_responses.calls] == ["GET"]
    assert not mail.messages


@pytest.mark.usefixtures("http_responses")
@pytest.mark.parametrize(
    ("argv", "check", "status"),
    [
        pytest.param([], False, "Signing in", id="live"),
        pytest.param(["-p"], True, "Checking sign in", id="dry_run"),
    ],
)
def test_login_only(
    main_runner: MainRunner,
    two_accounts_config: Path,
    mail: MockMail,
    mock_browser_driver: MagicMock,
    caplog: pytest.LogCaptureFixture,
    argv: list[str],
    status: str,
    *,
    check: bool,
) -> None:
    main_runner("--login-only", *argv)
    assert (
        mock_browser_driver.sign_in.call_args_list == [call(check=check)] * 2
    )
    for username in ("ness@onett.example", "paula@twoson.example"):
        assert f"{status} for Safeway account {username}" in caplog.messages
    assert not mail.messages


@dataclass
class FakeOffer:
    offer_id: str
    type_name: str = "STANDARD"
    unclipped: bool = True
    supported: bool = True

    def __str__(self) -> str:
        return f"Coupon {self.offer_id}"


@dataclass
class FakeStoreClient:
    """A store client with canned offers, which records clip attempts."""

    offer_list: list[FakeOffer] = field(
        default_factory=lambda: [FakeOffer(str(i)) for i in range(5)]
    )
    fail_offer_ids: set[str] = field(default_factory=set)
    card_size: int | None = None
    attempted: list[str] = field(default_factory=list)
    clipped: list[str] = field(default_factory=list)
    entered: bool = False
    exited: bool = False

    def __enter__(self) -> Self:
        self.entered = True
        return self

    def __exit__(self, *_: object) -> None:
        self.exited = True

    def offers(self) -> list[FakeOffer]:
        return self.offer_list

    def clip(self, offer: FakeOffer) -> None:
        self.attempted.append(offer.offer_id)
        if offer.offer_id in self.fail_offer_ids:
            raise ClipError(offer, message="HTTP 400")
        if self.card_size is not None and len(self.clipped) >= self.card_size:
            raise ClipLimitReached(message="HTTP 422 TooManyCouponsOnCard")
        self.clipped.append(offer.offer_id)


@pytest.fixture
def fake_client() -> FakeStoreClient:
    return FakeStoreClient()


@pytest.fixture
def mock_store_client(fake_client: FakeStoreClient) -> Iterator[MagicMock]:
    with patch.object(
        Store, "client", autospec=True, return_value=fake_client
    ) as obj:
        yield obj


@pytest.fixture
def store_key() -> str:
    return "fredmeyer"


@pytest.fixture
def store_account(store_key: str) -> Account:
    account = Account(
        name="paula",
        store=store_key,
        username="paula@twoson.example",
        password=Password.encode("pk_freeze"),
        notify=NotifyConfig.for_email(to="ness@onett.example"),
    )
    AccountsFile(accounts={account.name: account}).save()
    return account


@pytest.mark.parametrize(
    ("store_key", "store_name"),
    [
        pytest.param("safeway", "Safeway", id="safeway"),
        pytest.param("fredmeyer", "Fred Meyer", id="fredmeyer"),
        pytest.param("qfc", "QFC", id="qfc"),
    ],
)
def test_store_clip_results_email(
    main_runner: MainRunner,
    mail: MockMail,
    fake_client: FakeStoreClient,
    mock_store_client: MagicMock,
    store_account: Account,
    store_key: str,
    store_name: str,
) -> None:
    fake_client.offer_list = [
        FakeOffer("1"),
        FakeOffer("2", type_name="SPECIAL"),
        FakeOffer("3"),
    ]
    main_runner("--no-sleep", "--no-sleep")
    mock_store_client.assert_called_once_with(
        STORES[store_key], store_account, headless=True
    )
    assert fake_client.clipped == ["1", "2", "3"]
    assert fake_client.entered
    assert fake_client.exited
    [message] = mail.messages
    assert message["Subject"] == f"{store_name} coupons: 3 clipped"
    assert message["To"] == "ness@onett.example"
    assert message["From"] == "paula@twoson.example"
    assert message.get_content().splitlines() == [
        f"{store_name} account: paula@twoson.example",
        "Clipped 3 total:",
        "    STANDARD: 2 coupons",
        "    SPECIAL: 1 coupons",
    ]


@pytest.mark.usefixtures("store_account")
@pytest.mark.parametrize(
    ("argv", "headless"),
    [
        pytest.param([], True, id="headless"),
        pytest.param(["-H"], False, id="headed"),
    ],
)
def test_store_client_headless(
    main_runner: MainRunner,
    mock_store_client: MagicMock,
    argv: list[str],
    *,
    headless: bool,
) -> None:
    main_runner("--no-sleep", "--no-sleep", "--no-email", *argv)
    mock_store_client.assert_called_once()
    assert mock_store_client.call_args.kwargs == {"headless": headless}


@pytest.mark.usefixtures("store_account")
def test_store_clip_dry_run(
    main_runner: MainRunner,
    caplog_helper: CapLogHelper,
    mail: MockMail,
    fake_client: FakeStoreClient,
    mock_store_client: MagicMock,
) -> None:
    main_runner("--no-sleep", "--no-sleep", "--dry-run")
    mock_store_client.assert_called_once()
    assert not fake_client.attempted
    assert "Clipped 5 coupons" in caplog_helper.messages
    assert not mail.messages


@pytest.mark.usefixtures("store_account", "mock_store_client")
def test_store_clip_skips_offers(
    main_runner: MainRunner,
    caplog_helper: CapLogHelper,
    fake_client: FakeStoreClient,
) -> None:
    fake_client.offer_list = [
        FakeOffer("1"),
        FakeOffer("2", unclipped=False),
        FakeOffer("3", supported=False, type_name="MYSTERY"),
        FakeOffer("4"),
    ]
    main_runner("--no-sleep", "--no-sleep", "--no-email")
    assert fake_client.clipped == ["1", "4"]
    assert "Skipping 1 offers with unknown offer types" in (
        caplog_helper.messages
    )
    assert "Clipped 2 coupons" in caplog_helper.messages


@pytest.mark.usefixtures("store_account", "mock_store_client")
def test_store_clip_nothing_to_do(
    main_runner: MainRunner,
    caplog_helper: CapLogHelper,
    mail: MockMail,
    fake_client: FakeStoreClient,
) -> None:
    fake_client.offer_list = [FakeOffer("1", unclipped=False)]
    main_runner("--no-sleep", "--no-sleep")
    assert not fake_client.attempted
    assert fake_client.exited
    assert "Nothing to do" in caplog_helper.messages
    assert not mail.messages


@pytest.mark.usefixtures("store_account", "mock_store_client")
@pytest.mark.parametrize(
    "card_size",
    [pytest.param(0, id="already-full"), pytest.param(2, id="fills-up")],
)
def test_clip_limit_reached(
    main_runner: MainRunner,
    caplog_helper: CapLogHelper,
    mail: MockMail,
    fake_client: FakeStoreClient,
    card_size: int,
) -> None:
    fake_client.card_size = card_size
    main_runner("--no-sleep", "--no-sleep")
    assert fake_client.clipped == [str(i) for i in range(card_size)]
    # Stops at the first clip refused for a full card
    assert fake_client.attempted == [str(i) for i in range(card_size + 1)]
    assert fake_client.exited
    assert (
        f"({card_size + 1}/5)  Coupon limit reached"
        " (HTTP 422 TooManyCouponsOnCard), stopping"
    ) in caplog_helper.messages
    assert f"Clipped {card_size} coupons" in caplog_helper.messages
    assert not caplog_helper.match_records("Error")
    [message] = mail.messages
    assert message["Subject"] == f"Fred Meyer coupons: {card_size} clipped"
    assert message.get_content().splitlines() == [
        "Fred Meyer account: paula@twoson.example",
        f"Clipped {card_size} total:",
        *([f"    STANDARD: {card_size} coupons"] if card_size else []),
    ]


@pytest.mark.usefixtures("store_account", "mock_store_client")
@pytest.mark.parametrize(
    ("store_key", "store_name"),
    [
        pytest.param("fredmeyer", "Fred Meyer", id="fredmeyer"),
        pytest.param("qfc", "QFC", id="qfc"),
    ],
)
def test_store_too_many_clip_errors_email(
    main_runner: MainRunner,
    caplog_helper: CapLogHelper,
    mail: MockMail,
    fake_client: FakeStoreClient,
    store_key: str,
    store_name: str,
) -> None:
    fake_client.offer_list = [FakeOffer(str(i)) for i in range(7)]
    fake_client.fail_offer_ids = {str(i) for i in range(1, 6)}
    main_runner("--no-sleep", "--no-sleep", match=1)
    assert fake_client.clipped == ["0"]
    assert fake_client.attempted == [str(i) for i in range(6)]
    assert fake_client.exited
    error = (
        "Exited after 5 clip errors (Last: Clip error for Coupon 5 (HTTP 400))"
    )
    assert (
        f"Error for account paula@twoson.example: {error}"
        in caplog_helper.messages
    )
    [message] = mail.messages
    assert message["Subject"] == (
        f"{store_name} coupons: TooManyClipErrors error"
    )
    assert message.get_content().splitlines() == [
        f"{store_name} account: paula@twoson.example",
        f"Error: {error}",
        "Clipped coupons:",
        "",
        "Coupon 0",
    ]


def test_store_sign_in_error_email(
    main_runner: MainRunner,
    caplog_helper: CapLogHelper,
    mail: MockMail,
    mock_store_client: MagicMock,
    store_account: Account,
) -> None:
    mock_store_client.side_effect = NotSignedIn(store_account)
    main_runner("--no-sleep", "--no-sleep", match=1)
    assert (
        "Error for account paula@twoson.example:"
        " Account paula@twoson.example is not signed in"
    ) in caplog_helper.messages
    [message] = mail.messages
    assert message["Subject"] == "Fred Meyer coupons: NotSignedIn error"
    assert message.get_content().splitlines() == [
        "Fred Meyer account: paula@twoson.example",
        "Error: Account paula@twoson.example is not signed in",
    ]


@pytest.fixture
def stores_accounts() -> list[Account]:
    path = AccountsFile.default_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(STORES_ACCOUNTS_TOML)
    path.chmod(0o600)
    return list(AccountsFile.load().accounts.values())


@pytest.mark.parametrize(
    ("argv", "status", "headless", "dry_run"),
    [
        pytest.param([], "Signing in", True, False, id="live"),
        pytest.param(["-p"], "Checking sign in", True, True, id="dry_run"),
        pytest.param(["-H"], "Signing in", False, False, id="headed"),
    ],
)
def test_login_only_stores(
    main_runner: MainRunner,
    caplog_helper: CapLogHelper,
    mail: MockMail,
    mock_store_client: MagicMock,
    stores_accounts: list[Account],
    argv: list[str],
    status: str,
    *,
    headless: bool,
    dry_run: bool,
) -> None:
    with patch.object(Store, "login", autospec=True) as mock_login:
        main_runner("--login-only", *argv)
    assert mock_login.call_args_list == [
        call(STORES[a.store], a, headless=headless, dry_run=dry_run)
        for a in stores_accounts
    ]
    for store_name, username in (
        ("Safeway", "ness@onett.example"),
        ("Fred Meyer", "paula@twoson.example"),
        ("QFC", "jeff@winters.example"),
    ):
        assert (
            f"{status} for {store_name} account {username}"
            in caplog_helper.messages
        )
    mock_store_client.assert_not_called()
    assert not mail.messages


def test_login_only_stores_error_continues(
    main_runner: MainRunner,
    caplog_helper: CapLogHelper,
    stores_accounts: list[Account],
) -> None:
    def _login(
        store: Store, account: Account, *, headless: bool, dry_run: bool
    ) -> None:
        if store.key == "fredmeyer":
            raise NotSignedIn(account)

    with patch.object(
        Store, "login", autospec=True, side_effect=_login
    ) as mock_login:
        main_runner("--login-only", match=1)
    assert [c.args[1] for c in mock_login.call_args_list] == stores_accounts
    assert (
        "Error for account paula@twoson.example:"
        " Account paula@twoson.example is not signed in"
    ) in caplog_helper.messages
    assert "Error signing in for 1 accounts" in caplog_helper.messages
