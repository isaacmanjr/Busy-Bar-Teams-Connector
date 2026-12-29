# BUSY Bar Teams Connector

This application was vibe coded with ChatGPT.

A Windows 11 notification-area application that reads the current user's Microsoft Teams
presence and mirrors it to a Flipper Devices BUSY Bar.

Version 0.3 uses New Teams diagnostic logs by default and adds BUSY Bar battery telemetry to the
Windows tray menu. It does not require Microsoft Entra app registration, tenant consent, a client
ID, or Microsoft sign-in.

Version 0.4.0 adds **Pause Syncing** to the tray menu so you can use other BUSY Bar
functions without the connector taking the display back. It keeps busylib 2.6.1 and
the display recovery behavior for firmware 1.5.1.
See [PATCH_NOTES.md](PATCH_NOTES.md) for changes, verification, and limitations.

## Architecture

The project uses the stock BUSY Bar firmware. The Windows connector reads Teams status locally
and sends the mapped display state through busylib to the BUSY Bar HTTP API.

~~~mermaid
flowchart LR
    A["New Teams local logs"] --> B["Windows tray connector"]
    B --> C["busylib 2.6.1"]
    C --> D["Stock BUSY Bar firmware"]
~~~

No application needs to be installed on the BUSY Bar itself.

Microsoft Graph remains available as an optional source for organizations that approve delegated
Presence.Read. Local logs are the default and require no cloud authentication.

## What it does

- Monitors the current Windows user's New Teams log files.
- Recognizes current presence, meeting, presentation, and call events.
- Handles New Teams log rotation and scans recent logs at startup.
- Connects to the BUSY Bar at the standard USB address 10.0.4.20 or a configured Wi-Fi address.
- Updates the display when status changes, plus a configurable display watchdog (15 seconds).
- Shows TEAMS UNKNOWN when logs are missing, stale, unreadable, or no longer match known formats.
- Provides a tray icon, manual refresh, diagnostics, logs, and Windows startup registration.
- Shows the BUSY Bar battery percentage in the tray icon's right-click menu.
- Retains the Microsoft Graph implementation as an optional source.

## Pause and resume Teams syncing

Right-click the connector icon in the Windows notification area and check **Pause Syncing**.
Once the gray pause icon appears, the connector has finished any pending update and asked
the bar to remove only the display for its configured application name (typically
`teams-presence`). You can then use a timer or another BUSY Bar app. Leave the connector
running in the tray.

While paused, Teams polling, display redraws, retries and battery reads stop. The menu shows
the last battery reading and disables **Refresh now**. If the bar rejects the clear request,
the tray warns you that the last status may still be visible. Syncing stays paused.

Uncheck **Pause Syncing** to read the current Teams status and redraw it immediately, even if
the status is unchanged. Restarting the connector also resumes syncing. Pause applies only to
this tray instance, so close any other connector instances that could write to the same bar.

## Important limitation

Microsoft does not publish a supported local Teams presence API. Local mode reads diagnostic log
records produced by New Teams. It works without Entra permissions, but a future Teams update can
change the log path or record format.

The connector deliberately fails to TEAMS UNKNOWN when it cannot establish a current state. It
does not leave a potentially incorrect busy indication on the bar indefinitely.

## Prerequisites

- Windows 11.
- New Microsoft Teams installed for the current Windows user.
- Python 3.11 or newer when running from source.
- A BUSY Bar connected over USB or reachable over Wi-Fi.

The default New Teams log directory is:

~~~text
%LOCALAPPDATA%\Packages\MSTeams_8wekyb3d8bbwe\
LocalCache\Microsoft\MSTeams\Logs
~~~

Update the BUSY Bar firmware before deployment. The connector defaults to compatibility warnings
so diagnostics remain available when firmware and busylib API versions differ.
Firmware through version 1.2.3 was previously confirmed to work with the earlier connector.
Version 0.4.0 is tested against a mock of firmware 1.5.1's API 27.16.0 using strict library
compatibility checks. Hardware verification on 1.5.1 is still pending.

## Install from source

Open PowerShell in the extracted project directory:

~~~powershell
.\scripts\setup_windows.ps1
~~~

The setup script:

1. Creates an isolated Python virtual environment.
2. Installs the connector.
3. Runs the configuration wizard.
4. Verifies Teams logs and BUSY Bar connectivity.
5. Registers the tray connector to start at Windows sign-in.
6. Starts the connector.

When prompted for the Teams source, accept local_logs.

To skip startup registration:

~~~powershell
.\scripts\setup_windows.ps1 -SkipStartup
~~~

### Upgrade an existing installation to 0.4.0

1. Right-click the existing connector's notification-area icon and select **Exit**.
2. Extract this package into a permanent folder. Keep the old folder for rollback.
3. Open PowerShell in the new folder and run:

~~~powershell
.\scripts\update_windows.ps1
~~~

The script installs the patch, checks the existing configuration and connection, updates the
Windows startup shortcut, and starts the tray connector. It preserves your saved address, PIN,
Teams source, labels, and colors without running the configuration wizard. It detects common
running connector instances and stops the upgrade until you quit them. Python 3.11+ is required,
including when upgrading from a standalone executable to this source package.

Confirm the script reports `busybar-teams 0.4.0` and `busylib 2.6.1`. Version 0.3.2 pinned
busylib to 1.3.0 (API 25.0.0), which produces the outdated-library warning on API 27 firmware.

Allow one polling cycle for status changes. With default settings, an erased display is resent
within about 15-17 seconds while the connector and device HTTP API are responsive.

### Upgrading from version 0.1

Version 0.1 configuration files are treated as Graph configurations for backward compatibility.
Run setup again and enter local_logs at the Teams source prompt:

~~~powershell
.\.venv\Scripts\python.exe -m busybar_teams setup
.\.venv\Scripts\python.exe -m busybar_teams doctor
~~~

## Manual installation

~~~powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install .
.\.venv\Scripts\busybar-teams.exe setup
.\.venv\Scripts\busybar-teams.exe doctor
.\.venv\Scripts\busybar-teams.exe run
~~~

Run the tray application without a console window:

~~~powershell
Start-Process .\.venv\Scripts\pythonw.exe -ArgumentList "-m", "busybar_teams", "tray"
~~~

## Build standalone Windows executables

PyInstaller builds must run on Windows:

~~~powershell
.\scripts\build_windows.ps1 -Clean
~~~

Output:

- dist\BusyBarTeams.exe — configuration, diagnostics, and console runner.
- dist\BusyBarTeamsTray.exe — windowless notification-area application.

Keep both executables in the same directory if Graph mode will be used.

## Commands

| Command | Purpose | Changes BUSY Bar display |
| --- | --- | --- |
| busybar-teams setup | Create or update configuration | No |
| busybar-teams doctor | Test config, Teams source, and BUSY Bar | No |
| busybar-teams status | Print current Teams presence | No |
| busybar-teams test-device available | Render a selected test state | Yes |
| busybar-teams run | Run in the current console | Yes |
| busybar-teams tray | Run in the notification area | Yes |
| busybar-teams show-config | Print effective config with the PIN redacted | No |
| busybar-teams login | Sign in when optional Graph mode is configured | No |
| busybar-teams logout | Remove cached optional Graph accounts | No |

## Default Teams mapping

| Teams signal | BUSY Bar state | Front color |
| --- | --- | --- |
| Available | AVAILABLE | Green |
| Busy | BUSY | Red |
| InACall, InAConferenceCall, or OnThePhone | IN CALL | Red |
| InAMeeting | IN MEETING | Red |
| Presenting | PRESENTING | Red |
| DoNotDisturb or Focusing | DND | Red |
| Away or AwayIdle | AWAY | Yellow |
| BeRightBack | BRB | Yellow |
| Out-of-office state | OOO | Purple |
| Offline or OffWork | OFFLINE | Gray |
| Missing, stale, or unrecognized data | TEAMS UNKNOWN | Dark gray |

Call-active and call-ended records override broad availability so an active call remains
operationally visible.

## Configuration

Default Windows locations:

- Connector configuration: %LOCALAPPDATA%\BusyBarTeamsConnector\config.json
- Connector logs: %LOCALAPPDATA%\BusyBarTeamsConnector\logs\connector.log
- New Teams logs: the package path shown under Prerequisites

The default source configuration is:

~~~json
{
  "teams": {
    "source": "local_logs",
    "poll_interval_seconds": 2,
    "log_directory": "",
    "stale_after_seconds": 900
  }
}
~~~

An empty log_directory enables automatic detection. Use an explicit path only if the Teams
package or profile stores logs elsewhere.

Environment overrides:

- BUSYBAR_TEAMS_CONFIG — absolute connector configuration path.
- BUSYBAR_TEAMS_HOME — connector application-data directory.
- BUSYBAR_TEAMS_LOG_DIR — New Teams log-directory override.

Every label and color can be customized in config.json. Restart the tray connector after editing
configuration.

## Optional Microsoft Graph mode

Graph mode is supported but not required. Set:

~~~json
{
  "teams": {
    "source": "graph",
    "poll_interval_seconds": 15,
    "log_directory": "",
    "stale_after_seconds": 900
  },
  "microsoft": {
    "client_id": "00000000-0000-0000-0000-000000000000",
    "tenant_id": "organizations",
    "request_timeout_seconds": 10
  }
}
~~~

Then run busybar-teams login. The app registration must be a public client with delegated
Presence.Read; no client secret should be used.

## Operational behavior

- Local logs are checked every two seconds by default.
- Startup scans the tail of up to eight recent MSTeams_*.log files.
- New and rotated files are detected automatically.
- A recognized event older than stale_after_seconds is rejected.
- The display watchdog resends the full connector layer every 15 seconds by default, including
  unchanged statuses and TEAMS UNKNOWN. Existing configuration files enable this automatically.
- `behavior.display_watchdog_seconds` controls recovery cadence (5-300 seconds). The older
  `render_heartbeat_seconds` is still supported; whichever interval is shorter triggers redraw.
- Display failures invalidate the render cache and reconnect on the next attempt. Device retry
  delays are capped at the watchdog interval. Each network operation has a time limit.
- Source retries retain their existing backoff (up to five minutes); the watchdog refreshes the
  display during those waits without making additional Graph requests.
- By default, connector content remains on the BUSY Bar when the process exits. Set
  busybar.clear_on_exit to true to remove this application's display layer on shutdown.

## Troubleshooting

**Doctor reports that the New Teams log directory is missing**

Start New Teams under the same Windows account that runs the connector. Confirm the default path
exists. If your organization redirects the package data, set teams.log_directory.

**Doctor finds logs but no recognized presence**

Change your Teams status once, wait several seconds, and rerun busybar-teams status. If the error
remains, a Teams update may have changed the diagnostic record format. Connector logs identify
the active file without copying Teams diagnostic contents.

**The connector shows TEAMS UNKNOWN after Teams closes**

This is intentional. Once the last recognized event exceeds the staleness limit, the prior status
is no longer trusted.

**BUSY Bar cannot be reached at 10.0.4.20**

Confirm USB is connected and open http://10.0.4.20 in a browser. If the web UI does not load,
resolve the USB network interface before troubleshooting Python.

**BUSY Bar returns 403 over Wi-Fi**

Enter the same 4-10 digit access-key PIN used by the device web UI in busybar.access_key. USB
normally does not require it.

**Firmware compatibility warning**

`Busy Lib is outdated for this device API` means the installed library targets an older API
major version. Upgrade the connector using the instructions above; updating a different Python
environment does not update the tray application's library. To check its installed version:

~~~powershell
.\.venv\Scripts\python.exe -m pip show busylib
~~~

Version 0.4.0 pins busylib 2.6.1, which targets API 27.7.0 and accepts firmware 1.5.1's API
27.16.0 under the library's compatibility policy. A device with an older API can instead report
that firmware needs updating. Keep compatibility warnings enabled to make such mismatches visible.
The API warning and an HTTP 403 are separate: 403 still requires checking HTTP API access and
the configured credential. `doctor` checks the public version endpoint; use `test-device available`
to verify an authenticated display request.

**Blank screen or stale status after firmware 1.5.1**

Install 0.4.0 and make sure only one connector instance is running. Right-click the tray icon
and uncheck **Pause Syncing** if checked. Otherwise choose **Refresh now** to force a redraw.
The watchdog also resends unchanged statuses automatically while syncing is active.
If the tray reports HTTP 409, a higher-priority device app or timer is holding the display;
the connector will retry using its configured priority. If the device web UI at
http://10.0.4.20 is also unresponsive, the connector cannot repair a firmware/server lockup.
Restart the bar, then use **Refresh now**. Capture connector.log if the fault recurs.

## Development and verification

The unit suite has no Teams, Graph, or hardware dependency:

~~~powershell
$env:PYTHONPATH = "src"
python -m unittest discover -s tests -v
~~~

Optional checks:

~~~powershell
python -m pip install ".[dev]"
python -m pytest -q
python -m ruff check .
~~~

Hardware validation is explicit:

~~~powershell
busybar-teams doctor
busybar-teams test-device available
busybar-teams test-device in_call
~~~

## Security posture

- Reads only diagnostic files already accessible to the current Windows user.
- Does not upload, copy, or transmit Teams log contents.
- Local mode stores no Microsoft token.
- Optional Graph tokens use the OS-encrypted Microsoft Authentication Extensions cache.
- Never writes bearer tokens to configuration or connector logs.
- Sends the BUSY Bar PIN only to the configured device endpoint.

## Upstream references

- [BUSY Bar busylib documentation and source](https://github.com/busy-app/busylib-py)
- [busylib on PyPI](https://pypi.org/project/busylib/)
- [Microsoft Graph: Get presence](https://learn.microsoft.com/en-us/graph/api/presence-get?view=graph-rest-1.0)
- [Current New Teams log-monitor example](https://github.com/hattzdotcom/teams-esp32-status-light)
- [Python New Teams log-monitor example](https://gist.github.com/Anamon/afe0b261463597ba91bcf915d5f3ce26)
