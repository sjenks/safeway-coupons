from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import patch

import pytest

from safeway_coupons.client.client import SafewayClient
from safeway_coupons.kroger.client import KrogerClient
from safeway_coupons.models.safeway.offers import Offer, OfferStatus
from safeway_coupons.stores import (
    DEFAULT_STORE,
    STORES,
    Platform,
    Store,
    validate_store_key,
)

from .utils import create_offer

if TYPE_CHECKING:
    from safeway_coupons.account import Account
    from safeway_coupons.models.safeway.offers import OfferMap


def test_stores() -> None:
    assert list(STORES) == ["safeway", "fredmeyer", "qfc"]
    assert DEFAULT_STORE == "safeway"
    for key, store in STORES.items():
        assert store.key == key


@pytest.mark.parametrize(
    ("key", "name", "platform", "host"),
    [
        ("safeway", "Safeway", Platform.Safeway, "www.safeway.com"),
        ("fredmeyer", "Fred Meyer", Platform.Kroger, "www.fredmeyer.com"),
        ("qfc", "QFC", Platform.Kroger, "www.qfc.com"),
    ],
)
def test_store_info(
    key: str, name: str, platform: Platform, host: str
) -> None:
    store = STORES[key]
    assert store.name == name
    assert store.platform == platform
    assert store.host == host
    assert store.site_url == f"https://{host}/"


@pytest.mark.parametrize(
    "site_url", ["https://www.qfc.com/", "https://www.qfc.com", "www.qfc.com/"]
)
def test_store_host(site_url: str) -> None:
    store = Store(
        key="qfc", name="QFC", platform=Platform.Kroger, site_url=site_url
    )
    assert store.host == "www.qfc.com"


@pytest.mark.parametrize(
    ("value", "key"),
    [
        ("safeway", "safeway"),
        ("Safeway", "safeway"),
        ("fredmeyer", "fredmeyer"),
        ("FREDMEYER", "fredmeyer"),
        ("qfc", "qfc"),
        ("QFC", "qfc"),
    ],
)
def test_validate_store_key(value: str, key: str) -> None:
    assert validate_store_key(value) == key


@pytest.mark.parametrize(
    "value", ["kroger", "Fred Meyer", "fred-meyer", " qfc", "", None, 1]
)
def test_validate_store_key_invalid(value: object) -> None:
    with pytest.raises(
        ValueError, match=r"^must be one of: safeway, fredmeyer, qfc$"
    ):
        validate_store_key(value)


@pytest.mark.usefixtures("http_responses")
def test_store_client_safeway(
    account: Account, available_offers: OfferMap
) -> None:
    available_offers.offers |= {
        "1138": create_offer("1138"),
        "2187": create_offer("2187"),
    }
    client = STORES["safeway"].client(account, headless=True)
    assert isinstance(client, SafewayClient)
    assert client.account == account
    assert client.headless
    with client as entered:
        assert entered is client
        assert [o.offer_id for o in entered.offers()] == ["1138", "2187"]


@pytest.mark.parametrize("key", ["fredmeyer", "qfc"])
@pytest.mark.parametrize("headless", [True, False])
def test_store_client_kroger(
    account: Account, key: str, *, headless: bool
) -> None:
    # Creating the client doesn't start a browser, entering it does
    client = STORES[key].client(account, headless=headless)
    assert isinstance(client, KrogerClient)
    assert client.account == account
    assert client.store is STORES[key]
    assert client.headless is headless
    assert not client.dry_run


@pytest.mark.parametrize("headless", [True, False])
@pytest.mark.parametrize("dry_run", [True, False])
def test_store_login_safeway(
    account: Account, *, headless: bool, dry_run: bool
) -> None:
    with patch("safeway_coupons.client.auth.LoginSession") as mock_login:
        STORES["safeway"].login(account, headless=headless, dry_run=dry_run)
    mock_login.assert_called_once_with(
        account, headless=headless, dry_run=dry_run
    )


@pytest.mark.parametrize("key", ["fredmeyer", "qfc"])
@pytest.mark.parametrize("headless", [True, False])
@pytest.mark.parametrize("dry_run", [True, False])
def test_store_login_kroger(
    account: Account, key: str, *, headless: bool, dry_run: bool
) -> None:
    with patch.object(KrogerClient, "login", autospec=True) as mock_login:
        STORES[key].login(account, headless=headless, dry_run=dry_run)
    mock_login.assert_called_once()
    [client] = mock_login.call_args.args
    assert client.account == account
    assert client.store is STORES[key]
    assert client.headless is headless
    assert client.dry_run is dry_run


def test_safeway_offer() -> None:
    offer = create_offer("1138")
    assert offer.unclipped
    assert offer.supported
    assert offer.type_name == "PersonalizedDeal"


@pytest.mark.parametrize("status", [OfferStatus.Clipped, OfferStatus.Unknown])
def test_safeway_offer_not_unclipped(status: OfferStatus) -> None:
    offer = create_offer("1138").model_copy(update={"status": status})
    assert not offer.unclipped


def test_safeway_offer_unknown_type() -> None:
    offer = Offer.model_validate(
        create_offer("2187").model_dump(mode="json") | {"offer_pgm": "XX"}
    )
    assert offer.unclipped
    assert not offer.supported
    assert offer.type_name == "XX"
