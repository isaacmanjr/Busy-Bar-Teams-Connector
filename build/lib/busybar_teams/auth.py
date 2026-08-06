from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from .config import MicrosoftConfig, default_token_cache_path

GRAPH_SCOPES = ["Presence.Read"]


class AuthenticationError(RuntimeError):
    """Microsoft identity authentication failed."""


class SignInRequired(AuthenticationError):
    """No usable signed-in account exists in the encrypted token cache."""


class MicrosoftTokenProvider:
    """MSAL public-client authentication with an OS-encrypted persistent cache."""

    def __init__(self, config: MicrosoftConfig, cache_path: Path | None = None) -> None:
        self.config = config
        self.cache_path = cache_path or default_token_cache_path()
        self._app: Any | None = None

    def _application(self) -> Any:
        if self._app is not None:
            return self._app
        try:
            import msal
            from msal_extensions import PersistedTokenCache, build_encrypted_persistence
        except ImportError as exc:  # pragma: no cover - exercised by packaged installation
            raise AuthenticationError(
                "Microsoft authentication dependencies are not installed. Re-run setup_windows.ps1."
            ) from exc

        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            persistence = build_encrypted_persistence(str(self.cache_path))
        except Exception as exc:  # DPAPI/keychain errors are platform-specific
            raise AuthenticationError(
                "Could not initialize the OS-encrypted Microsoft token cache. "
                "On Windows, run the connector as the same user who completed sign-in."
            ) from exc

        cache = PersistedTokenCache(persistence)
        authority = f"https://login.microsoftonline.com/{self.config.tenant_id}"
        self._app = msal.PublicClientApplication(
            client_id=self.config.client_id,
            authority=authority,
            token_cache=cache,
        )
        return self._app

    def acquire_token_silent(self, *, force_refresh: bool = False) -> str:
        app = self._application()
        accounts = app.get_accounts()
        if not accounts:
            raise SignInRequired("Microsoft sign-in is required. Run 'busybar-teams login'.")
        result = app.acquire_token_silent(
            scopes=GRAPH_SCOPES,
            account=accounts[0],
            force_refresh=force_refresh,
        )
        if result and "access_token" in result:
            return str(result["access_token"])
        if result and result.get("error"):
            error = str(result.get("error"))
            correlation = result.get("correlation_id")
            suffix = f" Correlation ID: {correlation}" if correlation else ""
            raise SignInRequired(
                f"Microsoft token refresh failed ({error}). Sign in again.{suffix}"
            )
        raise SignInRequired("Microsoft sign-in is required. Run 'busybar-teams login'.")

    def login_device_code(self, show_message: Callable[[str], None] = print) -> str:
        app = self._application()
        flow = app.initiate_device_flow(scopes=GRAPH_SCOPES)
        if "user_code" not in flow:
            error = str(flow.get("error", "device_flow_initialization_failed"))
            raise AuthenticationError(f"Could not start Microsoft sign-in ({error}).")
        show_message(str(flow.get("message", "Follow the Microsoft sign-in instructions.")))
        result = app.acquire_token_by_device_flow(flow)
        if "access_token" not in result:
            error = str(result.get("error", "authentication_failed"))
            correlation = result.get("correlation_id")
            suffix = f" Correlation ID: {correlation}" if correlation else ""
            raise AuthenticationError(f"Microsoft sign-in failed ({error}).{suffix}")
        account = result.get("id_token_claims", {})
        username = account.get("preferred_username") if isinstance(account, dict) else None
        return str(username or "signed-in account")

    def login_interactive(self) -> str:
        app = self._application()
        result = app.acquire_token_interactive(scopes=GRAPH_SCOPES)
        if "access_token" not in result:
            error = str(result.get("error", "authentication_failed"))
            correlation = result.get("correlation_id")
            suffix = f" Correlation ID: {correlation}" if correlation else ""
            raise AuthenticationError(f"Microsoft sign-in failed ({error}).{suffix}")
        account = result.get("id_token_claims", {})
        username = account.get("preferred_username") if isinstance(account, dict) else None
        return str(username or "signed-in account")

    def account_names(self) -> list[str]:
        accounts = self._application().get_accounts()
        return [
            str(item.get("username") or item.get("home_account_id") or "account")
            for item in accounts
        ]

    def logout(self) -> int:
        app = self._application()
        accounts = list(app.get_accounts())
        for account in accounts:
            app.remove_account(account)
        return len(accounts)
