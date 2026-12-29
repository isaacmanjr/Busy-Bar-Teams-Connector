from __future__ import annotations

import asyncio
import ctypes
import logging
import os
import subprocess
import sys
import threading
from contextlib import suppress
from pathlib import Path
from typing import Any

from .config import (
    AppConfig,
    ConfigurationError,
    default_config_path,
    default_log_path,
    load_config,
)
from .connector import PresenceConnector, RuntimePhase, RuntimeState
from .device import BusyBarDisplay
from .logging_setup import configure_logging
from .sources import create_presence_reader

logger = logging.getLogger(__name__)


def _message_box(message: str, title: str = "BUSY Bar Teams Connector") -> None:
    if sys.platform == "win32":
        ctypes.windll.user32.MessageBoxW(0, message, title, 0x10)
    else:
        print(f"{title}: {message}", file=sys.stderr)


def _make_icon(color: str, *, paused: bool = False) -> Any:
    from PIL import Image, ImageDraw

    image = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((4, 4, 60, 60), radius=14, fill=color, outline="#FFFFFF", width=3)
    if paused:
        draw.rectangle((18, 16, 27, 48), fill="#FFFFFF")
        draw.rectangle((37, 16, 46, 48), fill="#FFFFFF")
        return image
    draw.rectangle((17, 18, 47, 25), fill="#FFFFFF")
    draw.rectangle((17, 31, 47, 38), fill="#FFFFFF")
    draw.rectangle((17, 44, 37, 51), fill="#FFFFFF")
    return image


class TrayApplication:
    def __init__(self, config: AppConfig, config_path: Path, *, verbose: bool = False) -> None:
        self.config = config
        self.config_path = config_path
        self.verbose = verbose
        self.icon: Any | None = None
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._stop_event: asyncio.Event | None = None
        self._wake_event: asyncio.Event | None = None
        self._pause_requested = threading.Event()
        self._state = RuntimeState(RuntimePhase.STARTING)
        self._state_lock = threading.Lock()
        self._last_notified_phase: RuntimePhase | None = None

    def _style_color(self, state: RuntimeState) -> str:
        if state.phase in {RuntimePhase.STARTING, RuntimePhase.PAUSED}:
            return "#605E5C"
        if state.phase == RuntimePhase.SOURCE_ERROR:
            return self.config.style_for("source_error").background_color
        if state.teams_status is not None:
            return self.config.style_for(state.teams_status).background_color
        key = "auth_required" if state.phase == RuntimePhase.AUTH_REQUIRED else "error"
        return self.config.style_for(key).background_color

    def _on_state(self, state: RuntimeState) -> None:
        with self._state_lock:
            self._state = state
        if self.icon is not None:
            paused = state.phase == RuntimePhase.PAUSED
            self.icon.title = f"BUSY Bar Teams — {state.summary}"[:127]
            self.icon.icon = _make_icon(self._style_color(state), paused=paused)
            self.icon.update_menu()
            needs_attention = state.phase in {
                RuntimePhase.AUTH_REQUIRED,
                RuntimePhase.SOURCE_ERROR,
                RuntimePhase.DEVICE_ERROR,
            } or (paused and bool(state.detail))
            if needs_attention and state.phase != self._last_notified_phase:
                with suppress(NotImplementedError, AttributeError):
                    self.icon.notify(state.detail or state.summary, "BUSY Bar Teams Connector")
        self._last_notified_phase = state.phase

    def _status_text(self, _item: Any) -> str:
        with self._state_lock:
            if self._pause_requested.is_set() and self._state.phase != RuntimePhase.PAUSED:
                return "Pausing sync…"
            if not self._pause_requested.is_set() and self._state.phase == RuntimePhase.PAUSED:
                return "Resuming sync…"
            return self._state.summary

    def _battery_text(self, _item: Any) -> str:
        with self._state_lock:
            level = self._state.battery_level
        if self._pause_requested.is_set() and level is not None:
            return f"Last battery reading: {level}%"
        return "BUSY Bar battery: Unavailable" if level is None else f"BUSY Bar battery: {level}%"

    async def _worker_async(self) -> None:
        self._stop_event = asyncio.Event()
        self._wake_event = asyncio.Event()
        source = create_presence_reader(self.config)
        display = BusyBarDisplay(self.config.busybar)
        connector = PresenceConnector(
            self.config,
            source,
            display,
            on_state=self._on_state,
            pause_requested=self._pause_requested.is_set,
        )
        await connector.run(self._stop_event, self._wake_event)

    def _worker(self) -> None:
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.run_until_complete(self._worker_async())
        except Exception as exc:
            logger.exception("Tray connector worker stopped unexpectedly")
            phase = (
                RuntimePhase.GRAPH_ERROR
                if self.config.teams.source == "graph"
                else RuntimePhase.SOURCE_ERROR
            )
            self._on_state(RuntimeState(phase, detail=f"Worker error: {type(exc).__name__}"))
        finally:
            self._loop.close()
            self._loop = None

    def _signal(self, event_name: str) -> None:
        loop = self._loop
        event = getattr(self, event_name)
        if loop is not None and event is not None and loop.is_running():
            loop.call_soon_threadsafe(event.set)

    def _sync_now(self, _icon: Any, _item: Any) -> None:
        if not self._pause_requested.is_set():
            self._signal("_wake_event")

    def _toggle_pause(self, _icon: Any, _item: Any) -> None:
        if self._pause_requested.is_set():
            self._pause_requested.clear()
        else:
            self._pause_requested.set()
        self._signal("_wake_event")

    def _open_config(self, _icon: Any, _item: Any) -> None:
        os.startfile(self.config_path)  # type: ignore[attr-defined]

    def _open_logs(self, _icon: Any, _item: Any) -> None:
        log_path = default_log_path()
        log_path.parent.mkdir(parents=True, exist_ok=True)
        os.startfile(log_path.parent)  # type: ignore[attr-defined]

    def _launch_login(self, _icon: Any, _item: Any) -> None:
        creation_flags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
        if getattr(sys, "frozen", False):
            console_exe = Path(sys.executable).with_name("BusyBarTeams.exe")
            if not console_exe.exists():
                self.icon.notify(
                    "BusyBarTeams.exe is required beside the tray executable.",
                    "Sign-in unavailable",
                )
                return
            command = [str(console_exe), "--config", str(self.config_path), "login"]
        else:
            command = [
                sys.executable,
                "-m",
                "busybar_teams",
                "--config",
                str(self.config_path),
                "login",
            ]
        process = subprocess.Popen(command, creationflags=creation_flags)

        def wait_and_sync() -> None:
            if process.wait() == 0:
                self._signal("_wake_event")

        threading.Thread(target=wait_and_sync, name="login-waiter", daemon=True).start()

    def _exit(self, icon: Any, _item: Any) -> None:
        self._signal("_stop_event")
        icon.stop()

    def _build_menu(self) -> Any:
        import pystray

        menu_items: list[Any] = [
            pystray.MenuItem(self._status_text, None, enabled=False),
            pystray.MenuItem(self._battery_text, None, enabled=False),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(
                "Pause Syncing",
                self._toggle_pause,
                checked=lambda _: self._pause_requested.is_set(),
            ),
            pystray.MenuItem(
                "Refresh now",
                self._sync_now,
                enabled=lambda _: not self._pause_requested.is_set(),
            ),
        ]
        if self.config.teams.source == "graph":
            menu_items.append(pystray.MenuItem("Microsoft sign-in", self._launch_login))
        menu_items.extend(
            [
                pystray.MenuItem("Open configuration", self._open_config),
                pystray.MenuItem("Open logs", self._open_logs),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("Exit", self._exit),
            ]
        )
        return pystray.Menu(*menu_items)

    def run(self) -> None:
        import pystray

        self.icon = pystray.Icon(
            "busybar-teams-connector",
            _make_icon("#605E5C"),
            "BUSY Bar Teams — Starting",
            self._build_menu(),
        )
        self._thread = threading.Thread(target=self._worker, name="presence-connector", daemon=True)
        self._thread.start()
        self.icon.run()
        self._signal("_stop_event")
        self._thread.join(timeout=10)


def run_tray(config: AppConfig, config_path: Path, *, verbose: bool = False) -> None:
    TrayApplication(config, config_path, verbose=verbose).run()


def main() -> None:
    path = default_config_path()
    configure_logging(console=False)
    try:
        config = load_config(path)
        run_tray(config, path)
    except (ConfigurationError, ImportError, OSError) as exc:
        logger.exception("Could not start tray application")
        _message_box(f"Could not start the connector.\n\n{exc}\n\nRun BusyBarTeams.exe setup.")
        raise SystemExit(2) from exc


if __name__ == "__main__":
    main()
