# Calendar Screen Project

A Raspberry Pi wall display for calendars, local weather, and a clock.

## Getting started

See [INSTALL.md](./INSTALL.md) for the install script and step-by-step setup on
Raspberry Pi, Windows, macOS, and Linux. For a dedicated Raspberry Pi OS kiosk,
see the [Pi deployment guide](./docs/DEPLOY.md). For restart, log, update and
`dashboard` command-line commands, see the [command reference](./docs/COMMANDS.md).

The project targets Python 3.11 and uses `src/dashboard/models.py` as the
authoritative schema for the generated `data.json` file.

## Calendar tools

- `python -m dashboard fetch-calendars --days 30` fetches and lists configured
  calendar events.
- `python -m dashboard layout-preview --today 2026-03-08` prints a terminal
  preview using the pure layout services in `src/dashboard/services/`.
- `python -m dashboard fetch-weather [--compare]` prints normalized weather
  data or compares the NWS and Open-Meteo providers. Local weather icons are in
  `static/icons/`; provider failures use the configured fallback when available.

## Calendar options

Set these per calendar in `config/config.yaml` (copy new keys over from
`config/config.example.yaml`; your own file is not tracked by git):

- `type: us_holidays` adds a built-in US holiday calendar. It needs no URL and
  no network. List names in `exclude` to hide holidays, for example
  `exclude: ["Valentine's Day"]`.
- `emoji: "⚽"` puts an emoji in front of every event title from that
  calendar. On the Pi, install `fonts-noto-color-emoji` (the installer does).
  Windows does not draw flag emoji, so prefer non-flag emoji.
- `calendar_view.min_weeks` / `max_weeks` set how many weeks are shown. The page
  shows as many as fit, never fewer than `min_weeks` (long days fold into
  "+N more"), and stretches them to fill the screen.
- `backgrounds.month_folders: true` also rotates images from a subfolder named
  for the current month inside the backgrounds folder: `12`, `dec`, or
  `december` (any capitalization). Images are chosen at random and new files
  are picked up without a restart.

## Admin page (optional)

`python -m dashboard admin` starts a loopback-only browser page, for a limited
time, for adding calendars and editing colors. It is reached through an SSH
tunnel and never listens on the network. Launch it from your computer with
`deploy/connect-admin.ps1` (Windows) or `deploy/connect-admin.sh`. See
[docs/ADMIN.md](./docs/ADMIN.md). Hand-editing the config files still works.

## Development on Windows

Run `.\dev.ps1` from the repository root (or press Ctrl+Shift+B in VS Code). It
starts the app with `--dev`, which re-renders automatically when files in
`templates/` or `static/` change, so a normal browser refresh shows your edits.
Other modes: `.\dev.ps1 -Fresh`, `.\dev.ps1 -Mode sample -Scenario busy`,
`.\dev.ps1 -Mode test`, and `.\dev.ps1 -Mode check`.

## Dashboard rendering

- `python -m dashboard fetch-once` fetches configured sources and atomically
  updates `cache/state.json`, retaining last-known-good calendar or weather
  data when an individual source fails.
- `python -m dashboard render` renders that state to `output/index.html` and
  `output/data.json`.
- `python -m dashboard render --sample --scenario normal` renders the committed
  sample data without using the local config or contacting external services.
  Other scenarios are `busy`, `empty`, `long-titles`, `stale`, `offline`, and
  `night`.
- `python -m dashboard check-budget` checks the generated page/assets against
  the page-size and background-image limits.

The page is designed for a 1080x1920 portrait kiosk display. Open
`output/index.html` in Chromium or serve `output/` over HTTP so the page can
poll `data.json` and rotate generated backgrounds.

Run `python -m dashboard run` to start the refresh scheduler and local web
server. It refreshes each calendar and weather source at its configured
interval, serves `output/` on the configured host/port, and exposes
URL-free source health at `/healthz`. The cached page is rendered before
network refreshes begin.

- **Color palette page:** while the dashboard is running, open
  `http://<pi-address>:8080/static/colors.html` to see every color in
  `config/colors.yaml` drawn the way the calendar uses it (multi-day bar,
  confirmed event, tentative event), with text-contrast checks. Edit swatches,
  add or delete colors, then copy or download the generated YAML. This page does
  not write files itself; to save colors directly use the admin page (see above),
  which keeps your edits in `config/colors.local.yaml`. Calendars refer to colors by name via `color:` in
  `config/config.yaml`.

- `python -m dashboard doctor` checks the configuration, source connectivity,
  timezone/NTP, free disk space, and rendered page without printing feed URLs.
- Raspberry Pi OS Bookworm deployment and kiosk setup are documented in
  [docs/DEPLOY.md](./docs/DEPLOY.md).
