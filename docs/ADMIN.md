# Admin page

An optional browser page for adding calendars, editing colors, and saving the
result. **You never have to use it**: `config/config.yaml`, `config/colors.yaml`
and `.env` keep working exactly as before, and the page edits those same files.

Nothing is added to the kiosk display, and the admin page is not running unless
you start it.

## How it is kept safe

- It listens on `127.0.0.1` only, so nothing on your network can connect to it.
  You reach it through an SSH tunnel.
- It runs on demand for a limited time (30 minutes by default) and also stops
  after 10 idle minutes, when you click **Stop admin**, or when the SSH session ends.
- Each start prints a random one-time login link. The link works once and
  starts a single browser session.
- Every change needs a per-session security token, a JSON request and (when the
  browser sends one) a matching `Origin`; the `Host` header must be a loopback
  name. These stop other websites from driving the page while the tunnel is open.
- Pages are served with a strict Content-Security-Policy (no inline scripts, no
  outside resources). The code uses only the Python standard library and the
  packages the dashboard already needs.
- Calendar feed URLs are **write-only**: they are saved to `.env` (mode `0600`)
  and never sent back to the browser, logged, or put in `config.yaml`.
- Every save validates with the same rules the dashboard uses, keeps the previous
  file as `*.bak`, and replaces files atomically.

## Start it

From a Windows computer (PowerShell):

```powershell
.\deploy\connect-admin.ps1 -PiHost pi@192.168.1.50
```

From macOS or Linux:

```sh
deploy/connect-admin.sh pi@192.168.1.50
```

Either script starts a timed session on the Pi, opens the tunnel and opens your
browser. Closing the window ends the session. The scripts run the admin as the
`wallcalendar` account (through `sudo -n`) so that saved files stay readable by
the dashboard service. If your login is already `wallcalendar`, no sudo is used.

Options: `deploy/connect-admin.sh pi@192.168.1.50 60` and
`.\deploy\connect-admin.ps1 -PiHost pi@192.168.1.50 -Minutes 60` set the time
limit in minutes (default 30). The environment variables `CALENDAR_PI_HOST`,
`CALENDAR_ADMIN_PORT` (default 8081), `CALENDAR_APP_DIR` (default
`/opt/calendar-screen`) and `CALENDAR_RUN_AS` (default `wallcalendar`) change
the defaults.

By hand, in two steps:

```sh
ssh -L 8081:127.0.0.1:8081 pi@192.168.1.50
# then, in that SSH session:
cd /opt/calendar-screen && sudo -u wallcalendar .venv/bin/python -m dashboard admin --minutes 30
```

Open the `ADMIN_URL=` link it prints. You can use a different local port by
changing the first number in the `-L` option and the port in the browser address;
the login link still works.

## What you can do

- **Calendars:** add ICS feeds and the built-in US holidays, edit name, color,
  emoji, refresh rate and the tentative/declined options, hide individual
  holidays, test a feed (it reports the event count, never the URL), and delete.
- **Colors:** edit any color, add new ones, suggest readable text and tentative
  shades from a background color, and see text-contrast warnings. Edits to a
  shipped color are saved separately and can be reset. A color that a calendar
  uses cannot be deleted.
- **Settings:** the clock and time zone, night dimming, calendar layout, weather
  (provider, fallback, location, units, refresh, contact address) and the
  background image rotation. Each value is range-checked before saving, and a
  change to the image folder must stay inside the project.
- **Backgrounds:** see every photo with a preview, add photos (several at once),
  choose whether a photo is shown every month or only in one month, and delete
  photos. These take effect immediately and need no Save; the display picks them up
  on its next refresh without a restart. Each upload must be a real JPEG, PNG or
  WebP (up to 20 MB). It is checked, scaled to at most 2400 px, and saved as a new
  JPEG, which also strips location data from phone photos. Name clashes get a
  number instead of overwriting. Month-only photos need `backgrounds.month_folders`.
  Photos that ship with the repository show up in `git status` if you delete them.

Changes appear on the display after a short restart (a few seconds). The running
dashboard watches the files, checks that the new configuration loads, and only
then restarts through systemd. An invalid configuration is logged and ignored.
Outside systemd the dashboard logs that a restart is needed; set
`DASHBOARD_RESTART_ON_CONFIG_CHANGE=1` to make it exit on a change anyway.

Command-line options of `python -m dashboard admin`: `--minutes N` (time limit;
`0` means no limit and needs `admin.enabled: true`), `--port N` and
`--exit-on-stdin-eof` (stop when the SSH connection closes; the helper scripts
use it). To stop a session early, click **Stop admin** or press `Ctrl+C`. If a
change needs a restart you do not want to wait for:
`sudo systemctl restart dashboard.service`. See [COMMANDS.md](./COMMANDS.md) for
other commands.

## Where things are saved

| Setting | File |
| --- | --- |
| Calendars and settings | `config/config.yaml` (created from `config.example.yaml` on the first calendar save) |
| Feed URLs | `.env`, under the variable named by each calendar's `url_env_var` |
| Background photos | the `backgrounds.folder` folder (and month subfolders such as `07/`) |
| Added and edited colors | `config/colors.local.yaml` (not tracked by git) |
| Shipped colors | `config/colors.yaml` (never modified) |

Comments, blank lines and the order of everything you did not change are kept
exactly as written. If a file's layout cannot be edited safely, nothing is saved
and you are told to edit it by hand. If you edit a file by hand while the page is
open, the page notices and asks you to reload before saving.

Only the settings listed in the Settings tab can be changed from the page. Ones
that could cut you off (`server`, `admin`) stay hand-edited in `config/config.yaml`.
Only values you actually change are written, so untouched lines stay as they are.

## Admin settings

```yaml
admin:
  enabled: false        # true also allows `--minutes 0` (no automatic stop)
  port: 8081            # must differ from server.port
  session_minutes: 30
  idle_minutes: 10
```
