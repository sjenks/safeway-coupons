from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import patch

import pytest

from safeway_coupons.account import Account
from safeway_coupons.brands import Brand, Platform
from safeway_coupons.client.client import SafewayClient
from safeway_coupons.kroger.client import KrogerClient
from safeway_coupons.models.safeway.offers import Offer, OfferStatus
from safeway_coupons.stores import store_client, store_login

from .utils import create_offer

if TYPE_CHECKING:
    from safeway_coupons.models.safeway.offers import OfferMap

KROGER_BRANDS = [Brand.FredMeyer, Brand.QFC]


@pytest.fixture
def account() -> Account:
    return Account(name="ness", username="ness@onett.example")


@pytest.mark.parametrize("brand", list(Brand))
def test_brand_platform(brand: Brand) -> None:
    assert brand.platform == (
        Platform.Kroger if brand in KROGER_BRANDS else Platform.Albertsons
    )


@pytest.mark.usefixtures("http_responses")
def test_store_client_safeway(
    account: Account, available_offers: OfferMap
) -> None:
    available_offers.offers |= {
        "1138": create_offer(offer_id="1138"),
        "2187": create_offer(offer_id="2187"),
    }
    client = store_client(account, headless=True)
    assert isinstance(client, SafewayClient)
    assert client.account == account
    assert client.headless
    with client as entered:
        assert entered is client
        assert [o.offer_id for o in entered.offers()] == ["1138", "2187"]


@pytest.mark.parametrize("brand", KROGER_BRANDS)
@pytest.mark.parametrize("headless", [True, False])
def test_store_client_kroger(
    account: Account, brand: Brand, *, headless: bool
) -> None:
    # Creating the client doesn't start a browser, entering it does
    account.brand = brand
    client = store_client(account, headless=headless)
    assert isinstance(client, KrogerClient)
    assert client.account == account
    assert client.headless is headless
    assert not client.dry_run


@pytest.mark.parametrize("headless", [True, False])
@pytest.mark.parametrize("dry_run", [True, False])
def test_store_login_safeway(
    account: Account, *, headless: bool, dry_run: bool
) -> None:
    with patch("safeway_coupons.client.auth.LoginSession") as mock_login:
        store_login(account, headless=headless, dry_run=dry_run)
    mock_login.assert_called_once_with(
        account, headless=headless, dry_run=dry_run
    )


@pytest.mark.parametrize("brand", KROGER_BRANDS)
@pytest.mark.parametrize("headless", [True, False])
@pytest.mark.parametrize("dry_run", [True, False])
def test_store_login_kroger(
    account: Account, brand: Brand, *, headless: bool, dry_run: bool
) -> None:
    account.brand = brand
    with patch.object(KrogerClient, "login", autospec=True) as mock_login:
        store_login(account, headless=headless, dry_run=dry_run)
    mock_login.assert_called_once()
    [client] = mock_login.call_args.args
    assert client.account == account
    assert client.headless is headless
    assert client.dry_run is dry_run


def test_safeway_offer() -> None:
    offer = create_offer(offer_id="1138")
    assert offer.unclipped
    assert offer.supported
    assert offer.type_name == "PersonalizedDeal"


@pytest.mark.parametrize("status", [OfferStatus.Clipped, OfferStatus.Unknown])
def test_safeway_offer_not_unclipped(status: OfferStatus) -> None:
    offer = create_offer(offer_id="1138").model_copy(update={"status": status})
    assert not offer.unclipped


def test_safeway_offer_unknown_type() -> None:
    offer = Offer.model_validate(
        create_offer(offer_id="2187").model_dump(mode="json")
        | {"offer_pgm": "XX"}
    )
    assert offer.unclipped
    assert not offer.supported
    assert offer.type_name == "XX"
