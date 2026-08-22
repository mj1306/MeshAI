"""
Calendar MCP Entry
"""

import time
import urllib.parse
from datetime import datetime, timedelta

import httpx
from mcp.server.mcpserver import MCPServer

from mcp_servers._shared.google_oauth import GoogleOAuthClient, GoogleOAuthConfig
from mesh.config import settings
from mesh.logging import configure_subprocess_logging, get_logger

configure_subprocess_logging("calendar")
logger = get_logger(__name__)

mcp = MCPServer("calendar")

CREATE_EVENT_RATE_LIMIT = 20
CREATE_EVENT_RATE_WINDOW_SECONDS = 3600

_CHECK_SCHEDULE_DESCRIPTION = (
    "Check the user's upcoming calendar events."
)
_CREATE_EVENT_DESCRIPTION = (
    "Create a real event directly on the user's calendar. This actually "
    "creates the event (not a draft) - describe the title, time, and "
    "duration to the user and get an explicit yes before calling this."
)

NOT_CONFIGURED_MESSAGE = (
    "Calendar isn't configured. Add GOOGLE_CLIENT_ID and "
    "GOOGLE_CLIENT_SECRET to .env."
)

_ERROR_MESSAGES = {
    400: "Google Calendar rejected the request (invalid event details).",
    401: "Calendar login expired. Please try again.",
    403: "Google Calendar denied permission for this action.",
    429: "Google Calendar rate-limited this request. Try again shortly.",
}

_create_event_timestamps: list[float] = []

_oauth = GoogleOAuthClient(
    GoogleOAuthConfig(
        service_name="calendar",
        client_id=settings.google_client_id,
        client_secret=settings.google_client_secret,
        redirect_uri=settings.calendar_redirect_uri,
        default_port=8890,
        token_path=settings.calendar_token_path,
        scopes=(
            "https://www.googleapis.com/auth/calendar.events "
            "https://www.googleapis.com/auth/calendar.readonly"
        ),
        expected_address=settings.calendar_expected_address,
        verify_url="https://www.googleapis.com/calendar/v3/calendars/primary",
        verify_field="id",
    )
)


def _map_calendar_error(status_code: int, body: str) -> str:
    logger.warning("calendar_api_error", status_code=status_code, body=body)
    if status_code == 401:
        _oauth.invalidate_cache()
    return _ERROR_MESSAGES.get(status_code, f"Calendar request failed (HTTP {status_code}).")


def _rate_limit_exceeded() -> bool:
    now = time.time()
    while _create_event_timestamps and now - _create_event_timestamps[0] > CREATE_EVENT_RATE_WINDOW_SECONDS:
        _create_event_timestamps.pop(0)
    if len(_create_event_timestamps) >= CREATE_EVENT_RATE_LIMIT:
        return True
    _create_event_timestamps.append(now)
    return False


def _format_event(event: dict, calendar_label: str | None = None) -> str:
    start = event.get("start", {})
    when = start.get("dateTime", start.get("date", "unknown time"))
    title = event.get("summary", "(untitled event)")
    if calendar_label:
        return f"{title} at {when} ({calendar_label})"
    return f"{title} at {when}"


def _list_visible_calendars(token: str) -> list[tuple[str, str]]:
    response = httpx.get(
        "https://www.googleapis.com/calendar/v3/users/me/calendarList",
        headers={"Authorization": f"Bearer {token}"},
        params={"minAccessRole": "freeBusyReader"},
        timeout=10,
    )
    if response.status_code != 200:
        return [("primary", "primary")]

    calendars = []
    for entry in response.json().get("items", []):
        if entry.get("deleted") or not entry.get("selected", True):
            continue
        calendars.append((entry["id"], entry.get("summary", entry["id"])))
    return calendars or [("primary", "primary")]


@mcp.tool(description=_CHECK_SCHEDULE_DESCRIPTION)
def check_schedule(days_ahead: int = 1) -> str:
    """
    List the user's upcoming calendar events.

    Args:
        - days_ahead (int): how many days forward to look, starting now.
          1 covers "today" (technically the next 24 hours), 7 covers "this
          week". Defaults to 1.

    Returns:
        - A natural-language summary of upcoming events, or an error message.
    """
    if _oauth.credentials_missing():
        return NOT_CONFIGURED_MESSAGE

    token, error = _oauth.get_access_token()
    if error:
        return error
    if token is None:
        return "Calendar login didn't complete. Please try again."

    now = datetime.now().astimezone()
    time_max = now + timedelta(days=days_ahead)
    calendars = _list_visible_calendars(token)
    multiple_calendars = len(calendars) > 1

    all_events: list[tuple[str, dict]] = []
    for calendar_id, label in calendars:
        response = httpx.get(
            f"https://www.googleapis.com/calendar/v3/calendars/{urllib.parse.quote(calendar_id, safe='')}/events",
            headers={"Authorization": f"Bearer {token}"},
            params={
                "timeMin": now.isoformat(),
                "timeMax": time_max.isoformat(),
                "singleEvents": "true",
                "orderBy": "startTime",
                "maxResults": 20,
            },
            timeout=10,
        )
        if response.status_code != 200:
            logger.warning(
                "calendar_events_fetch_failed",
                calendar_id=calendar_id,
                status_code=response.status_code,
            )
            continue
        for event in response.json().get("items", []):
            all_events.append((label, event))

    if not all_events:
        return "Nothing on the calendar in that window."

    all_events.sort(
        key=lambda pair: pair[1].get("start", {}).get("dateTime", pair[1].get("start", {}).get("date", ""))
    )
    return "Upcoming: " + "; ".join(
        _format_event(event, label if multiple_calendars else None) for label, event in all_events
    )


@mcp.tool(description=_CREATE_EVENT_DESCRIPTION)
def create_calendar_event(
    title: str, start_time: str, duration_minutes: int = 60, description: str = ""
) -> str:
    """
    Create a real event on the user's calendar.

    Args:
        - title (str): event title.
        - start_time (str): ISO 8601 local date-time, e.g.
          "2026-08-20T15:00:00" - compute this from the current date/time
          given in the system prompt, not a guess.
        - duration_minutes (int): event length in minutes. Defaults to 60.
        - description (str): optional event description.

    Returns:
        - Success / error status message (str)

    Notes:
        This creates a real event immediately, not a draft. Confirm the
        title, time, and duration with the user before calling this.
    """
    if _oauth.credentials_missing():
        return NOT_CONFIGURED_MESSAGE

    if _rate_limit_exceeded():
        return f"Rate limit reached ({CREATE_EVENT_RATE_LIMIT} events/hour). Try again later."

    if duration_minutes <= 0:
        return "duration_minutes must be positive."

    try:
        start = datetime.fromisoformat(start_time)
    except ValueError:
        return f"'{start_time}' isn't a valid ISO 8601 date-time."
    if start.tzinfo is None:
        start = start.astimezone()
    end = start + timedelta(minutes=duration_minutes)

    token, error = _oauth.get_access_token()
    if error:
        return error
    if token is None:
        return "Calendar login didn't complete. Please try again."

    body = {
        "summary": title,
        "start": {"dateTime": start.isoformat()},
        "end": {"dateTime": end.isoformat()},
    }
    if description:
        body["description"] = description

    response = httpx.post(
        "https://www.googleapis.com/calendar/v3/calendars/primary/events",
        headers={"Authorization": f"Bearer {token}"},
        json=body,
        timeout=10,
    )
    if response.status_code not in (200, 201):
        return _map_calendar_error(response.status_code, response.text)

    return f"Created '{title}' at {start.isoformat()}."


if __name__ == "__main__":
    mcp.run(transport="stdio")
