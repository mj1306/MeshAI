"""
Gmail MCP Entry
"""

import base64
import time
from email.mime.text import MIMEText
from email.policy import default as strict_email_policy
from email.utils import getaddresses

import httpx
from mcp.server.mcpserver import MCPServer

from mcp_servers._shared.google_oauth import GoogleOAuthClient, GoogleOAuthConfig
from mesh.config import settings
from mesh.logging import configure_subprocess_logging, get_logger

configure_subprocess_logging("gmail")
logger = get_logger(__name__)

mcp = MCPServer("gmail")

DRAFT_RATE_LIMIT = 10
DRAFT_RATE_WINDOW_SECONDS = 3600

# ----------
# GUYS PLEASE READ THIS BEFORE YOU START WORKING ON THIS FILE
# ----------

# gmail.compose is the narrowest scope that allows drafts.create. Note it
# ALSO authorizes drafts.send / messages.send directly  and is a *restricted* scope, unlike the narrower but
# draft-incapable gmail.send.
# This server never calls a send endpoint, but
# the token itself is capable of sending:
#  the draft-only guarantee is enforced here in code,
# not by the OAuth grant. Treat gmail_token_path
# accordingly (it's a send-capable credential, not a harmless one).
SCOPES = "https://www.googleapis.com/auth/gmail.compose"

_DRAFT_EMAIL_DESCRIPTION = (
    "Create a Gmail draft for the user to review and send themselves. This "
    "does NOT send the email - the user must open Gmail and click Send."
)

NOT_CONFIGURED_MESSAGE = (
    "Gmail isn't configured. Add GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET to .env."
)

_ERROR_MESSAGES = {
    400: "Gmail rejected the request (invalid recipient or message format).",
    401: "Gmail login expired. Please try again.",
    403: "Gmail denied permission for this action.",
    429: "Gmail rate-limited this request. Try again shortly.",
}

_draft_timestamps: list[float] = []

_oauth = GoogleOAuthClient(
    GoogleOAuthConfig(
        service_name="gmail",
        client_id=settings.google_client_id,
        client_secret=settings.google_client_secret,
        redirect_uri=settings.gmail_redirect_uri,
        default_port=8889,
        token_path=settings.gmail_token_path,
        scopes=SCOPES,
        expected_address=settings.gmail_expected_address,
        verify_url="https://gmail.googleapis.com/gmail/v1/users/me/profile",
        verify_field="emailAddress",
    )
)


def _credentials_missing() -> bool:
    return _oauth.credentials_missing()


def _map_gmail_error(status_code: int, body: str) -> str:
    logger.warning("gmail_api_error", status_code=status_code, body=body)
    if status_code == 401:
        _oauth.invalidate_cache()
    return _ERROR_MESSAGES.get(status_code, f"Gmail request failed (HTTP {status_code}).")


def _rate_limit_exceeded() -> bool:
    now = time.time()
    while _draft_timestamps and now - _draft_timestamps[0] > DRAFT_RATE_WINDOW_SECONDS:
        _draft_timestamps.pop(0)
    if len(_draft_timestamps) >= DRAFT_RATE_LIMIT:
        return True
    _draft_timestamps.append(now)
    return False


def _validate_email_fields(to: str, subject: str) -> str | None:
    if any(c in field for field in (to, subject) for c in "\r\n"):
        return "Invalid recipient or subject: contains a line break."
    parsed = getaddresses([to])
    if len(parsed) != 1:
        return "Expected exactly one recipient address."
    _, address = parsed[0]
    if not address or address.count("@") != 1 or address.startswith("@") or address.endswith("@"):
        return f"'{to}' doesn't look like a valid email address."
    return None


def _build_raw_message(to: str, subject: str, body: str) -> str:
    # Re-validated here, not just at the draft_email call site, so any
    # future caller of this function gets the same guarantee for free.
    validation_error = _validate_email_fields(to, subject)
    if validation_error:
        raise ValueError(validation_error)
    message = MIMEText(body, _charset="utf-8", policy=strict_email_policy)
    message["to"] = to
    message["subject"] = subject
    return base64.urlsafe_b64encode(message.as_bytes()).decode()


@mcp.tool(description=_DRAFT_EMAIL_DESCRIPTION)
def draft_email(to: str, subject: str, body: str) -> str:
    """
    Create a Gmail draft for the user to review and send themselves.

    Args:
        - to (str): recipient email address.
        - subject (str): email subject line.
        - body (str): plain-text email body.

    Returns:
        - Success / error status message (str)

    Notes:
        This creates a draft only - it never sends. Describe the intended
        recipient, subject, and body to the user before calling this. The
        first call ever may open a browser for one-time Gmail login.
    """
    if _credentials_missing():
        return NOT_CONFIGURED_MESSAGE

    if _rate_limit_exceeded():
        return f"Rate limit reached ({DRAFT_RATE_LIMIT} drafts/hour). Try again later."

    validation_error = _validate_email_fields(to, subject)
    if validation_error:
        return validation_error

    token, error = _oauth.get_access_token()
    if error:
        return error
    if token is None:
        return "Gmail login didn't complete. Please try again."

    try:
        raw = _build_raw_message(to, subject, body)
    except ValueError as exc:
        return str(exc)

    response = httpx.post(
        "https://gmail.googleapis.com/gmail/v1/users/me/drafts",
        headers={"Authorization": f"Bearer {token}"},
        json={"message": {"raw": raw}},
        timeout=10,
    )
    if response.status_code != 200:
        return _map_gmail_error(response.status_code, response.text)

    return f"Draft created for {to}: '{subject}'. Review and send it from Gmail."


if __name__ == "__main__":
    mcp.run(transport="stdio")
