from __future__ import annotations

import argparse
import asyncio
import getpass
import json
import signal
import sys
from contextlib import suppress
from dataclasses import replace
from pathlib import Path

from . import __version__
from .auth import AuthenticationError, MicrosoftTokenProvider, SignInRequired
from .config import (
    AppConfig,
    BusyBarConfig,
    ConfigurationError,
    MicrosoftConfig,
    TeamsConfig,
    config_as_dict,
    default_config_path,
    load_config,
    save_config,
)
from .connector import PresenceConnector, RuntimeState
from .device import BusyBarConnectionError, BusyBarDisplay
from .graph import GraphApiError
from .local_presence import LocalTeamsPresenceError, TeamsLogPresenceReader
from .logging_setup import configure_logging
from .models import TeamsStatus
from .sources import create_presence_reader


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="busybar-teams",
        description="Mirror Microsoft Teams presence to a Flipper Devices BUSY Bar.",
    )
    parser.add_argument("--config", type=Path, default=None, help="Override the configuration path")
    parser.add_argument("--verbose", action="store_true", help="Enable debug logging")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("setup", help="Create or update the connector configuration")
    login = sub.add_parser("login", help="Sign in when the optional Graph source is configured")
    login.add_argument(
        "--interactive",
        action="store_true",
        help="Use browser redirect sign-in instead of device code flow",
    )
    sub.add_parser("logout", help="Remove cached Microsoft accounts")
    sub.add_parser("run", help="Run the connector in the current console")
    sub.add_parser("tray", help="Run the Windows notification-area application")
    sub.add_parser("doctor", help="Test configuration, Teams source, and BUSY Bar connectivity")
    sub.add_parser("status", help="Read Microsoft Teams presence without changing the BUSY Bar")
    test_device = sub.add_parser("test-device", help="Render one status on the BUSY Bar")
    test_device.add_argument("status", choices=[item.value for item in TeamsStatus])
    sub.add_parser("show-config", help="Print the effective configuration with secrets redacted")
    sub.add_parser("config-path", help="Print the configuration file path")
    return parser


def _input(prompt: str, default: str) -> str:
    value = input(f"{prompt} [{default}]: ").strip()
    return value or default


def _setup(path: Path) -> int:
    try:
        existing = load_config(path)
    except ConfigurationError:
        existing = None
    current_teams = existing.teams if existing else TeamsConfig()
    source = _input(
        "Teams source (local_logs or graph)",
        current_teams.source,
    ).lower()
    current_ms = existing.microsoft if existing else None
    microsoft = current_ms
    if source == "graph":
        print("Graph mode requires an Entra app registration; no client secret is required.")
        client_id = _input(
            "Microsoft Entra application client ID",
            current_ms.client_id if current_ms else "",
        )
        tenant_id = _input(
            "Microsoft Entra tenant ID or domain",
            current_ms.tenant_id if current_ms else "organizations",
        )
        microsoft = MicrosoftConfig(
            client_id=client_id,
            tenant_id=tenant_id,
            request_timeout_seconds=current_ms.request_timeout_seconds if current_ms else 10,
        )
    elif source == "local_logs":
        print("Local mode reads the current Windows user's New Teams diagnostic logs.")
    current_bar = existing.busybar if existing else BusyBarConfig()
    address = _input("BUSY Bar address", current_bar.address)
    default_key_hint = "keep existing" if current_bar.access_key else "none for USB"
    key = getpass.getpass(f"BUSY Bar access-key PIN [{default_key_hint}]: ").strip()
    if not key and existing:
        key = current_bar.access_key
    displays = _input("Displays (front, back, or front,back)", ",".join(current_bar.displays))
    display_tuple = tuple(item.strip().lower() for item in displays.split(",") if item.strip())
    source_changed = source != current_teams.source
    teams = replace(
        current_teams,
        source=source,
        poll_interval_seconds=(
            15.0 if source == "graph" else 2.0
        )
        if source_changed
        else current_teams.poll_interval_seconds,
    )
    busybar = replace(
        current_bar,
        address=address,
        access_key=key,
        displays=display_tuple,
    )
    candidate = AppConfig(
        microsoft=microsoft,
        teams=teams,
        busybar=busybar,
        behavior=existing.behavior if existing else AppConfig().behavior,
        statuses=existing.statuses if existing else AppConfig().statuses,
    )
    # Round-trip through the parser so interactive setup gets the same validation as JSON edits.
    from .config import parse_config

    validated = parse_config(config_as_dict(candidate))
    saved = save_config(validated, path)
    print(f"Configuration saved: {saved}")
    if validated.teams.source == "graph":
        print("Next: run 'busybar-teams login', then 'busybar-teams doctor'.")
    else:
        print("Next: start New Teams, then run 'busybar-teams doctor'.")
    return 0


def _state_line(state: RuntimeState) -> None:
    detail = f" — {state.detail}" if state.detail else ""
    print(f"{state.summary}{detail}", flush=True)


async def _run_console(config: AppConfig) -> int:
    source = create_presence_reader(config)
    device = BusyBarDisplay(config.busybar)
    connector = PresenceConnector(config, source, device, on_state=_state_line)
    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for signame in (signal.SIGINT, signal.SIGTERM):
        with suppress(NotImplementedError, RuntimeError):
            loop.add_signal_handler(signame, stop_event.set)
    try:
        await connector.run(stop_event)
    except KeyboardInterrupt:
        stop_event.set()
    return 0


async def _status(config: AppConfig) -> int:
    source = create_presence_reader(config)
    try:
        presence = await source.get_presence()
        current_log = getattr(source, "current_log", None)
        print(
            json.dumps(
                {
                    "source": config.teams.source,
                    "availability": presence.availability,
                    "activity": presence.activity,
                    "is_out_of_office": presence.is_out_of_office,
                    "mapped_status": presence.to_status().value,
                    "current_log": str(current_log) if current_log else None,
                },
                indent=2,
            )
        )
        return 0
    finally:
        await source.aclose()


async def _doctor(config: AppConfig) -> int:
    print("[1/3] Configuration: valid")
    if config.teams.source == "graph":
        if config.microsoft is None:
            raise ConfigurationError("Graph source is selected without Microsoft configuration.")
        provider = MicrosoftTokenProvider(config.microsoft)
        accounts = await asyncio.to_thread(provider.account_names)
        if not accounts:
            raise SignInRequired("No cached Microsoft account. Run 'busybar-teams login'.")
        source_detail = f"Microsoft Graph ({accounts[0]})"
    else:
        source_detail = f"New Teams local logs ({config.teams.resolved_log_directory()})"
    source = create_presence_reader(config)
    try:
        presence = await source.get_presence()
        print(
            f"[2/3] Teams source: {source_detail}\n"
            f"      Presence: {presence.availability} / {presence.activity} "
            f"-> {presence.to_status().value}"
        )
        if isinstance(source, TeamsLogPresenceReader) and source.current_log:
            print(f"      Active log: {source.current_log}")
    finally:
        await source.aclose()
    device = BusyBarDisplay(config.busybar)
    try:
        version = await device.probe()
        firmware = getattr(version, "version", None) or "unknown"
        api_version = getattr(version, "api_semver", None) or "unknown"
        print(f"[3/3] BUSY Bar: connected (firmware {firmware}, API {api_version})")
    finally:
        await device.aclose()
    print("Doctor completed successfully. No display content was changed.")
    return 0


async def _test_device(config: AppConfig, status: TeamsStatus) -> int:
    device = BusyBarDisplay(config.busybar)
    try:
        await device.render(config.style_for(status))
        print(f"Rendered {status.value} on {config.busybar.address}.")
        return 0
    finally:
        await device.aclose()


def main(argv: list[str] | None = None) -> None:
    args = _parser().parse_args(argv)
    path = (args.config or default_config_path()).expanduser().resolve()
    if args.command == "config-path":
        print(path)
        raise SystemExit(0)
    configure_logging(verbose=args.verbose, console=True)
    try:
        if args.command == "setup":
            raise SystemExit(_setup(path))
        config = load_config(path)
        if args.command == "show-config":
            print(json.dumps(config_as_dict(config, redact=True), indent=2))
            raise SystemExit(0)
        if args.command == "login":
            if config.microsoft is None:
                raise ConfigurationError(
                    "Microsoft Graph is not configured. Local-log mode does not require sign-in."
                )
            provider = MicrosoftTokenProvider(config.microsoft)
            username = (
                provider.login_interactive()
                if args.interactive
                else provider.login_device_code(print)
            )
            print(f"Microsoft sign-in completed for {username}.")
            raise SystemExit(0)
        if args.command == "logout":
            if config.microsoft is None:
                print("No Microsoft Graph account cache is configured.")
                raise SystemExit(0)
            provider = MicrosoftTokenProvider(config.microsoft)
            count = provider.logout()
            print(f"Removed {count} cached Microsoft account(s).")
            raise SystemExit(0)
        if args.command == "tray":
            from .tray import run_tray

            run_tray(config, path, verbose=args.verbose)
            raise SystemExit(0)
        if args.command == "run":
            raise SystemExit(asyncio.run(_run_console(config)))
        if args.command == "doctor":
            raise SystemExit(asyncio.run(_doctor(config)))
        if args.command == "status":
            raise SystemExit(asyncio.run(_status(config)))
        if args.command == "test-device":
            raise SystemExit(asyncio.run(_test_device(config, TeamsStatus(args.status))))
        raise AssertionError(f"Unhandled command: {args.command}")
    except (
        ConfigurationError,
        AuthenticationError,
        GraphApiError,
        LocalTeamsPresenceError,
        BusyBarConnectionError,
    ) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc


if __name__ == "__main__":
    main()
