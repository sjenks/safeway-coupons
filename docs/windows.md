---
title: Running on Windows
icon: lucide/app-window
---

# Running on Windows

safeway-coupons runs on Windows with [Google Chrome][google-chrome] installed.
Install it with [`uv`][uv-tool] by running this in a git checkout of this fork:

```sh
uv tool install .
```

`uv tool install` places `safeway-coupons.exe` in uv's tool executables
directory. To see this directory, run `uv tool dir --bin`. If `safeway-coupons`
isn't found afterward, run `uv tool update-shell` and open a new terminal.

Add accounts and sign in from PowerShell or Command Prompt as described in
[Store accounts](accounts.md),
for example:

```sh
safeway-coupons accounts add fredmeyer
safeway-coupons --login-only --no-headless
```

Windows doesn't include `sendmail`, so use `--no-notify` (`-n`) when clipping
coupons on Windows, unless you have a `sendmail` compatible program to pass
with `--sendmail`.

To clip coupons each day, create a scheduled task with Task Scheduler. For
example, to run each day at 7:00 AM, run this in Command Prompt or PowerShell,
replacing `C:\Users\you\.local\bin` with the directory shown by
`uv tool dir --bin`:

```bat
schtasks /Create /SC DAILY /TN safeway-coupons /TR "C:\Users\you\.local\bin\safeway-coupons.exe --no-notify" /ST 07:00
```

If the path contains spaces, quote it within the `/TR` value using `\"` in
Command Prompt, such as
`/TR "\"C:\Users\First Last\.local\bin\safeway-coupons.exe\" --no-notify"`.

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
* With `--no-notify`, a scheduled run's output is lost when its console window
  closes. To keep a log, run it through `cmd /c` and redirect the output, for
  example
  `/TR "cmd /c C:\Users\you\.local\bin\safeway-coupons.exe --no-notify >> C:\Users\you\safeway-coupons.log 2>&1"`.

[google-chrome]: https://www.google.com/chrome/
[uv-tool]: https://docs.astral.sh/uv/guides/tools/
