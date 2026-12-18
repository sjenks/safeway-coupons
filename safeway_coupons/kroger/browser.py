"""Browser session for Kroger family websites (Fred Meyer, QFC, ...).

The sites are protected by Akamai Bot Manager, which drops connections from
ordinary HTTP clients. So unlike Safeway, every API request is made with
``fetch`` from within the signed in page, where the browser supplies the
cookies, TLS fingerprint and browser headers the site expects.
"""

from __future__ import annotations

import json
import re
import sys
import time
import urllib.parse
from contextlib import ExitStack, suppress
from dataclasses import dataclass, field
from functools import cached_property
from typing import TYPE_CHECKING, Any, Self

from patchright.sync_api import Error as PlaywrightError
from patchright.sync_api import TimeoutError as PlaywrightTimeoutError

from safeway_coupons.browser import BrowserSession
from safeway_coupons.console import log
from safeway_coupons.errors import (
    BrowserSessionError,
    MultiFactorAuthenticationRequired,
    NotSignedIn,
)

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    from patchright.sync_api import Frame, Page, Request, Response

    from safeway_coupons.account import Account


COUPONS_PATH = "/savings/cl/coupons/"
AUTH_STATE_PATH = "/auth/api/authentication-state"
STORE_LOOKUP_PATH = (
    "/atlas/v1/modality/preferences?filter.restrictLafToFc=true"
)
# Store site pages that are part of signing in, rather than its result
SIGN_IN_PATHS = ("/signin", "/connect-auth")
NO_COUPONS_TEXT = re.compile(r"not finding any coupons", re.IGNORECASE)
ACCESS_DENIED_TEXT = re.compile(r"^\s*access denied\s*$", re.IGNORECASE)
REMEMBER_ME_ID = "kr_remember_me_adi_true"
LOGIN_COMMAND = "--login-only --no-headless"
FETCH_TIMEOUT_MS = 30_000

# Headers the site sends with its own API requests, which the coupon API
# requires: the selected store, and authorization if the site sends it.
# x-kroger-channel is set separately: the site sets it more than once per
# request, so a recorded value can read "WEB, WEB".
RECORDED_HEADERS = (
    "x-laf-object",
    "x-modality",
    "x-modality-type",
    "x-facility-id",
    "x-geo-location-v1",
    "authorization",
)

FETCH_SCRIPT = """
async ({url, method, headers, body, timeout}) => {
    try {
        const response = await fetch(url, {
            method, headers, body, credentials: "include",
            signal: AbortSignal.timeout(timeout),
        });
        return {status: response.status, text: await response.text()};
    } catch (error) {
        return {status: 0, text: String(error)};
    }
}
"""


@dataclass
class ApiResponse:
    status: int
    text: str

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300

    def json(self) -> Any:
        return json.loads(self.text) if self.text else None


@dataclass
class KrogerBrowserSession(BrowserSession):
    account: Account
    store_headers: dict[str, str] = field(default_factory=dict, init=False)
    # Status of the page's own last coupon list request, if it made one
    coupons_status: int | None = field(default=None, init=False)
    auth_state: dict[str, Any] | None = field(default=None, init=False)

    # Text of coupon buttons, which shows whether the page is signed in
    SIGNED_IN_BUTTONS = re.compile(r"^\s*(un)?clip\s*$", re.IGNORECASE)
    SIGNED_OUT_BUTTONS = re.compile(r"sign\s*in", re.IGNORECASE)

    def __enter__(self) -> Self:
        super().__enter__()
        # On error, close the session with the exception, so the page is
        # saved as a screenshot for the error report
        with ExitStack() as stack:
            stack.push(self)
            self.load_coupons_page()
            stack.pop_all()
        return self

    @cached_property
    def state_subdir(self) -> Path:
        return self.account.state_subdir / f"browser-{self.channel.lower()}"

    @property
    def site_url(self) -> str:
        return f"{self.account.brand.origin}/"

    @property
    def coupons_url(self) -> str:
        return urllib.parse.urljoin(self.site_url, COUPONS_PATH)

    @cached_property
    def page(self) -> Page:
        page = super().page

        def log_navigation(frame: Frame) -> None:
            if frame == page.main_frame:
                log.debug("Navigated: %s", frame.url)

        def record_headers(request: Request) -> None:
            if "/atlas/" not in request.url:
                return
            headers = request.headers
            if found := {
                name: headers[name]
                for name in RECORDED_HEADERS
                if name in headers
            }:
                if "x-laf-object" in found and not self.store_headers:
                    log.debug("Recorded store context from the page")
                self.store_headers |= found

        def record_coupons_status(response: Response) -> None:
            if "/savings-coupons/" in response.url and (
                response.request.method == "GET"
            ):
                self.coupons_status = response.status

        page.on("framenavigated", log_navigation)
        page.on("request", record_headers)
        page.on("response", record_coupons_status)
        return page

    @property
    def cookies_by_name(self) -> Mapping[str, str]:
        return {name: c["value"] for name, c in self.cookies.items()}

    def load_coupons_page(self, attempts: int = 3) -> None:
        """Open the coupons page, and wait for its coupons to load.

        The page's own API requests are sometimes refused briefly while bot
        protection settles, so reload a few times before giving up.
        """
        for attempt in range(1, attempts + 1):
            self.coupons_status = None
            with suppress(PlaywrightTimeoutError):
                self.page.goto(self.coupons_url, wait_until="domcontentloaded")
                if self.wait_for_coupons():
                    return
            self.check_access_denied()
            log.info(
                "Coupons page didn't load, %s",
                "retrying" if attempt < attempts else "giving up",
            )
        raise BrowserSessionError(
            message=f"Unable to load coupons from {self.coupons_url}"
        )

    def coupon_button_texts(self) -> list[str]:
        with suppress(Exception):
            return self.page.locator(".CouponActionButton").evaluate_all(
                "buttons => buttons.map(b => (b.innerText || '').trim())"
            )
        return []

    def wait_for_coupons(self, timeout: float = 45) -> bool:
        """Wait for coupons to show, or for the page to say there are none.

        Coupons are listed with the page's own API request, which records the
        store context headers. With no store selected, the page shows no
        coupons without requesting any, and the store is looked up separately
        when needed. The page shows the same message if its request failed,
        in which case it should be reloaded.
        """
        no_coupons = self.page.get_by_text(NO_COUPONS_TEXT)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.coupon_button_texts():
                return True
            with suppress(Exception):
                if no_coupons.filter(visible=True).count():
                    status = self.coupons_status
                    if status is None or 200 <= status < 300:
                        log.info("The coupons page shows no coupons")
                        return True
                    log.info(
                        "The coupons page couldn't list coupons (HTTP %d)",
                        status,
                    )
                    return False
            self.page.wait_for_timeout(1000)
        return False

    def access_denied(self) -> bool:
        """Whether the page is a bot protection "Access Denied" page."""
        with suppress(Exception):
            if ACCESS_DENIED_TEXT.match(self.page.title()):
                return True
            heading = self.page.get_by_role("heading", name=ACCESS_DENIED_TEXT)
            return bool(heading.count())
        return False

    def check_access_denied(self) -> None:
        if self.access_denied():
            raise BrowserSessionError(
                message=(
                    f"{self.account.brand.display_name} denied access to"
                    f" {self.page.url}."
                    " This is bot protection, which may clear later."
                )
            )

    def authentication_state(self) -> dict[str, Any] | None:
        """The site's own record of whether the user is signed in."""
        response = self.fetch(
            "GET",
            AUTH_STATE_PATH,
            headers={"accept": "application/json, text/plain, */*"},
        )
        with suppress(ValueError):
            state = response.json()
            if (
                response.ok
                and isinstance(state, dict)
                and "authenticated" in state
            ):
                self.auth_state = state
                return state
        log.debug(
            "Authentication state unavailable (HTTP %d)", response.status
        )
        return None

    def is_signed_in(self) -> bool:
        if (state := self.authentication_state()) is not None:
            return bool(state["authenticated"])
        texts = self.coupon_button_texts()
        if any(self.SIGNED_IN_BUTTONS.match(t) for t in texts):
            return True
        if any(self.SIGNED_OUT_BUTTONS.search(t) for t in texts):
            return False
        # The site's own check, when it can't ask the server
        return bool(self.cookies_by_name.get("loggedIn"))

    def check_loyalty_card(self) -> None:
        user_info = (self.auth_state or {}).get("userInfo") or {}
        if user_info.get("hasLoyaltyCard") is False:
            raise BrowserSessionError(
                message=(
                    f"{self.account.description} has"
                    " no loyalty card, which is needed to clip coupons. Add"
                    f" one at {self.site_url}"
                )
            )

    def sign_in(self, *, check: bool = False) -> None:
        if self.is_signed_in():
            log.info("Already signed in")
            self.check_loyalty_card()
            return
        if check:
            raise NotSignedIn(self.account)
        log.info("Opening sign in page")
        self.coupons_status = None
        self.page.goto(
            urllib.parse.urljoin(
                self.site_url,
                "/signin?redirectUrl=" + urllib.parse.quote(COUPONS_PATH),
            ),
            wait_until="domcontentloaded",
        )
        if self.wait_for_sign_in_form():
            self.submit_sign_in_form()
        else:
            log.info("Signed in again with the saved sign in")
        self.finish_sign_in()

    def wait_for_sign_in_form(self, timeout: float = 60) -> bool:
        """Wait for the sign in form.

        The site may also sign in without showing the form, if the sign in
        page still remembers the user. Return whether the form is shown.
        """
        email_box = self.page.locator("#signInName")
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.signed_in_back_on_store_site():
                return False
            with suppress(Exception):
                if email_box.is_visible():
                    return True
            self.check_access_denied()
            self.page.wait_for_timeout(1000)
        raise BrowserSessionError(message="Sign in page didn't load")

    def submit_sign_in_form(self) -> None:
        password = (
            self.account.password.get_secret_value()
            if self.account.password
            else None
        )
        if not password and self.headless:
            raise BrowserSessionError(
                message=(
                    f"Account {self.account.name} needs to sign in, but has"
                    " no password configured. Set one, or sign in with"
                    f" {LOGIN_COMMAND}."
                )
            )
        self.page.locator("#signInName").fill(self.account.username)
        self.check_remember_me()
        if password:
            self.page.locator("#password").fill(password)
            self.page.locator("button#continue").click(no_wait_after=True)
            log.info("Submitted sign in form")
        else:
            log.info("Enter your password in the browser window to sign in")
            self.page.locator("#password").click()
        if not self.wait_for_sign_in(timeout=60 if password else 300):
            self.finish_sign_in_interactively()

    def finish_sign_in(self) -> None:
        """Return to the coupons page after signing in, and check it."""
        path = urllib.parse.urlsplit(self.page.url).path
        if not (path.startswith(COUPONS_PATH) and self.wait_for_coupons()):
            self.load_coupons_page()
        if not self.is_signed_in():
            raise BrowserSessionError(message="Sign in did not complete")
        log.info("Signed in")
        self.check_loyalty_card()

    def check_remember_me(self) -> None:
        """Ask to stay signed in, so later runs can reuse the session."""
        checkbox = self.page.locator(f"#{REMEMBER_ME_ID}")
        try:
            if not checkbox.count() or checkbox.is_checked():
                return
            try:
                checkbox.check(timeout=5000)
            except PlaywrightTimeoutError:
                # The input may be hidden behind a styled label
                self.page.locator(f"label[for='{REMEMBER_ME_ID}']").click(
                    timeout=5000
                )
            log.info("Checked keep me signed in")
        except Exception as e:  # noqa: BLE001
            log.debug("Unable to check keep me signed in: %s", e)

    def on_store_site(self) -> bool:
        host = urllib.parse.urlsplit(self.page.url).hostname or ""
        return host == self.account.brand.host

    def signed_in_back_on_store_site(self) -> bool:
        """Whether sign in returned to the store site, and finished there.

        Sign in returns to /connect-auth on the store site, whose scripts
        then finish signing in before going to the requested page.
        """
        path = urllib.parse.urlsplit(self.page.url).path
        return self.on_store_site() and not path.startswith(SIGN_IN_PATHS)

    def wait_for_sign_in(self, timeout: float) -> bool:
        """Wait to return from the sign in page to the store's site."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.signed_in_back_on_store_site():
                with suppress(PlaywrightTimeoutError):
                    self.page.wait_for_load_state("domcontentloaded")
                return True
            if error := self.sign_in_error():
                raise BrowserSessionError(message=f"Sign in failed: {error}")
            self.check_access_denied()
            self.page.wait_for_timeout(1000)
        return False

    def sign_in_error(self) -> str | None:
        """Error message shown on the sign in page, if any."""
        with suppress(Exception):
            error = self.page.locator(".error.pageLevel, .error.itemLevel")
            texts = [
                t.strip()
                for t in error.filter(visible=True).all_inner_texts()
                if t.strip()
            ]
            if texts:
                return " ".join(texts)
        return None

    def finish_sign_in_interactively(self) -> None:
        """Let the user finish an extra sign in step, such as a code."""
        if self.headless or not sys.stdin.isatty():
            raise MultiFactorAuthenticationRequired(
                self.account, command=LOGIN_COMMAND
            )
        input(
            "Complete sign in (such as a verification code) in the browser"
            " window, then press Enter here to continue: "
        )
        if not self.wait_for_sign_in(timeout=60):
            raise BrowserSessionError(message="Sign in was not completed")

    def api_headers(
        self, *, json_body: bool = False, call_origin: str | None = None
    ) -> dict[str, str]:
        if "x-laf-object" not in self.store_headers:
            self.store_headers |= self.fetch_store_headers()
        headers = {
            "accept": "application/json, text/plain, */*",
            **self.store_headers,
            "x-kroger-channel": "WEB",
        }
        if call_origin:
            headers["x-call-origin"] = call_origin
        if json_body:
            headers["content-type"] = "application/json"
        return headers

    def fetch_store_headers(self) -> dict[str, str]:
        """Look up the selected store, if the page didn't send it."""
        log.debug("Looking up store context")
        response = self.fetch(
            "POST",
            STORE_LOOKUP_PATH,
            headers={
                "accept": "application/json, text/plain, */*",
                "content-type": "application/json",
                "x-kroger-channel": "WEB",
            },
            body="{}",
        )
        laf_object = None
        with suppress(Exception):
            laf_object = response.json()["data"]["modalityPreferences"][
                "lafObject"
            ]
        if response.status in {403, 429}:
            raise BrowserSessionError(
                message=(
                    f"{self.account.brand.display_name} refused requests"
                    " while looking up the selected store"
                    f" (HTTP {response.status})."
                    " Try again later."
                )
            )
        if not response.ok or not laf_object:
            raise BrowserSessionError(
                message=(
                    "Unable to determine the selected store"
                    f" (HTTP {response.status}). Choose a store on"
                    f" {self.site_url} with {LOGIN_COMMAND}."
                )
            )
        return {"x-laf-object": json.dumps(laf_object, separators=(",", ":"))}

    def fetch(
        self,
        method: str,
        path: str,
        *,
        headers: Mapping[str, str] | None = None,
        body: str | None = None,
    ) -> ApiResponse:
        """Make a request from the page, with its cookies.

        A request that fails without a response, or times out, returns
        status 0, with the error as its text.
        """
        try:
            if not self.on_store_site():
                self.load_coupons_page()
            result = self.page.evaluate(
                FETCH_SCRIPT,
                {
                    "url": urllib.parse.urljoin(self.site_url, path),
                    "method": method,
                    "headers": dict(headers or {}),
                    "body": body,
                    "timeout": FETCH_TIMEOUT_MS,
                },
            )
        except PlaywrightError as e:
            endpoint = path.split("?", maxsplit=1)[0]
            raise BrowserSessionError(
                message=f"{method} {endpoint} failed: {e}"
            ) from e
        response = ApiResponse(status=result["status"], text=result["text"])
        log.debug("API %s %s: HTTP %d", method, path, response.status)
        return response

    def api(
        self,
        method: str,
        path: str,
        *,
        data: Any = None,
        call_origin: str | None = None,
    ) -> ApiResponse:
        body = None if data is None else json.dumps(data)
        return self.fetch(
            method,
            path,
            headers=self.api_headers(
                json_body=body is not None, call_origin=call_origin
            ),
            body=body,
        )
