"""Models for the Kroger family websites' internal coupon API."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic.alias_generators import to_camel


class Model(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel, populate_by_name=True, extra="ignore"
    )


class ClipAction(StrEnum):
    Clip = "CLIP"
    Unclip = "UNCLIP"


class ClipRequest(Model):
    action: ClipAction = ClipAction.Clip
    coupon_id: str


# Discount wording, as opposed to a sale price ("$17.99 PS 4-Layer Cakes") or
# a minimum purchase ("No Delivery Fee on Orders of $15 or More")
DOLLARS_OFF = re.compile(
    r"\bsave\s*\$\s*(\d+(?:\.\d+)?)|\$\s*(\d+(?:\.\d+)?)\s*off\b",
    re.IGNORECASE,
)
CENTS_OFF = re.compile(r"\bsave\s*(\d+)\s*¢|(\d+)\s*¢\s*off\b", re.IGNORECASE)
NOT_DOLLARS = re.compile(r"\bpoints\b|%", re.IGNORECASE)
BOOST_MEMBER_EXCLUSIVE = "BME"


class Coupon(Model):
    id: str = Field(coerce_numbers_to_str=True)
    added_to_card: bool = False
    can_be_added_to_card: bool | None = None
    brand: str | None = None
    brand_name: str | None = None
    title: str | None = None
    short_description: str | None = None
    display_description: str | None = None
    requirement_description: str | None = None
    expiration_date: str | None = None
    type: str | None = None
    categories: list[str] = Field(default_factory=list)
    special_savings: list[dict[str, Any]] = Field(default_factory=list)
    savings: float | None = None
    value: float | None = None

    @field_validator("added_to_card", mode="before")
    @classmethod
    def _null_as_false(cls, value: Any) -> Any:
        return False if value is None else value

    @field_validator("special_savings", mode="before")
    @classmethod
    def _null_as_empty(cls, value: Any) -> Any:
        return [] if value is None else value

    @field_validator("categories", mode="before")
    @classmethod
    def _category_names(cls, value: Any) -> Any:
        if value is None:
            return []
        if not isinstance(value, list):
            return value
        return [
            str(c.get("name") or c.get("displayName") or "")
            if isinstance(c, dict)
            else str(c)
            for c in value
        ]

    @field_validator("savings", "value", mode="before")
    @classmethod
    def _number_or_none(cls, value: Any) -> Any:
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    @property
    def offer_id(self) -> str:
        return self.id

    @property
    def unclipped(self) -> bool:
        return not self.added_to_card

    @property
    def supported(self) -> bool:
        return self.can_be_added_to_card is not False and not self.expired

    @property
    def expired(self) -> bool:
        try:
            expires = datetime.fromisoformat(self.expiration_date or "")
        except ValueError:
            return False
        if not expires.tzinfo:
            expires = expires.replace(tzinfo=UTC)
        return expires < datetime.now(UTC)

    @property
    def boost_only(self) -> bool:
        """Whether only Boost members can clip this coupon."""
        return any(
            isinstance(s, dict) and s.get("name") == BOOST_MEMBER_EXCLUSIVE
            for s in self.special_savings
        )

    @property
    def type_name(self) -> str:
        if self.type and self.type.lower().replace("_", "") == "cashback":
            return "CashBack"
        return "DigitalCoupon"

    @property
    def amount(self) -> float:
        """Dollars saved, for clipping order, or 0 if that isn't known.

        `savings` is a number of dollars off, fuel points ("Get 500 POINTS"),
        percent ("Save 50%"), or a sale price ("$17.99 PS 4-Layer Cakes"),
        depending on the coupon. Only trust it for discount wording.
        """
        text = " ".join(t for t in (self.short_description, self.title) if t)
        if NOT_DOLLARS.search(text):
            return 0.0
        if match := DOLLARS_OFF.search(text):
            stated = float(match.group(1) or match.group(2))
            return next((n for n in (self.savings, self.value) if n), stated)
        if match := CENTS_OFF.search(text):
            return int(match.group(1) or match.group(2)) / 100
        return 0.0

    @property
    def description(self) -> str:
        return (
            self.short_description
            or self.display_description
            or self.title
            or ""
        ).strip()

    def __str__(self) -> str:
        brand = self.brand_name or self.brand
        return (
            f"Coupon {self.id}: "
            + (f"[{brand}] " if brand else "")
            + self.description
        )


class CouponsPageInfo(Model):
    has_more: bool | None = None


class SavingsInfo(Model):
    clipped_count: int | None = None
    unclipped_count: int | None = None


class CouponsMetaInfo(Model):
    page: CouponsPageInfo = Field(default_factory=CouponsPageInfo)
    user_savings_info_by_type: dict[str, SavingsInfo] = Field(
        default_factory=dict
    )

    @property
    def clipped_count(self) -> int | None:
        """Coupons already clipped to the card, if the site says."""
        return self.user_savings_info_by_type.get(
            "standard", SavingsInfo()
        ).clipped_count


class CouponsMeta(Model):
    coupons: CouponsMetaInfo = Field(default_factory=CouponsMetaInfo)


class CouponsData(Model):
    coupons: list[Coupon] = Field(default_factory=list)

    @field_validator("coupons", mode="before")
    @classmethod
    def _skip_coupons_without_id(cls, value: Any) -> Any:
        # Don't let one malformed coupon stop the whole list from loading
        if not isinstance(value, list):
            return value
        return [c for c in value if isinstance(c, dict) and c.get("id")]


class CouponsResponse(Model):
    data: CouponsData = Field(default_factory=CouponsData)
    meta: CouponsMeta = Field(default_factory=CouponsMeta)


class ApiErrorDetail(Model):
    code: str | None = None
    reason: str | None = None
    status_code: int | None = None


class ApiErrorResponse(Model):
    errors: ApiErrorDetail = Field(default_factory=ApiErrorDetail)

    @field_validator("errors", mode="before")
    @classmethod
    def _first_error(cls, value: Any) -> Any:
        # Seen as an object; accept a list of them too
        if isinstance(value, list):
            return value[0] if value else {}
        return value
