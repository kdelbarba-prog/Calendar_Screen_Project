# Command reference

Every command you are likely to need, in one place: restarting services,
checking logs, the `dashboard` command-line tool, updating, and development.
Paths assume the Raspberry Pi layout from [DEPLOY.md](./DEPLOY.md): the project
in `/opt/calendar-screen`, the app running as the `wallcalendar` user.

Contents:

1. [Quick cheat sheet](#quick-cheat-sheet)
2. [Services on the Pi](#services-on-the-pi)
3. [Logs](#logs)
4. [The `dashboard` command](#the-dashboard-command)
5. [Update and reinstall](#update-and-reinstall)
6. [Display and kiosk](#display-and-kiosk)
7. [Health and system checks](#health-and-system-checks)
8. [Files and permissions](#files-and-permissions)
9. [Admin page](#admin-page)
10. [Development](#development)
11. [Reboot and power](#reboot-and-power)

## Quick cheat sheet

| I want to... | Command |
| --- | --- |
| Restart the dashboard app | `sudo systemctl restart dashboard.service` |
| Restart the browser on the screen | `systemctl --user restart dashboard-kiosk.service` (see [user services](#user-services-chromium-kiosk-soak-monitor)) |
| Check the app is healthy | `curl http://127.0.0.1:8080/healthz` |
| Watch the app log live | `sudo journalctl -u dashboard.service -f` |
| Run the full self-check | `sudo -u wallcalendar /opt/calendar-screen/.venv/bin/python -m dashboard doctor` |
| Pull updates and apply them | see [Update and reinstall](#update-and-reinstall) |
| Reboot the Pi | `sudo reboot` |

## Services on the Pi

There are two kinds of service. The **system service** runs the dashboard app
and needs `sudo`. The **user services** run the Chromium kiosk and the monitors
inside the `wallcalendar` desktop session and are managed with
`systemctl --user`.

| Unit | Kind | What it does |
| --- | --- | --- |
| `dashboard.service` | system | The dashboard app: refreshes calendars and weather, serves the page on `127.0.0.1:8080`. Starts at boot, restarts itself 3 seconds after a crash or a config save. |
| `dashboard-kiosk.service` | user | Waits for `/healthz`, then runs Chromium fullscreen. |
| `dashboard-soak.service` | user | Writes one health line per hour to `~/soak.log`. |
| `dashboard-chromium-restart.timer` | user | Restarts the kiosk browser every day at 04:00. |
| `dashboard-chromium-restart.service` | user | The one-shot job the timer runs. |
| `var-log-dashboard.mount` | system | 16 MiB RAM disk at `/var/log/dashboard`. |

### Dashboard app (system service)

Run these as an administrator on the Pi (or over SSH).

```sh
sudo systemctl status dashboard.service          # is it running?
sudo systemctl restart dashboard.service         # restart (use after code or .env changes)
sudo systemctl stop dashboard.service            # stop
sudo systemctl start dashboard.service           # start
sudo systemctl enable dashboard.service          # start at boot (the installer already does this)
sudo systemctl disable dashboard.service         # do not start at boot
sudo systemctl is-active dashboard.service       # prints "active" or "inactive"
sudo systemctl is-enabled dashboard.service      # prints "enabled" or "disabled"
sudo systemctl show dashboard.service -p NRestarts --value   # how many times it has restarted
sudo systemctl daemon-reload                     # after editing a .service file
```

A restart is quick. The page is rendered from the cache first, so the screen
keeps showing the last good data while sources refresh.

When do you need to restart it?

- **Calendars, colors, settings saved from the admin page, or edits to
  `config/config.yaml` or `config/colors.local.yaml`:** nothing to do. The app
  watches the files, checks the new configuration loads, and restarts itself
  (an invalid configuration is logged and ignored).
- **Edits to `.env` (feed URLs, secrets):** restart by hand.
  `sudo systemctl restart dashboard.service`
- **After `git pull` or an installer run:** restart by hand.
- **Edits to `templates/` or `static/`:** also restart (only `run --dev` picks
  these up automatically).

### User services (Chromium kiosk, soak monitor)

These belong to the `wallcalendar` user. The simplest way is to run them in a
terminal on the Pi itself, logged in as `wallcalendar`:

```sh
systemctl --user status dashboard-kiosk.service
systemctl --user restart dashboard-kiosk.service     # restart the browser on the screen
systemctl --user stop dashboard-kiosk.service
systemctl --user start dashboard-kiosk.service
systemctl --user restart dashboard-soak.service
systemctl --user daemon-reload                       # after editing a user .service file
systemctl --user list-timers                         # shows the 04:00 browser restart timer
systemctl --user status dashboard-chromium-restart.timer
systemctl --user enable --now dashboard-chromium-restart.timer
systemctl --user disable --now dashboard-chromium-restart.timer   # stop the nightly restart
systemctl --user start dashboard-chromium-restart.service         # run that restart right now
```

**From SSH or another account**, `systemctl --user` needs to find the
`wallcalendar` session. The standard way is to point it at that user's runtime
directory:

```sh
sudo -u wallcalendar XDG_RUNTIME_DIR=/run/user/$(id -u wallcalendar) \
  systemctl --user restart dashboard-kiosk.service
```

This works only while `wallcalendar` is logged in to the desktop (the kiosk
setup uses auto-login, so normally it is). If it fails with "Failed to connect
to bus", the desktop session is not running: see [Reboot and
power](#reboot-and-power).

The kiosk service needs `WAYLAND_DISPLAY` and `XDG_RUNTIME_DIR` from the labwc
session. If a restart over SSH leaves a black screen, restart it from a terminal
inside the desktop session, or log out and in (or reboot) so the autostart file
imports the environment again.

### Start everything / stop everything

```sh
# Stop the screen and the app
systemctl --user stop dashboard-kiosk.service            # as wallcalendar
sudo systemctl stop dashboard.service

# Start them again (app first, the kiosk waits for it anyway)
sudo systemctl start dashboard.service
systemctl --user start dashboard-kiosk.service           # as wallcalendar
```

## Logs

The journal is stored in RAM (`Storage=volatile`, 64 MiB) to protect the SD
card, so **logs are lost on reboot**.

```sh
sudo journalctl -u dashboard.service -n 100 --no-pager   # last 100 lines
sudo journalctl -u dashboard.service -f                  # follow live (Ctrl+C to stop)
sudo journalctl -u dashboard.service --since "1 hour ago" --no-pager
sudo journalctl -u dashboard.service -p warning --no-pager   # warnings and errors only
sudo journalctl -u dashboard.service -b --no-pager       # everything since the last boot
sudo journalctl --disk-usage                             # how much of the 64 MiB is used

# Browser and monitor (run as wallcalendar, in the desktop session)
journalctl --user -u dashboard-kiosk.service -n 100 --no-pager
journalctl --user -u dashboard-soak.service -n 50 --no-pager

# Soak monitor history (survives reboots; one line per hour)
tail -n 24 /home/wallcalendar/soak.log
```

Each soak line has the timestamp, SoC temperature, `get_throttled` flags,
Chromium and Python memory (MiB), free disk (MiB) and the service restart
count.

## The `dashboard` command

Run it with the project's virtual environment. On the Pi, run it as the
`wallcalendar` user so files keep the right owner:

```sh
cd /opt/calendar-screen
sudo -u wallcalendar .venv/bin/python -m dashboard <command>
```

On other computers use `./.venv/bin/python -m dashboard <command>` (macOS and
Linux) or `.\.venv\Scripts\python.exe -m dashboard <command>` (Windows).

| Command | What it does |
| --- | --- |
| `run` | Start the refresh scheduler and web server (what `dashboard.service` runs). Renders the cached page first. |
| `run --dev` | Same, and re-renders when files in `templates/` or `static/` change. |
| `doctor` | Checks configuration, source connectivity, timezone and NTP, free disk space and the rendered page. Never prints feed URLs. |
| `fetch-once` | Fetches all configured sources once and updates `cache/state.json`, keeping the last good data for any source that fails. |
| `render` | Renders `cache/state.json` to `output/index.html` and `output/data.json`. |
| `render --sample` | Renders the built-in sample data. No config or network needed. |
| `render --sample --scenario <name>` | Sample data with a test look. Names: `normal`, `busy`, `empty`, `long-titles`, `stale`, `offline`, `night`. |
| `check-budget` | Checks the page and background images against the size limits. |
| `fetch-calendars --days 30` | Fetches and lists calendar events for the next N days (default 30). |
| `fetch-weather` | Prints the normalized weather data. |
| `fetch-weather --compare` | Fetches both the NWS and Open-Meteo providers and compares them. |
| `layout-preview` | Prints an ASCII preview of the calendar layout. |
| `layout-preview --today 2026-03-08` | Same, pretending today is that date (`YYYY-MM-DD`). |
| `admin` | Starts the temporary admin page (see [Admin page](#admin-page)). |
| `admin --minutes 45 --port 8082` | Admin page with a custom time limit and port. |
| `--check-config` | Loads and validates `config/config.yaml`; logs "Configuration is valid." or the error. Used by `dev.ps1 -Mode check`. |
| `--help` | Lists the commands. Also works after a command, e.g. `admin --help`. |

Typical use:

```sh
# Is the configuration valid?
sudo -u wallcalendar /opt/calendar-screen/.venv/bin/python -m dashboard --check-config

# Pull fresh data and rebuild the page without waiting for the schedule
sudo -u wallcalendar /opt/calendar-screen/.venv/bin/python -m dashboard fetch-once
sudo -u wallcalendar /opt/calendar-screen/.venv/bin/python -m dashboard render

# Why is a calendar empty?
sudo -u wallcalendar /opt/calendar-screen/.venv/bin/python -m dashboard fetch-calendars --days 14
```

`fetch-once` and `render` while the service is running are safe: the cache is
written atomically. The running app also refreshes on its own schedule, so you
rarely need them on a live display.

## Update and reinstall

```sh
cd /opt/calendar-screen
sudo -u wallcalendar git pull --ff-only
sudo bash deploy/install.sh
sudo systemctl restart dashboard.service
```

- The installer is safe to re-run. It keeps `config/config.yaml`, `.env`, your
  backgrounds and existing labwc autostart lines.
- If `deploy/*.service`, the timer or the kiosk scripts changed, also refresh
  the user services: log out and in (or reboot), or run
  `systemctl --user daemon-reload && systemctl --user restart dashboard-kiosk.service`
  as `wallcalendar`.
- Python dependencies are refreshed by the installer. To do only that:

```sh
cd /opt/calendar-screen
sudo -u wallcalendar .venv/bin/python -m pip install -r requirements.txt -e .
```

First install on a new Pi:

```sh
sudo git clone <repository-url> /opt/calendar-screen
cd /opt/calendar-screen
sudo bash deploy/install.sh
```

Install on a regular computer (not a kiosk):

```sh
python3 deploy/install.py          # macOS, Linux, Raspberry Pi OS
py -3 deploy\install.py            # Windows PowerShell
```

Undo a bad update (look at what changed first):

```sh
cd /opt/calendar-screen
git log --oneline -5
sudo -u wallcalendar git checkout <older-commit>
sudo systemctl restart dashboard.service
# later, return to the latest:
sudo -u wallcalendar git checkout -     # or: git switch <branch>
```

## Display and kiosk

Run these in a terminal inside the labwc desktop session as `wallcalendar`
(Wayland tools need that session).

```sh
wlr-randr                                   # list outputs and modes (find the connector name, e.g. HDMI-A-1)
/opt/calendar-screen/deploy/display-setup.sh        # re-apply rotation, mode and "on"
wlr-randr --output HDMI-A-1 --transform 90          # portrait (use 270 if it is upside down)
wlr-randr --output HDMI-A-1 --mode 3840x2160@30Hz   # pick a mode
wlr-randr --output HDMI-A-1 --on                    # wake the output
xset q                                              # check blanking/DPMS (if xset is available)
```

Display settings live in `/etc/default/dashboard-display`:

```sh
sudo nano /etc/default/dashboard-display
```

```
DASHBOARD_OUTPUT=HDMI-A-1
DASHBOARD_ROTATION=90
DASHBOARD_MODE=
```

Log out and in (or reboot) after editing, or run `display-setup.sh` as above.

Run the kiosk by hand to see errors (stop the service first so there are not
two browsers):

```sh
systemctl --user stop dashboard-kiosk.service
/opt/calendar-screen/deploy/kiosk.sh
```

Changing the web port: update `server.port` in `config/config.yaml`, set
`DASHBOARD_URL` in `/home/wallcalendar/.config/systemd/user/dashboard-kiosk.service`,
then:

```sh
systemctl --user daemon-reload                  # as wallcalendar
systemctl --user restart dashboard-kiosk.service
```

Boot options for 4K60 are in `/boot/firmware/config.txt` (`hdmi_enable_4kp60=1`
under `[all]`); reboot after changing it.

## Health and system checks

```sh
curl -s http://127.0.0.1:8080/healthz            # app health, no URLs or secrets
curl -s http://127.0.0.1:8080/data.json | head   # the data the page shows
ls -l /opt/calendar-screen/output/index.html     # the rendered page exists?
ls -l /opt/calendar-screen/cache/state.json      # last good fetched data

vcgencmd measure_temp                            # SoC temperature
vcgencmd get_throttled                           # 0x0 means no throttling or under-voltage
free -h                                          # memory
df -h /                                          # disk space
uptime                                           # load and time since boot
timedatectl                                      # clock, timezone, NTP sync
ss -ltnp | grep 8080                             # what is listening on the dashboard port
ps aux | grep -E "dashboard|chromium" | grep -v grep
```

`doctor` bundles most of the software checks:

```sh
sudo -u wallcalendar /opt/calendar-screen/.venv/bin/python -m dashboard doctor
```

## Files and permissions

| Path | Purpose |
| --- | --- |
| `/opt/calendar-screen/config/config.yaml` | Calendars and settings (yours, not tracked by git) |
| `/opt/calendar-screen/config/colors.local.yaml` | Your added and edited colors (created by the admin page) |
| `/opt/calendar-screen/.env` | Calendar feed URLs and secrets. Keep mode `0600`. |
| `/opt/calendar-screen/backgrounds/` | Background photos (month folders like `12/` are optional) |
| `/opt/calendar-screen/cache/state.json` | Last good fetched data |
| `/opt/calendar-screen/output/` | The generated page (`index.html`, `data.json`) |
| `/etc/default/dashboard-display` | Display output, rotation and mode |
| `/etc/systemd/system/dashboard.service` | The installed system service |
| `/home/wallcalendar/.config/systemd/user/` | The installed user services and timer |
| `/home/wallcalendar/.config/labwc/autostart` | Desktop startup commands |
| `/home/wallcalendar/soak.log` | Hourly health log (persistent) |

```sh
sudo nano /opt/calendar-screen/config/config.yaml       # edit the config (it reloads itself)
sudo nano /opt/calendar-screen/.env                      # edit secrets, then restart the service
sudo chown wallcalendar:wallcalendar /opt/calendar-screen/.env
sudo chmod 600 /opt/calendar-screen/.env
sudo chown -R wallcalendar:wallcalendar /opt/calendar-screen   # fix ownership after editing as root
```

Back up everything that is yours (config, secrets, colors, photos):

```sh
cd /opt/calendar-screen
sudo tar czf ~/calendar-backup-$(date +%F).tar.gz \
  config/config.yaml config/colors.local.yaml .env backgrounds
```

The admin page also keeps the previous version of each file it saves next to it
as `*.bak`. Restore one with `cp config/config.yaml.bak config/config.yaml`. If the app finds a corrupt
cache it moves it to `cache/state.json.bak` and starts empty.

Never paste `.env` contents or feed URLs into chats, issues or logs.

## Admin page

The admin page is not a standing service. Start it from your own computer; it
runs for a limited time and is reachable only through an SSH tunnel.

```sh
# macOS / Linux
deploy/connect-admin.sh pi@192.168.1.50            # 30 minutes
deploy/connect-admin.sh pi@192.168.1.50 60         # 60 minutes
```

```powershell
# Windows PowerShell
.\deploy\connect-admin.ps1 -PiHost pi@192.168.1.50
.\deploy\connect-admin.ps1 -PiHost pi@192.168.1.50 -Minutes 60
```

By hand:

```sh
ssh -L 8081:127.0.0.1:8081 pi@192.168.1.50
cd /opt/calendar-screen && sudo -u wallcalendar .venv/bin/python -m dashboard admin --minutes 30
# open the ADMIN_URL= link it prints; Ctrl+C to stop
```

Optional environment variables for `connect-admin.sh`: `CALENDAR_PI_HOST`,
`CALENDAR_ADMIN_PORT` (default 8081), `CALENDAR_APP_DIR` (default
`/opt/calendar-screen`), `CALENDAR_RUN_AS` (default `wallcalendar`). More in
[ADMIN.md](./ADMIN.md).

## Development

On Windows, `dev.ps1` starts the app with auto re-render and opens a browser:

```powershell
.\dev.ps1                                  # run with --dev and open the browser
.\dev.ps1 -Fresh                           # clear output\ first
.\dev.ps1 -NoBrowser                       # do not open the browser
.\dev.ps1 -Mode sample -Scenario busy      # sample data (normal, busy, empty, long-titles, stale, offline, night)
.\dev.ps1 -Mode test                       # ruff + pytest
.\dev.ps1 -Mode check                      # validate config
```

First-time setup of a development environment:

```sh
python3 -m venv .venv                      # Windows: py -3.11 -m venv .venv
source .venv/bin/activate                  # Windows: .venv\Scripts\Activate.ps1
pip install -r requirements.txt -r requirements-dev.txt
pip install -e .
```

Tests and linting (from the repository root):

```sh
python -m pytest -q                        # all tests (tests marked "live" need real network access)
python -m pytest tests/test_doctor.py -q   # one file
python -m pytest -m "not live" -q          # skip network tests
python -m ruff check .                     # lint
python -m ruff check . --fix               # lint and auto-fix
```

Run the app locally and open <http://127.0.0.1:8080/>:

```sh
python -m dashboard run --dev
```

If a change does not show up, an old server may still hold the port. Find it:

```sh
ss -ltnp | grep 8080                       # macOS/Linux
```

```powershell
Get-NetTCPConnection -LocalPort 8080 -State Listen   # Windows
```

The app restarts itself on a config change only under systemd. Outside systemd
it just logs that a restart is needed. Set `DASHBOARD_RESTART_ON_CONFIG_CHANGE=1`
to make it exit on a change anyway (let a supervisor restart it), or `=0` to
turn the automatic restart off, even under systemd.

## Reboot and power

```sh
sudo reboot                  # restart the Pi; the dashboard and kiosk come back on their own
sudo shutdown -h now         # shut down cleanly (do this before removing power)
sudo shutdown -h +10         # shut down in 10 minutes
sudo shutdown -c             # cancel a scheduled shutdown
```

After a reboot the app starts first, the desktop auto-logs in as
`wallcalendar`, and the autostart file starts the kiosk, the soak monitor and
the nightly timer. Allow a minute or two for the screen to appear. If the screen
stays black or on the desktop:

1. Check the app: `curl http://127.0.0.1:8080/healthz`
2. Check the kiosk (as `wallcalendar`): `systemctl --user status dashboard-kiosk.service`
3. Confirm auto-login to the labwc desktop is still enabled (`sudo raspi-config`,
   System Options, Boot / Auto Login, Desktop Autologin).

Remember the journal is cleared on reboot, so look at the logs **before**
rebooting when you are chasing a problem.
