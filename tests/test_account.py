from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from filelock import FileLock
from pydantic import ValidationError

from safeway_coupons.account import Account, EmailConfig, NotifyConfig
from safeway_coupons.errors import AccountLockedError
from safeway_coupons.models.fields import Password
from safeway_coupons.stores import STORES

if TYPE_CHECKING:
    from pathlib import Path
    from unittest.mock import MagicMock

    from tests.conftest import MainRunner


@pytest.fixture
def new_account(account: Account) -> Account:
    assert not account.lock_file.exists()
    return account


def test_account_lock_nested(new_account: Account) -> None:
    with new_account.lock, pytest.raises(AccountLockedError), new_account.lock:
        pass


def test_account_lock_stale_lock_file(new_account: Account) -> None:
    new_account.lock_file.touch()
    with new_account.lock:
        pass


def test_account_lock_locked(new_account: Account) -> None:
    with (
        FileLock(new_account.lock_file),
        pytest.raises(AccountLockedError),
        new_account.lock,
    ):
        pass


def test_account_lock_released(new_account: Account) -> None:
    for _ in range(2):
        with new_account.lock:
            pass


def test_legacy_accounts_config_with_browser_session(
    main_runner: MainRunner,
    tmp_path: Path,
    mock_browser_driver_enter: MagicMock,
) -> None:
    accounts_file = tmp_path / "test_accounts"
    accounts_file.write_text(
        "[ness@onett.example]\n"
        "password = pk_fire\n"
        "\n"
        "[paula@twoson.example]\n"
        "notify = ness@onett.example\n"
    )
    main_runner("-c", str(accounts_file), "--login-only", match=0)
    expected_accounts = [
        Account(
            name="ness@onett.example",
            username="ness@onett.example",
            password=Password.encode("pk_fire"),
            notify=None,
        ),
        Account(
            name="paula@twoson.example",
            username="paula@twoson.example",
            password=None,
            notify=NotifyConfig(
                email=EmailConfig(
                    mail_from=None,
                    to="ness@onett.example",
                )
            ),
        ),
    ]
    assert [
        call.args[0].account
        for call in mock_browser_driver_enter.call_args_list
    ] == expected_accounts


def test_account_store_default() -> None:
    account = Account(name="ness", username="ness@onett.example")
    assert account.store == "safeway"
    assert account.store_info is STORES["safeway"]
    assert "store" not in account.model_fields_set


@pytest.mark.parametrize(
    ("value", "key", "name"),
    [
        pytest.param("safeway", "safeway", "Safeway", id="safeway"),
        pytest.param("fredmeyer", "fredmeyer", "Fred Meyer", id="fredmeyer"),
        pytest.param("qfc", "qfc", "QFC", id="qfc"),
        pytest.param("FredMeyer", "fredmeyer", "Fred Meyer", id="mixed-case"),
        pytest.param("QFC", "qfc", "QFC", id="upper-case"),
    ],
)
def test_account_store(value: str, key: str, name: str) -> None:
    account = Account(
        name="paula", store=value, username="paula@twoson.example"
    )
    assert account.store == key
    assert account.store_info is STORES[key]
    assert account.store_info.name == name


@pytest.mark.parametrize(
    "value",
    [
        pytest.param("kroger", id="unknown"),
        pytest.param("fred meyer", id="store-name"),
        pytest.param("", id="empty"),
        pytest.param(None, id="none"),
        pytest.param(42, id="int"),
    ],
)
def test_account_store_invalid(value: object) -> None:
    with pytest.raises(
        ValidationError, match="must be one of: safeway, fredmeyer, qfc"
    ):
        Account.model_validate(
            {
                "name": "paula",
                "store": value,
                "username": "paula@twoson.example",
            }
        )


def test_account_store_assignment(account: Account) -> None:
    account.store = "QFC"
    assert account.store == "qfc"
    assert account.store_info is STORES["qfc"]
    with pytest.raises(
        ValidationError, match="must be one of: safeway, fredmeyer, qfc"
    ):
        account.store = "kroger"
    assert account.store == "qfc"
