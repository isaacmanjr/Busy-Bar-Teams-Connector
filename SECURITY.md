# Security policy

## Sensitive data

Local mode reads New Teams diagnostic log files in place and does not copy or transmit their contents. Connector logs record the selected Teams status, active log path, and errors; they do not record raw Teams log lines.

Optional Graph-mode access and refresh tokens are stored in the Microsoft Authentication Extensions encrypted persistence layer. On Windows, this uses DPAPI and is bound to the Windows user. The BUSY Bar Wi-Fi PIN is stored in connector configuration because the device API requires it for unattended local access.

Do not attach `config.json`, `token_cache.bin`, Teams diagnostic logs, or connector logs to a public issue without reviewing them first. The application redacts the BUSY Bar PIN in `show-config` output and does not log Microsoft bearer tokens.

## Permission scope

Local mode requires no Microsoft Graph permission. Optional Graph mode requires only delegated `Presence.Read` for the signed-in user's own presence. It does not require application permissions, tenant-wide presence access, or any write permission.

## Reporting

For a private deployment, report suspected credential exposure to the Microsoft 365 administrator immediately, revoke the app's user consent/session, run `busybar-teams logout`, and rotate the BUSY Bar access-key PIN if it was exposed.
