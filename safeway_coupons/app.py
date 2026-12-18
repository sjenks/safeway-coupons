from __future__ import annotations

import logging
import random
import sys
import time
from dataclasses import dataclass, field
from functools import cached_property
from typing import TYPE_CHECKING

from .account import Account
from .console import log
from .errors import (
    ClipError,
    ClipLimitReached,
    Error,
    OfferUnavailable,
    TooManyClipErrors,
)
from .notifications import (
    EmailDestination,
    NotificationDestination,
    ResultsNotification,
)
from .stores import store_client, store_login

if TYPE_CHECKING:
    from collections.abc import Generator, Iterable, Sequence
    from pathlib import Path
    from typing import Any, TypeVar

    from .stores import StoreClient, StoreOffer

    T = TypeVar("T")

CLIP_ERROR_MAX = 5


@dataclass
class SafewayCoupons:
    sleep_level: int = field(default=0, kw_only=True)
    max_clip_count: int = field(default=0, kw_only=True)
    max_clip_errors: int = field(default=CLIP_ERROR_MAX, kw_only=True)
    continue_on_error: bool = field(default=False, kw_only=True)
    send_email: bool = field(default=True, kw_only=True)
    dry_run: bool = field(default=False, kw_only=True)
    headless: bool = field(default=True, kw_only=True)
    sendmail: Sequence[str] | None = field(default=None, kw_only=True)
    accounts_config: Path | None = field(default=None, kw_only=True)
    login_only: bool = field(default=False, kw_only=True)
    account_names: Sequence[str] = field(default=(), kw_only=True)

    @cached_property
    def accounts(self) -> Sequence[Account]:
        all_accounts = Account.load_all(config_file=self.accounts_config)
        if not self.account_names:
            return all_accounts
        accounts_by_name = {a.name: a for a in all_accounts}
        names = list(dict.fromkeys(n.lower() for n in self.account_names))
        if unknown_names := [n for n in names if n not in accounts_by_name]:
            for name in unknown_names:
                log.error('No account named "%s" is configured', name)
            sys.exit(1)
        return [accounts_by_name[n] for n in names]

    @cached_property
    def notify_destination(self) -> NotificationDestination:
        return EmailDestination(
            sendmail_path=(self.sendmail or ["/usr/sbin/sendmail"]),
            dry_run=not (self.send_email and not self.dry_run),
        )

    def __call__(self) -> None:
        if not self.accounts:
            log.error("No accounts configured")
            sys.exit(1)
        errors = 0
        for account in self.accounts:
            if not self.run_for_account(account):
                errors += 1
                if not (self.login_only or self.continue_on_error):
                    break
        if errors:
            action = "signing in" if self.login_only else "clipping coupons"
            log.error("Error %s for %s accounts", action, errors)
            sys.exit(1)

    def run_for_account(self, account: Account) -> bool:
        try:
            with account.lock:
                if self.login_only:
                    self.login_for_account(account)
                else:
                    self.clip_for_account(account)
        except Error as e:
            log.error(
                "Error for %s: %s",
                account.description,
                e,
                exc_info=log.isEnabledFor(logging.DEBUG),
            )
            return False
        return True

    def login_for_account(self, account: Account) -> None:
        action = "Checking sign in" if self.dry_run else "Signing in"
        log.info("%s for %s", action, account.description)
        store_login(account, headless=self.headless, dry_run=self.dry_run)

    def clip_for_account(self, account: Account) -> None:
        log.info("Clipping coupons for %s", account.description)
        # Added to while clipping, so an error that stops clipping is reported
        # along with what was clipped before it
        clipped_offers: list[StoreOffer] = []
        try:
            with store_client(account, headless=self.headless) as client:
                self._clip_offers(account, client, clipped_offers)
        except Error as e:
            self.notify_destination.send(
                ResultsNotification(
                    account=account, offers=clipped_offers, error=e
                )
            )
            raise

    def _clip_offers(
        self,
        account: Account,
        client: StoreClient[Any],
        clipped_offers: list[StoreOffer],
    ) -> None:
        clip_errors: list[ClipError] = []
        limit_reached: ClipLimitReached | None = None
        unclipped_offers = self._offers_to_clip(client)
        if not unclipped_offers:
            log.info("Nothing to do")
            return
        rjust_size = len(str(len(unclipped_offers)))
        for i, offer in enumerate(self.yield_delay(unclipped_offers)):
            progress_count = (
                f"({str(i + 1).rjust(rjust_size, ' ')}"
                f"/{len(unclipped_offers)}) "
            )
            try:
                if not self.dry_run:
                    client.clip(offer)
                log.info("%s clipped %s Clipped", progress_count, offer)
                clipped_offers.append(offer)
                if (
                    self.max_clip_count
                    and len(clipped_offers) >= self.max_clip_count
                ):
                    log.info(
                        "Clip maximum count of %d reached",
                        self.max_clip_count,
                    )
                    break
            except ClipLimitReached as e:
                log.info("%s %s, stopping", progress_count, e)
                limit_reached = e
                break
            except OfferUnavailable as e:
                log.info("%s %s", progress_count, e)
            except ClipError as e:
                log.info("%s %s", progress_count, e)
                clip_errors.append(e)
                if (
                    self.max_clip_errors
                    and len(clip_errors) >= self.max_clip_errors
                ):
                    raise TooManyClipErrors(
                        clipped_offers=clipped_offers,
                        errors=clip_errors,
                    ) from e
            except Error:
                log.info("Clipped %d coupons", len(clipped_offers))
                raise

        log.info("Clipped %d coupons", len(clipped_offers))
        self._send_results(account, clipped_offers, limit_reached)

    @staticmethod
    def _offers_to_clip(client: StoreClient[Any]) -> list[StoreOffer]:
        all_unclipped_offers = [o for o in client.offers() if o.unclipped]
        unclipped_offers = [o for o in all_unclipped_offers if o.supported]
        if unknown_count := (
            len(all_unclipped_offers) - len(unclipped_offers)
        ):
            log.warning(
                "Skipping %d offers with unknown offer types",
                unknown_count,
            )
        return unclipped_offers

    def _send_results(
        self,
        account: Account,
        clipped_offers: list[StoreOffer],
        limit_reached: ClipLimitReached | None,
    ) -> None:
        notes: list[str] = []
        if limit_reached:
            if not clipped_offers:
                log.info("Nothing clipped, since the card is full")
                return
            notes.append(
                f"Stopped early: {limit_reached}. Use or unclip coupons to"
                " make room for more."
            )
        self.notify_destination.send(
            ResultsNotification(
                account=account, offers=clipped_offers, notes=notes
            )
        )

    def yield_delay(self, iterable: Iterable[T]) -> Generator[T, None, None]:
        for count, item in enumerate(iterable):
            delay_time = 0.0
            if self.sleep_level < 2:
                if self.sleep_level < 1 and count and count % 12 == 0:
                    if count % 48 == 0:
                        delay_time = random.uniform(15.0, 25.0)  # noqa: S311
                    else:
                        delay_time = random.uniform(4.0, 8.0)  # noqa: S311
                    delay_time = round(delay_time, 2)
                else:
                    delay_time = random.uniform(0.3, 0.8)  # noqa: S311
            if delay_time:
                if delay_time >= 1:
                    log.debug("Waiting %d seconds", delay_time)
                time.sleep(delay_time)
            yield item
