from __future__ import annotations

import json
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from safeway_coupons.kroger.browser import ApiResponse
from safeway_coupons.kroger.client import CLIP_API, COUPONS_API

if TYPE_CHECKING:
    from unittest.mock import MagicMock

    from safeway_coupons.kroger.browser import KrogerBrowserSession

FIXTURES = Path(__file__).parent / "fixtures"

CARD_FULL_REASON = (
    "This card already been loaded with maximum number of coupons."
)


def load_coupons() -> list[dict[str, Any]]:
    """Real coupons from the Fred Meyer coupon list (image URLs removed)."""
    return json.loads((FIXTURES / "coupons.json").read_text(encoding="utf-8"))


def coupon(
    coupon_id: str, savings: float = 1, **kwargs: Any
) -> dict[str, Any]:
    """Return coupon data in the coupon list's JSON shape."""
    return {
        "id": coupon_id,
        "addedToCard": False,
        "canBeAddedToCard": True,
        "brand": "Test Brand",
        "title": f"Save ${savings:.2f}",
        "shortDescription": f"Save ${savings:.2f} on Test Food",
        "type": "STANDARD",
        "categories": ["General"],
        "savings": savings,
        "value": savings,
        **kwargs,
    }


def json_response(status: int, body: Any) -> ApiResponse:
    return ApiResponse(status=status, text=json.dumps(body))


def error_response(
    status: int, code: str | None = None, reason: str | None = None
) -> ApiResponse:
    return json_response(
        status,
        {"errors": {"code": code, "reason": reason, "statusCode": status}},
    )


def coupons_response(
    coupons: list[dict[str, Any]],
    *,
    offset: int = 0,
    has_more: bool | None = None,
    clipped_count: int | None = None,
) -> ApiResponse:
    page: dict[str, Any] = {"offset": offset, "size": len(coupons)}
    if has_more is not None:
        page["hasMore"] = has_more
    meta: dict[str, Any] = {"page": page}
    if clipped_count is not None:
        meta["userSavingsInfoByType"] = {
            "standard": {"clippedCount": clipped_count}
        }
    return json_response(
        200,
        {
            "data": {"coupons": coupons},
            "meta": {"coupons": meta},
        },
    )


@dataclass(frozen=True)
class ApiRequest:
    method: str
    path: str
    data: Any = None

    @property
    def endpoint(self) -> str:
        return urllib.parse.urlsplit(self.path).path

    @property
    def query(self) -> list[tuple[str, str]]:
        return urllib.parse.parse_qsl(urllib.parse.urlsplit(self.path).query)

    def param(self, name: str) -> str:
        return dict(self.query)[name]


@dataclass
class FakeKrogerSite:
    """Kroger coupon API, as seen through `KrogerBrowserSession.api`."""

    coupons: list[dict[str, Any]] = field(default_factory=list)
    # Coupons a card can hold, including those already clipped
    card_limit: int | None = None
    # Send `meta.coupons.page.hasMore` with each page
    send_has_more: bool = True
    # Return the first page for every page offset
    ignore_offset: bool = False
    # Responses to return for coupon list requests, in order, if set
    list_responses: list[ApiResponse] = field(default_factory=list)
    # Responses to return for clip requests by coupon ID, if set
    clip_responses: dict[str, ApiResponse] = field(default_factory=dict)
    requests: list[ApiRequest] = field(default_factory=list)
    clipped_ids: list[str] = field(default_factory=list)

    @property
    def list_requests(self) -> list[ApiRequest]:
        return [r for r in self.requests if r.endpoint == COUPONS_API]

    @property
    def clip_requests(self) -> list[ApiRequest]:
        return [r for r in self.requests if r.endpoint == CLIP_API]

    @property
    def clip_request_ids(self) -> list[str]:
        return [r.data["couponId"] for r in self.clip_requests]

    def api(self, method: str, path: str, *, data: Any = None) -> ApiResponse:
        request = ApiRequest(method, path, data)
        self.requests.append(request)
        if method == "GET" and request.endpoint == COUPONS_API:
            return self.list_coupons(request)
        if method == "POST" and request.endpoint == CLIP_API:
            return self.clip(request)
        return error_response(404, "NotFound")

    def list_coupons(self, request: ApiRequest) -> ApiResponse:
        if self.list_responses:
            return self.list_responses.pop(0)
        offset = 0 if self.ignore_offset else int(request.param("page.offset"))
        size = int(request.param("page.size"))
        unclipped = [c for c in self.coupons if not c.get("addedToCard")]
        assert request.param("filter.status") == "unclipped"
        return coupons_response(
            unclipped[offset : offset + size],
            offset=offset,
            has_more=(
                offset + size < len(unclipped) if self.send_has_more else None
            ),
            clipped_count=len(self.coupons) - len(unclipped),
        )

    def clip(self, request: ApiRequest) -> ApiResponse:
        coupon_id = request.data["couponId"]
        if coupon_id in self.clip_responses:
            return self.clip_responses[coupon_id]
        on_card = [
            c["id"] for c in self.coupons if c.get("addedToCard")
        ] + self.clipped_ids
        if coupon_id in on_card:
            return error_response(422, "CouponAlreadyAdded", "Already added")
        if self.card_limit is not None and len(on_card) >= self.card_limit:
            return error_response(
                422, "TooManyCouponsOnCard", CARD_FULL_REASON
            )
        self.clipped_ids.append(coupon_id)
        return ApiResponse(status=200, text="")


@dataclass
class KrogerBrowserMock:
    """Patched `KrogerBrowserSession` methods, which receive the session."""

    enter: MagicMock
    exit: MagicMock
    sign_in: MagicMock
    api: MagicMock
    sessions: list[KrogerBrowserSession]

    @property
    def session(self) -> KrogerBrowserSession:
        assert len(self.sessions) == 1
        return self.sessions[0]
