---
title: Fred Meyer and QFC
icon: lucide/store
---

# Fred Meyer and QFC

Fred Meyer and QFC are Kroger family stores which share Kroger's website
platform, so safeway-coupons handles both the same way.

**Status:** Fred Meyer and QFC support is new. Signing in and clipping coupons
have been confirmed with a real account, but how long a saved sign in session
lasts (including across browser restarts) has not.

## Adding an account

```sh
safeway-coupons accounts add fredmeyer [account-name] [sign-in-email]
safeway-coupons accounts add qfc [account-name] [sign-in-email]
```

See [Store accounts](accounts.md) for more about configuring accounts.

## Bot protection

These sites are protected by Akamai bot protection, which blocks ordinary HTTP
clients. Unlike Safeway, where coupons are clipped with HTTP requests after
signing in, every request to list or clip Fred Meyer and QFC coupons is made
from within the signed in page in Google Chrome, which stays open for the whole
run. Requests may still be refused based on your IP's reputation or how many
requests are made. If safeway-coupons reports that the store refused requests,
try again later.

## Signing in

The first sign in is easiest with the browser window visible:

```sh
safeway-coupons --login-only --no-headless
```

safeway-coupons fills in the sign in form and checks "Keep me signed in", so
later runs can reuse the signed in session saved in the account's persistent
browser profile (see [Local data storage](storage.md)). If the site still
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

## Coupon limit and clipping order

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
