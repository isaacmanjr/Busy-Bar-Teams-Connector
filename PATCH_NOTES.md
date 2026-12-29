# BUSY Bar Teams Connector patch notes

## Version 0.4.0 — December 29, 2026

- Right-click the tray icon and check **Pause Syncing** to release the BUSY Bar. The connector
  finishes any display request in progress, clears only its own application and disconnects.
- A gray pause icon and checkmark show when syncing is paused. The menu disables **Refresh now**
  and labels the last battery reading. Polling, retries and watchdog redraws stop.
- If the device cannot clear the Teams display, the tray reports the failure and stays paused.
  The connector never sends a global clear or stops another app.
- Uncheck the toggle to read the latest presence and redraw it immediately. Restarting the tray
  also resumes syncing. No configuration changes are required.

To upgrade, exit the old tray app, extract the new package into a permanent folder and run
`.\scripts\update_windows.ps1` in PowerShell from that folder.

All 57 automated tests passed with busylib 2.6.1, including tray callbacks, simulated device
requests, pause during a draw, failed clears and status changes during a pause. Native Windows
tray behavior and the physical BUSY Bar still need verification.

## Version 0.3.3 — December 17, 2026

Corrects the stale busylib dependency carried into 0.3.2. busylib 1.3.0 targets API 25.0.0;
firmware 1.5.1 exposes API 27.16.0, producing the outdated-library warning.

- Pins busylib 2.6.1, whose supported API baseline is 27.7.0. Its compatibility check accepts
  firmware 1.5.1's API 27.16.0 without suppressing warnings or overriding API version headers.
- Migrates BUSY Bar HTTP mocks to httpx2, the transport used by busylib 2.x. The connector's
  independent Microsoft Graph client continues to use httpx.
- Tests real library serialization, strict API compatibility, credential forwarding, battery
  reads, scoped clears, and recovery. A separate test confirms that HTTP 403 remains visible
  after a successful public version request.
- Displays the installed busylib version at the end of the Windows update script.
- Preserves the 0.3.2 display watchdog and existing user configuration.

Validation: 47 tests passed with busylib 2.6.1; Ruff checks passed. Firmware 1.5.1 responses are
mocked; physical rendering and the Windows installer still require validation on the user's PC.

Upgrade: exit the existing connector, extract this version into a permanent folder, and run
`scripts\update_windows.ps1` from PowerShell there. Confirm `busybar-teams 0.3.3` and
`busylib 2.6.1` are reported. Updating busylib globally does not update the connector's virtual
environment. Reinstalling 0.3.2 will restore its old pin.

The previous HTTP 403 is an authentication issue and is not fixed by this dependency update.

Primary references:

- [busylib 2.6.1 release](https://github.com/busy-app/busylib-py/releases/tag/2.6.1)
- [busylib 2.0 transport changes](https://github.com/busy-app/busylib-py/releases/tag/2.0.0)
- [busylib 2.6.1 compatibility policy](https://github.com/busy-app/busylib-py/blob/2.6.1/src/busylib/versioning.py)
- [Firmware 1.5.1 API version](https://github.com/busy-app/busybar-firmware/blob/1.5.1/applications/services/web_server/openapi/openapi.yaml)

## Version 0.3.2

Prepared December 14, 2026 for intermittent blank/stale status reports after BUSY Bar firmware
1.5.1. This is a defensive connector patch. The original hardware fault has not been reproduced,
so the firmware update is a reported correlation, not a confirmed root cause.

## Changes

- A 15-second display watchdog resends the current complete layer even when Teams presence does
  not change. Old configuration files with a 600-second heartbeat get the watchdog automatically.
- Watchdog redraws also cover fallback states and long source retry waits. Graph polling backoff
  remains separate from display refreshes.
- A failed draw invalidates the cached render. Returning to the previously displayed Teams state
  no longer skips a retry after an intervening failure.
- Device retries reconnect and are capped at the watchdog interval. Async operation deadlines
  prevent stalled version, draw, battery, or close requests from waiting indefinitely.
  Backoff calculations remain bounded during prolonged disconnections.
- Persistent elements explicitly use timeout 0 and stable z-indexes. The main status always sits
  above its background and the old secondary text element.
- Legacy label cleanup uses an off-screen ASCII glyph instead of empty text. Firmware 1.5.1's
  published schema requires non-empty text; busylib strips whitespace-only text during sanitizing.
- HTTP error codes appear in display failure messages. HTTP 409 identifies display priority
  conflicts. The connector does not raise priority automatically.
- The Windows update script preserves the existing configuration and updates startup to the new
  folder. `busybar-teams --version` reports the installed version.

No clear request is sent before ordinary redraws, avoiding a clear/draw gap and visible flashing.
Watchdog redraws do not repeat the notification LED blink for an unchanged status.
No firmware, brightness, Teams, or authentication settings are changed by this patch.

## Validation and limits

Automated regression tests cover unchanged-status refresh, failed transitions back to a cached
status, retry caps, fallback redraw/manual refresh, Graph backoff separation, stalled requests,
client disposal/reconnection, and HTTP 409 recovery. Payload tests pass through the real pinned
busylib 1.3.0 serializer and an HTTP mock transport, checking both displays, non-empty text,
opaque color encoding, stable element IDs, z-indexes, and persistent timeouts.

Validation result: 45 automated tests passed. Ruff lint checks passed.

Hardware rendering and the Windows PowerShell installer still require validation on the user's
PC and BUSY Bar. There is no screen readback in this patch: a successful HTTP response confirms
the device accepted the request, not that physical LEDs updated. A firmware drawing deadlock,
USB disconnection, brightness issue, or app with higher priority can still prevent display output.

## Commissioning

1. Quit the old tray connector; extract this package and run `scripts\update_windows.ps1` from
   PowerShell in the extracted folder. Confirm the displayed version is 0.3.2.
2. Confirm the tray reports the expected Teams status. Change Teams between Available and Busy
   and verify that the bar follows. Confirm calls and meetings still map as expected.
3. Leave the same status displayed for at least 20 minutes. If a transient display reset occurs,
   verify the status returns in roughly 15-17 seconds with default settings and a responsive API.
4. Disconnect and reconnect USB; verify the connector resumes updates. A longer recovery is
   possible while the USB network interface reappears or a request times out.
5. If the issue recurs, record the time, tray state, whether the front/back displays are affected,
   and whether http://10.0.4.20 loads. Retain the connector log at
   `%LOCALAPPDATA%\BusyBarTeamsConnector\logs\connector.log`.

## Rollback

Quit 0.3.2. From the retained 0.3.1 folder, reinstall using
`.\.venv\Scripts\python.exe -m pip install .`, then run its `scripts\setup_windows.ps1` to
restore its startup shortcut and launch it. Keep existing configuration values at the prompts.
The update script does not alter the configuration file, so no configuration rollback is needed.

## Primary references

- [Official firmware 1.5.1 release](https://github.com/busy-app/busybar-firmware/releases/tag/1.5.1)
- [Firmware 1.5.1 display schema](https://github.com/busy-app/busybar-firmware/blob/1.5.1/applications/services/web_server/openapi/assets.yaml)
- [Firmware 1.5.1 display handler](https://github.com/busy-app/busybar-firmware/blob/1.5.1/applications/services/web_server/http_api/api_display.c)
- [Firmware 1.5.1 canvas service](https://github.com/busy-app/busybar-firmware/blob/1.5.1/applications/services/canvas/canvas.c)
- [Official HTTP API guide](https://docs.busy.app/bar/dev/http-api)
- [Official Python client source](https://github.com/busy-app/busylib-py)
