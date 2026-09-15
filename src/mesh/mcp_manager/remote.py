"""
Auth for remote (Streamable HTTP) MCP servers.

Google's managed Workspace MCP servers want a standard Google OAuth
bearer token, so this reuses the exact OAuth client the local gmail and
calendar servers already use - same client ID/secret from .env, same
token files, same account pinning. Nothing new to configure; a login
done for one keeps working for the other.
"""
import asyncio
from collections.abc import AsyncGenerator

import httpx2

from mcp_servers._shared.google_oauth import GoogleOAuthClient, GoogleOAuthConfig
from mesh.config import settings
from mesh.logging import get_logger

logger = get_logger(__name__)

# Scopes Google documents for each managed MCP server, plus the write
# scope the calendar tools (create/update/delete_event) need - the docs
# list only read scopes there, which can't be the whole story.
_DEFAULT_SCOPES = {
    "calendar": [
        "https://www.googleapis.com/auth/calendar.events",
        "https://www.googleapis.com/auth/calendar.readonly",
        "https://www.googleapis.com/auth/calendar.calendarlist.readonly",
        "https://www.googleapis.com/auth/calendar.events.freebusy",
        "https://www.googleapis.com/auth/calendar.events.readonly",
    ],
    "gmail": [
        "https://www.googleapis.com/auth/gmail.readonly",
        "https://www.googleapis.com/auth/gmail.compose",
    ],
}


def _google_oauth_client(service: str, scopes: list[str] | None) -> GoogleOAuthClient:
    scope_list = scopes or _DEFAULT_SCOPES.get(service)
    if not scope_list:
        raise ValueError(f"No OAuth scopes known for Google service '{service}' - set 'scopes' in mcp_servers.yaml")

    if service == "calendar":
        config = GoogleOAuthConfig(
            service_name="calendar",
            client_id=settings.google_client_id,
            client_secret=settings.google_client_secret,
            redirect_uri=settings.calendar_redirect_uri,
            default_port=8890,
            token_path=settings.calendar_token_path,
            scopes=" ".join(scope_list),
            expected_address=settings.calendar_expected_address,
            verify_url="https://www.googleapis.com/calendar/v3/calendars/primary",
            verify_field="id",
        )
    elif service == "gmail":
        config = GoogleOAuthConfig(
            service_name="gmail",
            client_id=settings.google_client_id,
            client_secret=settings.google_client_secret,
            redirect_uri=settings.gmail_redirect_uri,
            default_port=8889,
            token_path=settings.gmail_token_path,
            scopes=" ".join(scope_list),
            expected_address=settings.gmail_expected_address,
            verify_url="https://gmail.googleapis.com/gmail/v1/users/me/profile",
            verify_field="emailAddress",
        )
    else:
        raise ValueError(f"Unknown Google service '{service}' (expected 'calendar' or 'gmail')")
    return GoogleOAuthClient(config)


class GoogleBearerAuth(httpx2.Auth):
    """Attaches a fresh Google access token to every request. Token
    lookup runs off the event loop because it can block: a refresh is an
    HTTP round trip, and a first-ever login opens a browser and waits."""

    def __init__(self, oauth: GoogleOAuthClient, service: str) -> None:
        self._oauth = oauth
        self._service = service

    async def async_auth_flow(
        self, request: httpx2.Request
    ) -> AsyncGenerator[httpx2.Request, httpx2.Response]:
        token, error = await asyncio.to_thread(self._oauth.get_access_token)
        if token is None:
            raise RuntimeError(error or f"{self._service} login unavailable")
        request.headers["Authorization"] = f"Bearer {token}"
        yield request


async def google_bearer_auth(service: str, scopes: list[str] | None) -> GoogleBearerAuth:
    """Builds the auth handler and completes the login up front, so a
    first-time browser consent happens once at startup with a clear error
    if it fails - not buried inside the transport's first request."""
    oauth = _google_oauth_client(service, scopes)
    if oauth.credentials_missing():
        raise RuntimeError(
            f"Google {service} isn't configured. Add GOOGLE_CLIENT_ID and "
            "GOOGLE_CLIENT_SECRET to .env."
        )
    token, error = await asyncio.to_thread(oauth.get_access_token)
    if token is None:
        raise RuntimeError(error or f"{service} login didn't complete")
    logger.info("mcp_remote_auth_ready", service=service)
    return GoogleBearerAuth(oauth, service)
