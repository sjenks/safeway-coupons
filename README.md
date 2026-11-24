# safeway-coupons

Automatic coupon clipper for Safeway's online "Safeway for U" coupons

[![License](https://img.shields.io/github/license/smkent/safeway-coupons)](https://github.com/smkent/safeway-coupons/blob/main/COPYING)
[![PyPI](https://img.shields.io/pypi/v/safeway-coupons)](https://pypi.org/project/safeway-coupons/)
[![Python](https://img.shields.io/pypi/pyversions/safeway-coupons)](https://pypi.org/project/safeway-coupons/)
[![CI](https://github.com/smkent/safeway-coupons/actions/workflows/ci.yaml/badge.svg)](https://github.com/smkent/safeway-coupons/actions/workflows/ci.yaml)
[![Coverage](https://codecov.io/gh/smkent/safeway-coupons/branch/main/graph/badge.svg)](https://codecov.io/gh/smkent/safeway-coupons)
[![Renovate](https://img.shields.io/badge/renovate-enabled-brightgreen?logo=renovatebot)](https://renovatebot.com)
[![GitHub stars](https://img.shields.io/github/stars/smkent/safeway-coupons?style=social)](https://github.com/smkent/safeway-coupons)

**safeway-coupons** is a tool that will log in to an account on safeway.com,
and attempt to select all of the "Safeway for U" electronic coupons on the site
so they don't have to each be clicked manually.

This fork also clips digital coupons for Fred Meyer and QFC, Kroger family
stores which share Kroger's website platform. Each configured account belongs
to one store, and accounts for different stores can be clipped in the same run.

## Supported stores

| Store | Store key | Website |
|---|---|---|
| Safeway (default) | `safeway` | [safeway.com](https://www.safeway.com/) |
| Fred Meyer | `fredmeyer` | [fredmeyer.com](https://www.fredmeyer.com/) |
| QFC | `qfc` | [qfc.com](https://www.qfc.com/) |

The store key is used with `accounts add --store` and as an account's `store`
value in `accounts.toml` (see
[Accounts configuration](#accounts-configuration)).

## Design notes

Safeway's sign in page is protected by a web application firewall (WAF).
safeway-coupons performs authentication using Google Chrome. Authentication may
fail based on your IP's reputation, either by presenting an interactive
challenge or denying sign in attempts altogether.

safeway-coupons currently does not have support for prompting the user to solve
interactive challenges.

Safeway's sign in page may also require verifying a new device with a
multi-factor authentication (MFA) verification code. To reduce how often this
happens, a persistent Google Chrome profile directory is created for each
account and reused for logins with the same account. Once a signed in session is
established, coupon clipping is performed using HTTP requests via
[requests][requests].

Fred Meyer and QFC work differently. See
[Fred Meyer and QFC (Kroger) notes](#fred-meyer-and-qfc-kroger-notes).

## Installation and usage

### Prerequisites

* [Google Chrome][google-chrome]
  (for authentication performed via [patchright][patchright]).
* Optional: `sendmail` (for email support, not available on Windows)

### Installation

Installation with [`uv`][uv-tool] or [`pipx`][pipx] is recommended:

```sh
uv tool install safeway-coupons
```

```sh
pipx install safeway-coupons
```

Installation with `pip` is also available:

```sh
pip install safeway-coupons
```

The `safeway-coupons` package on PyPI is upstream safeway-coupons, which
supports Safeway only. To use this fork's Fred Meyer and QFC support, install
from a git checkout of this fork instead, by running this in the checkout
directory:

```sh
uv tool install .
```

After updating the checkout (such as with `git pull`), run
`uv tool install --reinstall .` to install the updated version.

### Usage

For best results, run this program once a day or so with a cron daemon. On
Windows, use Task Scheduler (see [Running on Windows](#running-on-windows)).

For full usage options, run

```sh
safeway-coupons --help
```

### Accounts configuration

**safeway-coupons** can clip coupons for one or more accounts, at any of the
[supported stores](#supported-stores), in a single run.

Commands are provided for managing accounts. The most useful commands are
listed below. For a full list of account management commands, run:

```sh
safeway-coupons accounts --help
```

#### Accounts file location

Account configuration is stored within `accounts.toml` in the local config
directory. To see the `accounts.toml` path, run:

```sh
safeway-coupons accounts path
```

#### Adding a new account

An account is referred to by a name you choose (similar to a label). Account
names are converted to lower case and may not contain spaces or slashes.

To add a new account, run:

```sh
safeway-coupons accounts add [account-name] [sign-in-email]
```

If `account-name` or `sign-in-email` from the above example are omitted,
`accounts add` will prompt for them interactively.

`accounts add` will prompt for an optional email sender and/or email recipient
address, for use if email summaries are enabled. These may be left blank to use
the sign in email instead.

Each account belongs to one [store](#supported-stores). After the sign in
email, `accounts add` prompts for the store (`safeway`, `fredmeyer` or `qfc`,
defaulting to `safeway`). To choose the store on the command line instead, use
`-s`/`--store`. For example, to add a Fred Meyer account:

```sh
safeway-coupons accounts add --store fredmeyer [account-name] [sign-in-email]
```

#### Listing configured accounts

To list all configured accounts, run:

```sh
safeway-coupons accounts list
```

The list includes each account's store.

#### Updating an account password

To update the saved password for a configured account, run:

```sh
safeway-coupons accounts set-password <account-name>
```

#### Removing an account

To remove a configured account, run:

```sh
safeway-coupons accounts remove <account-name>
```

An account's persistent data, such as its browser profile, is not deleted
automatically. The `accounts remove` command shows the location of this
directory when an account is deleted.

#### Example `accounts.toml`

Each account is named using a [TOML table][toml-table] name placed within the
top level `accounts` table, e.g. `[accounts.(name)]`. Account names are
converted to lower case and may not contain spaces or slashes.

An example `accounts.toml`:

```toml
[accounts.main]
username = "safeway.account@example.com"
password = "base64:<base64-encoded password>"

# Optional summary email settings for "main" account
notify.email.to = "your.email@example.com"
notify.email.from = "sender@example.com"

[accounts.second]
username = "another.safeway.account@example.com"
password = "base64:<base64-encoded password>"
notify.email.to = "other.email@example.com"  # Optional

# A Fred Meyer account
[accounts.fredmeyer]
store = "fredmeyer"
username = "fred.meyer.account@example.com"
password = "base64:<base64-encoded password>"

# A QFC account
[accounts.qfc]
store = "qfc"
username = "qfc.account@example.com"
password = "base64:<base64-encoded password>"
notify.email.to = "your.email@example.com"  # Optional
```

An account's `store` value is one of the store keys listed in
[Supported stores](#supported-stores): `safeway`, `fredmeyer` or `qfc`.
Accounts without a `store` value are Safeway accounts, so existing
`accounts.toml` files keep working without changes.

#### Migration from legacy ini-style configuration file

safeway-coupons previously supported an ini-style accounts configuration file
used with the now deprecated `-c`/`--accounts-config` option.

To import accounts from a legacy ini-style accounts configuration file, run:

```sh
safeway-coupons accounts import path/to/legacy/accounts/file
```

#### Migration from legacy environment variable account configuration

safeway-coupons previously supported using environment variables to configure a
single account. If legacy account configuration environment variables are set,
a warning is logged and `accounts.toml` is ignored.

Legacy environment variable based account configuration may be removed in a
future release. To migrate:

* Unset environment variables beginning with `SAFEWAY_ACCOUNT_`
* Configure the account by running:

```sh
safeway-coupons accounts add [account-name] [sign-in-email]
```

### Multi-factor authentication (MFA) verification codes

Safeway's sign in page will ask for an MFA code when signing in from a new
device, and occasionally on other logins.

When run interactively, safeway-coupons can request Safeway's sign in page to
send an MFA code to the first listed destination for your account (e.g. email or
text). safeway-coupons will then prompt for the code in the terminal to complete
sign in. To sign in interactively with an MFA code, run:

```sh
safeway-coupons --login-only
```

Scheduled and noninteractive invocations of safeway-coupons cannot obtain or
enter MFA verification codes. If the sign in page asks for an MFA code,
safeway-coupons exits with an error message. When this happens, run
safeway-coupons interactively to refresh your sign in session.

Signing in to Fred Meyer and QFC accounts works differently. See
[Fred Meyer and QFC (Kroger) notes](#fred-meyer-and-qfc-kroger-notes).

### Fred Meyer and QFC (Kroger) notes

Fred Meyer and QFC are Kroger family stores which share Kroger's website
platform, so safeway-coupons handles both the same way.

**Status:** Fred Meyer and QFC support is new. Loading the coupons and sign in
pages and listing coupons have been tested against both live sites, but signing
in, clipping coupons, and how long a saved sign in session lasts (including
across browser restarts) have not yet been confirmed with a real account.

#### Bot protection

These sites are protected by Akamai bot protection, which blocks ordinary HTTP
clients. Unlike Safeway, where coupons are clipped with HTTP requests after
signing in, every request to list or clip Fred Meyer and QFC coupons is made
from within the signed in page in Google Chrome, which stays open for the whole
run. Requests may still be refused based on your IP's reputation or how many
requests are made. If safeway-coupons reports that the store refused requests,
try again later.

#### Signing in

The first sign in is easiest with the browser window visible:

```sh
safeway-coupons --login-only --no-headless
```

safeway-coupons fills in the sign in form and checks "Keep me signed in", so
later runs can reuse the signed in session saved in the account's persistent
browser profile (see [Data storage](#data-storage)). If the site still
remembers the sign in, it signs in again without showing the form. If the site
asks for any verification, such as a code sent by email, complete it in the
browser window, then press Enter in the terminal when prompted. If the account
has no saved password, type the password in the browser window instead.

Clipping needs a loyalty card on the account. If the account has none,
safeway-coupons exits with an error saying so.

Coupons are listed for the store selected on your account. If safeway-coupons
reports that it is unable to determine the selected store, choose a store on
the site in the browser window during `--login-only --no-headless`.

When the saved session expires, safeway-coupons signs in again using the saved
password. If the site asks for verification, or the account has no saved
password, the run exits with an error. When this happens, run
`safeway-coupons --login-only --no-headless` again.

To check whether each account is still signed in, without signing in, run:

```sh
safeway-coupons --login-only --pretend
```

#### Coupon limit and clipping order

A Fred Meyer or QFC card holds at most 250 digital coupons at a time (expired
and redeemed coupons don't count toward the limit). To make the most of the
limit, coupons worth a dollar amount off are clipped first, highest value
first. Other offers, such as sale prices, fuel points and percent off coupons,
are clipped after them, and coupons only for Boost members are tried last.
Expired coupons and coupons the site says can't be added to your card are
skipped. Coupons the site turns down when clipping (for example, already
clipped, no longer available, or Boost only) are logged as skipped and don't
count as errors.

When the card is full, safeway-coupons stops clipping for that account without
an error. The summary email says how many coupons were clipped and that the
card is full. If the card was already full, nothing is clipped and no email is
sent.

If clipping stops partway because of an error, such as the sign in session
expiring or the store refusing requests, the error email lists the coupons that
were clipped before the error.

### Data storage

Local data storage defaults to these locations:

* [User config directory (see `user_config_dir`)][platformdirs-docs] for user
  configuration such as accounts
* [User state directory (see `user_state_dir`)][platformdirs-docs] for
  persistent state such as browser profiles

To view local data storage locations, run:

```sh
safeway-coupons storage list
```

### Running on Windows

safeway-coupons runs on Windows with [Google Chrome][google-chrome] installed.
Install it with [`uv`][uv-tool] by running this in a git checkout of this fork:

```sh
uv tool install .
```

`uv tool install` places `safeway-coupons.exe` in uv's tool executables
directory. To see this directory, run `uv tool dir --bin`. If `safeway-coupons`
isn't found afterward, run `uv tool update-shell` and open a new terminal.

Add accounts and sign in from PowerShell or Command Prompt as described above,
for example:

```sh
safeway-coupons accounts add --store fredmeyer
safeway-coupons --login-only --no-headless
```

Windows doesn't include `sendmail`, so use `--no-email` (`-n`) when clipping
coupons on Windows, unless you have a `sendmail` compatible program to pass
with `--sendmail`.

To clip coupons each day, create a scheduled task with Task Scheduler. For
example, to run each day at 7:00 AM, run this in Command Prompt or PowerShell,
replacing `C:\Users\you\.local\bin` with the directory shown by
`uv tool dir --bin`:

```bat
schtasks /Create /SC DAILY /TN safeway-coupons /TR "C:\Users\you\.local\bin\safeway-coupons.exe --no-email" /ST 07:00
```

If the path contains spaces, quote it within the `/TR` value using `\"` in
Command Prompt, such as
`/TR "\"C:\Users\First Last\.local\bin\safeway-coupons.exe\" --no-email"`.

To run the task once to try it, and then see its result (`Last Result` is `0`
when the run succeeded), run:

```bat
schtasks /Run /TN safeway-coupons
schtasks /Query /TN safeway-coupons /V /FO LIST
```

Some notes on scheduled runs:

* A task created this way runs only while you are logged in to Windows, and
  shows a console window while it runs. To also run while you are logged out,
  add `/RU <your-windows-username> /RP` to the `schtasks /Create` command,
  which prompts for your Windows password.
* A run with `--no-headless` shows a browser window, so it needs you to be
  logged in to Windows. Scheduled runs which might happen while you are logged
  out should use the default headless mode.
* If the computer is asleep or off at the scheduled time, the run is skipped.
  To run it as soon as possible afterward, open the task in Task Scheduler and
  enable "Run task as soon as possible after a scheduled start is missed" on
  the Settings tab.
* With several accounts, consider adding `--continue-on-error` (`-E`) so an
  error for one account doesn't stop clipping for the others.
* With `--no-email`, a scheduled run's output is lost when its console window
  closes. To keep a log, run it through `cmd /c` and redirect the output, for
  example
  `/TR "cmd /c C:\Users\you\.local\bin\safeway-coupons.exe --no-email >> C:\Users\you\safeway-coupons.log 2>&1"`.

## Installation and usage with Docker Compose

A Docker container is provided which runs safeway-coupons with cron. The cron
schedule may be configured using environment variables.

Example `compose.yaml`:

```yaml
services:
  safeway-coupons:
    image: ghcr.io/smkent/safeway-coupons:latest
    environment:
      CRON_SCHEDULE: 0 2 * * *  # Run at 2:00 AM UTC each day
      # TZ: Antarctica/McMurdo  # Optional time zone to use instead of UTC
      # SMTPHOST: your.smtp.host  # Optional SMTP host for sending summary emails
      # EXTRA_ARGS: --verbose  # Optional
    restart: unless-stopped
    volumes:
      - ./config:/storage/config:rw
      - state:/storage/state:rw

volumes:
  state:
```

With this example, account configuration is stored at `./config/accounts.toml`.

The published `ghcr.io/smkent/safeway-coupons` image is built from upstream
safeway-coupons, which supports Safeway only. To use this fork's Fred Meyer and
QFC support with Docker, build the container locally from this fork (see
[Building a container locally](#building-a-container-locally-with-docker-compose)).

### Accounts configuration

To run specific safeway-coupons commands within a Docker compose configured
container, run:

```
docker compose run --rm safeway-coupons [command-arguments]
```

Accounts configuration with Docker uses the same accounts management commands
described in the main Installation and usage /
[Accounts configuration](#accounts-configuration) section. Examples:

* `docker compose run --rm safeway-coupons accounts add`
* `docker compose run --rm safeway-coupons accounts list`
* `docker compose run --rm safeway-coupons accounts set-password <account-name>`
* `docker compose run --rm safeway-coupons accounts remove <account-name>`

After configuring accounts, run safeway-coupons once to sign in to each of the
accounts, and enter any multi-factor authentication (MFA) verification codes if
prompted:

* `docker compose run --rm safeway-coupons --login-only`

Note that running safeway-coupons in a Docker container with no command
arguments (such as simply `docker compose run --rm safeway-coupons`) will run
the cron service instead of running safeway-coupons interactively.

#### Migration from legacy ini-style configuration file

safeway-coupons previously supported an ini-style accounts configuration file
used in Docker with the `SAFEWAY_ACCOUNTS_FILE` environment variable.

To import accounts from a legacy ini-style accounts configuration file using
`SAFEWAY_ACCOUNTS_FILE`:

* Ensure the container mounts a volume at `/storage/config` similar to the
  `compose.yaml` example. (Keep the `SAFEWAY_ACCOUNTS_FILE` environment variable
  and volume mount until a later step.)
* Convert the saved accounts to the new format and location by running:

```sh
docker compose run --rm safeway-coupons accounts import
```

* Remove the `SAFEWAY_ACCOUNTS_FILE` environment variable and associated volume
  mount from your Docker compose configuration (`compose.yaml`)
* Restart the service:

```sh
docker compose up -d
```

#### Migration from legacy environment variable account configuration

safeway-coupons previously supported using environment variables to configure a
single account. If legacy account configuration environment variables are set,
a warning is logged and `accounts.toml` is ignored.

Legacy environment variable based account configuration may be removed in a
future release. To migrate:

* Ensure the container mounts a volume at `/storage/config` similar to the
  `compose.yaml` example.
* Remove environment variables beginning with `SAFEWAY_ACCOUNT_` from your
  Docker compose configuration (`compose.yaml`)
* Configure the account by running:

```sh
docker compose run --rm safeway-coupons accounts add [account-name] [sign-in-email]
```

* Restart the service:

```sh
docker compose up -d
```

### Container usage

Start the container by running:

```sh
docker compose up -d
```

Debugging information can be viewed in the container log:

```sh
docker compose logs -f
```

Stop the container by running:

```sh
docker compose down
```

## Development

### Building a container locally with `docker compose`

To build the safeway-coupons container locally when using `docker compose`,
replace the `image:` line in your `compose.yaml` with `build: .`:

```yaml
services:
  safeway-coupons:
    # image: ghcr.io/smkent/safeway-coupons:latest  # Removed
    build: .
# [...]
```

Then, when using `docker compose up -d`, include `--build`:

```sh
docker compose up --build -d
```

## License

Copyright (C) 2012 Stephen Kent and contributors

Licensed under the GNU General Public License v3.0 or later
([`GPL-3.0-or-later`](https://github.com/smkent/safeway-coupons/blob/main/COPYING)).

## Project template

This project is based on and maintained with [copier-project][copier-project].

[copier-project]: https://smkent.github.io/copier-project
[google-chrome]: https://www.google.com/chrome/
[patchright]: https://github.com/Kaliiiiiiiiii-Vinyzu/patchright-python
[pipx]: https://pipx.pypa.io
[platformdirs-docs]: https://platformdirs.readthedocs.io/en/stable/platforms.html
[requests]: https://requests.readthedocs.io/en/latest/
[toml-table]: https://toml.io/en/v1.1.0#table
[uv-tool]: https://docs.astral.sh/uv/guides/tools/
