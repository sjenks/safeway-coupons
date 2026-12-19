from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from safeway_coupons.kroger.models import (
    ApiErrorResponse,
    ClipRequest,
    Coupon,
    CouponsResponse,
)

from .utils import CARD_FULL_REASON, coupon, load_coupons


@pytest.fixture
def coupons() -> dict[str, Coupon]:
    return {
        c.id: c for c in (Coupon.model_validate(d) for d in load_coupons())
    }


def test_coupon_fields(coupons: dict[str, Coupon]) -> None:
    hidden_valley = coupons["4245811"]
    assert hidden_valley.offer_id == "4245811"
    assert hidden_valley.added_to_card is False
    assert hidden_valley.can_be_added_to_card is True
    assert hidden_valley.brand == "Hidden Valley"
    assert hidden_valley.title == "Save 50¢"
    assert hidden_valley.short_description == "Save $0.50 on Hidden Valley"
    assert hidden_valley.type == "STANDARD"
    assert hidden_valley.expiration_date == "2026-12-13T23:59:00Z"
    assert hidden_valley.categories == [
        "Snacks",
        "Condiment & Sauces",
        "Produce",
        "Baking Goods",
    ]
    assert [s["name"] for s in hidden_valley.special_savings] == [
        "General Savings"
    ]
    assert hidden_valley.savings == 0.5
    assert hidden_valley.value == 0.5
    assert [s["displayName"] for s in coupons["4259689"].special_savings] == [
        "4X Gift Card Event",
        "Expiring Soon",
    ]


@pytest.mark.parametrize(
    ("coupon_id", "amount"),
    [
        pytest.param("4259309", 30.0, id="dollars_spend_threshold"),
        pytest.param("4245886", 2.0, id="dollars"),
        pytest.param("4259689", 0.0, id="fuel_points"),
        pytest.param("4257003", 0.0, id="points_multiplier"),
        pytest.param("4258683", 0.0, id="percent"),
        pytest.param("4245811", 0.5, id="cents"),
    ],
)
def test_coupon_amount(
    coupons: dict[str, Coupon], coupon_id: str, amount: float
) -> None:
    assert coupons[coupon_id].amount == amount


def test_coupon_amount_ranking(coupons: dict[str, Coupon]) -> None:
    ranked = sorted(coupons.values(), key=lambda c: -c.amount)
    assert [c.id for c in ranked] == [
        "4259309",  # $30
        "4245886",  # $2
        "4245811",  # 50¢
        # Fuel points and percentages rank last, in their original order
        "4259689",
        "4257003",
        "4258683",
    ]


@pytest.mark.parametrize(
    ("data", "amount"),
    [
        pytest.param(
            {"title": "Save $9", "savings": 1.25, "value": 9},
            1.25,
            id="savings",
        ),
        pytest.param(
            {"title": "Save $9", "savings": None, "value": 1.5},
            1.5,
            id="value",
        ),
        pytest.param(
            {"title": "Save $9", "savings": 0, "value": 0.75},
            0.75,
            id="zero_savings",
        ),
        pytest.param(
            {"title": "Save $9", "savings": "2.5"}, 2.5, id="numeric_string"
        ),
        pytest.param(
            {"title": "Save $3.00 on 2", "savings": "n/a", "value": None},
            3.0,
            id="invalid_number_dollar_text",
        ),
        pytest.param(
            {"title": "Save $ 4", "savings": None, "value": None},
            4.0,
            id="dollar_title",
        ),
        pytest.param(
            {
                "shortDescription": "Save 75¢ on Sabra",
                "savings": None,
                "value": None,
            },
            0.75,
            id="cents_description",
        ),
        pytest.param(
            {"title": "Save 50¢ on 2", "savings": None, "value": None},
            0.5,
            id="cents_title",
        ),
        pytest.param(
            {"title": "Get 500 Points", "savings": 500}, 0.0, id="points"
        ),
        pytest.param(
            {"shortDescription": "Save 20% on Lindt", "savings": 20},
            0.0,
            id="percent_description",
        ),
        pytest.param(
            {"title": "Free item", "savings": None, "value": None},
            0.0,
            id="no_amount",
        ),
        pytest.param(
            {
                "title": None,
                "shortDescription": None,
                "savings": None,
                "value": None,
            },
            0.0,
            id="no_text",
        ),
    ],
)
def test_coupon_amount_sources(data: dict[str, Any], amount: float) -> None:
    base = coupon("1", title="Save", shortDescription="Save on Test Food")
    assert Coupon.model_validate(base | data).amount == amount


@pytest.mark.parametrize(
    ("added_to_card", "unclipped"), [(False, True), (True, False)]
)
def test_coupon_unclipped(*, added_to_card: bool, unclipped: bool) -> None:
    assert (
        Coupon.model_validate(coupon("1", addedToCard=added_to_card)).unclipped
        is unclipped
    )


def test_coupon_unclipped_default() -> None:
    assert Coupon.model_validate({"id": "1"}).unclipped is True


@pytest.mark.parametrize(
    ("can_be_added", "supported"),
    [(True, True), (None, True), (False, False)],
)
def test_coupon_supported(
    *, can_be_added: bool | None, supported: bool
) -> None:
    data = coupon("1", canBeAddedToCard=can_be_added)
    assert Coupon.model_validate(data).supported is supported


@pytest.mark.parametrize(
    ("coupon_type", "type_name"),
    [
        ("STANDARD", "DigitalCoupon"),
        (None, "DigitalCoupon"),
        ("CASHBACK", "CashBack"),
        ("CASH_BACK", "CashBack"),
        ("cashBack", "CashBack"),
    ],
)
def test_coupon_type_name(coupon_type: str | None, type_name: str) -> None:
    data = coupon("1", type=coupon_type)
    assert Coupon.model_validate(data).type_name == type_name


def test_coupon_numeric_id() -> None:
    parsed = Coupon.model_validate(coupon("1") | {"id": 4245811})
    assert parsed.id == "4245811"
    assert parsed.offer_id == "4245811"


def test_coupon_id_required() -> None:
    with pytest.raises(ValidationError):
        Coupon.model_validate({"title": "Save $1.00"})


def test_coupon_str(coupons: dict[str, Coupon]) -> None:
    assert (
        str(coupons["4245811"])
        == "Coupon 4245811: [Hidden Valley] Save $0.50 on Hidden Valley"
    )
    # Descriptions can have trailing spaces
    assert str(coupons["4259689"]) == "Coupon 4259689: [Uber] Get 500 POINTS"
    assert str(coupons["4259309"]) == (
        "Coupon 4259309: [Other] $30 off Your First Pickup or Delivery Order"
        " of $75 or more"
    )


@pytest.mark.parametrize(
    ("data", "text"),
    [
        pytest.param(
            {"brandName": "Brand Name", "brand": "Brand"},
            "Coupon 1: [Brand Name] Short",
            id="brand_name",
        ),
        pytest.param({"brand": None}, "Coupon 1: Short", id="no_brand"),
        pytest.param(
            {"shortDescription": None},
            "Coupon 1: [Brand] Display",
            id="display_description",
        ),
        pytest.param(
            {"shortDescription": "", "displayDescription": None},
            "Coupon 1: [Brand] Title",
            id="title",
        ),
        pytest.param(
            {
                "shortDescription": None,
                "displayDescription": None,
                "title": None,
            },
            "Coupon 1: [Brand] ",
            id="no_description",
        ),
    ],
)
def test_coupon_str_variants(data: dict[str, Any], text: str) -> None:
    base = {
        "id": "1",
        "brand": "Brand",
        "title": "Title",
        "shortDescription": "Short ",
        "displayDescription": "Display",
    }
    assert str(Coupon.model_validate(base | data)) == text


def test_coupon_categories_as_objects() -> None:
    data = coupon(
        "1",
        categories=[
            {"name": "Dairy", "displayName": "Dairy Products"},
            {"displayName": "Frozen"},
            "Bakery",
        ],
    )
    assert Coupon.model_validate(data).categories == [
        "Dairy",
        "Frozen",
        "Bakery",
    ]


def test_coupon_ignores_unknown_fields() -> None:
    data = coupon("1", someNewField={"nested": True}, requirements=[])
    assert Coupon.model_validate(data).id == "1"


def test_coupons_response() -> None:
    response = CouponsResponse.model_validate(
        {
            "data": {"coupons": load_coupons()},
            "meta": {
                "coupons": {
                    "userSavingsInfoByType": {"standard": {}},
                    "page": {"offset": 0, "size": 72, "hasMore": True},
                }
            },
        }
    )
    assert len(response.data.coupons) == 6
    assert response.meta.coupons.page.has_more is True


def test_coupons_response_defaults() -> None:
    response = CouponsResponse.model_validate({})
    assert response.data.coupons == []
    assert response.meta.coupons.page.has_more is None


def test_clip_request() -> None:
    assert ClipRequest(coupon_id="4245811").model_dump(
        mode="json", by_alias=True
    ) == {"action": "CLIP", "couponId": "4245811"}


@pytest.mark.parametrize(
    "errors",
    [
        pytest.param(
            {
                "reason": CARD_FULL_REASON,
                "code": "TooManyCouponsOnCard",
                "statusCode": 422,
            },
            id="object",
        ),
        pytest.param(
            [
                {
                    "reason": CARD_FULL_REASON,
                    "code": "TooManyCouponsOnCard",
                    "statusCode": 422,
                },
                {"code": "Other"},
            ],
            id="list",
        ),
    ],
)
def test_api_error_response(errors: Any) -> None:
    error = ApiErrorResponse.model_validate({"errors": errors}).errors
    assert error.code == "TooManyCouponsOnCard"
    assert error.reason == CARD_FULL_REASON
    assert error.status_code == 422


@pytest.mark.parametrize(
    "body",
    [
        pytest.param({}, id="missing"),
        pytest.param({"errors": []}, id="empty_list"),
        pytest.param({"errors": {}}, id="empty_object"),
    ],
)
def test_api_error_response_empty(body: dict[str, Any]) -> None:
    error = ApiErrorResponse.model_validate(body).errors
    assert error.code is None
    assert error.reason is None
    assert error.status_code is None
