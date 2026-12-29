from __future__ import annotations

import asyncio
import logging
from typing import Any

from .config import BusyBarConfig, StatusStyle

logger = logging.getLogger(__name__)

_DISPLAY_LAYOUTS = {
    "front": {"width": 72, "height": 16, "center_x": 36, "center_y": 8, "font": "small"},
    "back": {"width": 160, "height": 80, "center_x": 80, "center_y": 40, "font": "large"},
}


class BusyBarConnectionError(RuntimeError):
    """BUSY Bar connection or rendering failed."""


def build_display_spec(style: StatusStyle, config: BusyBarConfig) -> dict[str, Any]:
    elements: list[dict[str, Any]] = []
    for display_name in config.displays:
        layout = _DISPLAY_LAYOUTS[display_name]
        background = style.background_color if display_name == "front" else "#000000"
        text_color = style.text_color if display_name == "front" else "#FFFFFF"
        elements.append(
            {
                "id": f"teams-background-{display_name}",
                "type": "rectangle",
                "x": 0,
                "y": 0,
                "width": layout["width"],
                "height": layout["height"],
                "display": display_name,
                "fill": "solid",
                "fill_colors": [background],
                "border_width": 0,
                "timeout": 0,
                "z_index": 0,
            }
        )
        elements.append(
            {
                "id": f"teams-status-{display_name}",
                "type": "text",
                "x": layout["center_x"],
                "y": layout["center_y"],
                "align": "center",
                "text": style.label,
                "font": layout["font"],
                "color": text_color,
                "display": display_name,
                "timeout": 0,
                "z_index": 2,
            }
        )
        # Version 0.2.1 briefly created this second persistent text element.
        # Replace the old label with an off-screen ASCII glyph. Empty text is
        # outside firmware 1.5.1's schema, and busylib strips whitespace-only text.
        elements.append(
            {
                "id": f"teams-status-{display_name}-bold-1",
                "type": "text",
                "x": -64,
                "y": -64,
                "align": "top_left",
                "text": ".",
                "font": layout["font"],
                "color": background,
                "display": display_name,
                "timeout": 0,
                "z_index": 1,
            }
        )
    return {
        "application_name": config.application_name,
        "priority": config.priority,
        "led_notification_color": style.background_color,
        "elements": elements,
    }


class BusyBarDisplay:
    """Thin, reconnecting adapter around the official asynchronous busylib client."""

    def __init__(self, config: BusyBarConfig) -> None:
        self.config = config
        self._client: Any | None = None
        self._version: Any | None = None
        self._last_style: StatusStyle | None = None

    async def _connect(self) -> Any:
        if self._client is not None:
            return self._client
        try:
            from busylib import AsyncBusyBar
        except ImportError as exc:  # pragma: no cover - packaged installation
            raise BusyBarConnectionError(
                "busylib is not installed. Re-run setup_windows.ps1."
            ) from exc
        client = AsyncBusyBar(
            self.config.address,
            token=self.config.access_key or None,
            timeout=self.config.request_timeout_seconds,
            # Retry at the connector boundary so each attempt can reconnect.
            max_retries=0,
            compatibility_mode=self.config.compatibility_mode,
        )
        try:
            async with asyncio.timeout(self.config.request_timeout_seconds):
                self._version = await client.version()
        except Exception as exc:
            await self._close_client(client)
            raise BusyBarConnectionError(
                f"Could not connect to the BUSY Bar at {self.config.address}"
            ) from exc
        self._client = client
        logger.info("Connected to BUSY Bar at %s", self.config.address)
        return client

    async def probe(self) -> Any:
        await self._connect()
        return self._version

    async def battery_level(self) -> int | None:
        """Return the BUSY Bar battery charge percentage when reported by firmware."""
        try:
            async with asyncio.timeout(2 * self.config.request_timeout_seconds):
                client = await self._connect()
                power = await client.status_power()
            return power.battery_charge
        except BusyBarConnectionError:
            raise
        except Exception as exc:
            await self._discard_client()
            raise BusyBarConnectionError("Could not read BUSY Bar battery status") from exc

    async def render(self, style: StatusStyle) -> None:
        spec = build_display_spec(style, self.config)
        if style == self._last_style:
            # Watchdog redraws should not blink the notification LED repeatedly.
            spec.pop("led_notification_color", None)
        try:
            from busylib import types
        except ImportError as exc:  # pragma: no cover - packaged installation
            raise BusyBarConnectionError(
                "busylib is not installed. Re-run setup_windows.ps1."
            ) from exc
        try:
            payload = types.DisplayElements.model_validate(spec)
            async with asyncio.timeout(2 * self.config.request_timeout_seconds):
                client = await self._connect()
                await client.display_draw(payload, sanitize_text=True)
            self._last_style = style
        except BusyBarConnectionError:
            raise
        except Exception as exc:
            await self._discard_client()
            status_code = getattr(exc, "status_code", None)
            if status_code == 409:
                detail = "BUSY Bar display is held by a higher-priority app or timer (HTTP 409)"
            else:
                detail = "BUSY Bar display update failed"
                detail += f" (HTTP {status_code})" if status_code else f" ({type(exc).__name__})"
            raise BusyBarConnectionError(detail) from exc

    async def clear(self) -> None:
        if self._client is None:
            return
        name = self.config.application_name
        if not name:
            raise BusyBarConnectionError("Cannot safely clear Teams without an application name")
        try:
            async with asyncio.timeout(self.config.request_timeout_seconds):
                # Firmware 1.5.1 has a 64-byte query buffer including the terminator.
                # Use the supported JSON form for a full-length name so a truncated
                # query can never turn this into an unscoped clear.
                if len(name) >= 64:
                    await self._client.api_request(
                        "DELETE", "/api/display/draw", json_payload={"application_name": name}
                    )
                else:
                    await self._client.display_clear(application_name=name)
        except Exception as exc:
            code = getattr(exc, "status_code", None)
            if code == 400 and getattr(exc, "error", "") == (
                "this application_name is currently not displaying anything"
            ):
                # A different application has already replaced the Teams layer.
                return
            reason = f"HTTP {code}" if code else type(exc).__name__
            raise BusyBarConnectionError(
                f"Could not clear the Teams display ({reason})"
            ) from exc

    async def release(self) -> None:
        """Remove our persistent display even if a prior request lost the client."""
        try:
            await self._connect()
            await self.clear()
        finally:
            await self._discard_client()

    async def _discard_client(self) -> None:
        client, self._client = self._client, None
        self._version = None
        self._last_style = None
        if client is not None:
            await self._close_client(client)

    async def _close_client(self, client: Any) -> None:
        try:
            async with asyncio.timeout(self.config.request_timeout_seconds):
                await client.aclose()
        except Exception:
            logger.debug("BUSY Bar client close failed", exc_info=True)

    async def aclose(self, *, clear: bool = False) -> None:
        if clear:
            try:
                await self.clear()
            except BusyBarConnectionError:
                logger.warning("Could not clear BUSY Bar content during shutdown", exc_info=True)
        await self._discard_client()
