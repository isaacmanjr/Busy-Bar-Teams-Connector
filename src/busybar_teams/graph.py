from __future__ import annotations

import asyncio
import logging
from email.utils import parsedate_to_datetime
from typing import Any, Protocol

from .auth import MicrosoftTokenProvider
from .config import MicrosoftConfig
from .models import Presence

logger = logging.getLogger(__name__)


class AsyncHttpResponse(Protocol):
    status_code: int
    headers: Any

    def json(self) -> Any: ...


class AsyncHttpClient(Protocol):
    async def get(self, url: str, *, headers: dict[str, str]) -> AsyncHttpResponse: ...

    async def aclose(self) -> None: ...


class GraphApiError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        retry_after_seconds: float | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.retry_after_seconds = retry_after_seconds


def _retry_after(headers: Any) -> float | None:
    value = headers.get("Retry-After") if headers is not None else None
    if value is None:
        return None
    try:
        return max(0.0, float(value))
    except (TypeError, ValueError):
        try:
            delta = parsedate_to_datetime(str(value)).timestamp()
            import time

            return max(0.0, delta - time.time())
        except (TypeError, ValueError, OverflowError):
            return None


def _safe_graph_error(response: AsyncHttpResponse) -> str:
    try:
        payload = response.json()
        error = payload.get("error") if isinstance(payload, dict) else None
        if isinstance(error, dict):
            code = str(error.get("code", "GraphError"))[:80]
            message = str(error.get("message", "Microsoft Graph request failed"))[:240]
            return f"{code}: {message}"
    except (TypeError, ValueError):
        pass
    return f"Microsoft Graph request failed with HTTP {response.status_code}"


class TeamsGraphPresenceClient:
    ENDPOINT = "https://graph.microsoft.com/v1.0/me/presence"

    def __init__(
        self,
        config: MicrosoftConfig,
        token_provider: MicrosoftTokenProvider,
        *,
        http_client: AsyncHttpClient | None = None,
    ) -> None:
        self.config = config
        self.token_provider = token_provider
        self._http_client = http_client
        self._owns_http_client = http_client is None

    def _client(self) -> AsyncHttpClient:
        if self._http_client is None:
            try:
                import httpx
            except ImportError as exc:  # pragma: no cover - packaged installation
                raise GraphApiError("httpx is not installed. Re-run setup_windows.ps1.") from exc
            self._http_client = httpx.AsyncClient(timeout=self.config.request_timeout_seconds)
        return self._http_client

    async def get_presence(self) -> Presence:
        token = await asyncio.to_thread(self.token_provider.acquire_token_silent)
        response = await self._client().get(
            self.ENDPOINT,
            headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
        )
        if response.status_code == 401:
            token = await asyncio.to_thread(
                self.token_provider.acquire_token_silent, force_refresh=True
            )
            response = await self._client().get(
                self.ENDPOINT,
                headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
            )
        if response.status_code != 200:
            raise GraphApiError(
                _safe_graph_error(response),
                status_code=response.status_code,
                retry_after_seconds=_retry_after(response.headers),
            )
        try:
            payload = response.json()
            if not isinstance(payload, dict):
                raise ValueError("presence response was not an object")
            return Presence.from_graph(payload)
        except (TypeError, ValueError) as exc:
            raise GraphApiError("Microsoft Graph returned an invalid presence response") from exc

    async def aclose(self) -> None:
        if self._http_client is not None and self._owns_http_client:
            await self._http_client.aclose()
        self._http_client = None

