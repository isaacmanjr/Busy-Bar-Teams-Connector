from __future__ import annotations

import unittest

from busybar_teams.config import MicrosoftConfig
from busybar_teams.graph import GraphApiError, TeamsGraphPresenceClient
from busybar_teams.models import TeamsStatus


class FakeTokenProvider:
    def __init__(self) -> None:
        self.force_refresh_calls: list[bool] = []

    def acquire_token_silent(self, *, force_refresh: bool = False) -> str:
        self.force_refresh_calls.append(force_refresh)
        return "test-token"


class FakeResponse:
    def __init__(self, status_code: int, payload: object, headers: dict[str, str] | None = None):
        self.status_code = status_code
        self.payload = payload
        self.headers = headers or {}

    def json(self) -> object:
        return self.payload


class FakeHttpClient:
    def __init__(self, *responses: FakeResponse) -> None:
        self.responses = list(responses)
        self.headers_seen: list[dict[str, str]] = []

    async def get(self, _url: str, *, headers: dict[str, str]) -> FakeResponse:
        self.headers_seen.append(headers)
        return self.responses.pop(0)

    async def aclose(self) -> None:
        return None


class GraphClientTests(unittest.IsolatedAsyncioTestCase):
    def config(self) -> MicrosoftConfig:
        return MicrosoftConfig("11111111-2222-3333-4444-555555555555")

    async def test_reads_and_maps_own_presence(self) -> None:
        provider = FakeTokenProvider()
        http = FakeHttpClient(
            FakeResponse(200, {"availability": "Busy", "activity": "InAMeeting"})
        )
        client = TeamsGraphPresenceClient(
            self.config(), provider, http_client=http  # type: ignore[arg-type]
        )
        presence = await client.get_presence()
        self.assertEqual(presence.to_status(), TeamsStatus.IN_MEETING)
        self.assertEqual(http.headers_seen[0]["Authorization"], "Bearer test-token")

    async def test_unauthorized_response_forces_one_token_refresh(self) -> None:
        provider = FakeTokenProvider()
        http = FakeHttpClient(
            FakeResponse(401, {"error": {"code": "InvalidAuthenticationToken"}}),
            FakeResponse(200, {"availability": "Available", "activity": "Available"}),
        )
        client = TeamsGraphPresenceClient(
            self.config(), provider, http_client=http  # type: ignore[arg-type]
        )
        await client.get_presence()
        self.assertEqual(provider.force_refresh_calls, [False, True])

    async def test_retry_after_is_exposed_without_response_dump(self) -> None:
        provider = FakeTokenProvider()
        http = FakeHttpClient(
            FakeResponse(
                429,
                {"error": {"code": "TooManyRequests", "message": "Slow down"}},
                {"Retry-After": "45"},
            )
        )
        client = TeamsGraphPresenceClient(
            self.config(), provider, http_client=http  # type: ignore[arg-type]
        )
        with self.assertRaises(GraphApiError) as caught:
            await client.get_presence()
        self.assertEqual(caught.exception.retry_after_seconds, 45)
        self.assertIn("TooManyRequests", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
