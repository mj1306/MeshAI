"""
Waterloo LEARN (D2L Brightspace) deadlines, read from the personal iCal feed.

Brightspace publishes every dated item - assignment due dates, quiz windows,
instructor-added events - as an iCal feed at a per-user URL. Reading that is
far steadier than driving a browser: no Chrome, no remote debugging port, and
no dependence on D2L's markup, which is web components whose content sits in
shadow roots that page scraping can't reach anyway.

The one thing the feed can't do is invent structure that isn't there. A
deadline an instructor only ever wrote in a syllabus PDF is in no feed, and
would be in no scrape either.

Opening LEARN in a browser is the browser server's open_url, not this one.
"""

import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta

import httpx
from icalendar import Calendar
from mcp.server.mcpserver import MCPServer

from mesh.config import settings
from mesh.logging import configure_subprocess_logging, get_logger

configure_subprocess_logging("learn")
logger = get_logger(__name__)

mcp = MCPServer("d2l-learn")

LEARN_URL = "https://learn.uwaterloo.ca"

_SETUP_HINT = (
    "LEARN's calendar feed isn't set up yet. In LEARN, open Calendar, then "
    "Settings, tick Enable Calendar Feeds, click Subscribe, and copy the URL. "
    "Paste it into the .env file as LEARN_CALENDAR_FEED_URL and restart Mesh."
)

# The feed is authenticated purely by the token in its query string, so an
# expired or wrong one comes back as D2L's login bounce page rather than a 401.
_STALE_TOKEN_HINT = (
    "LEARN rejected the calendar feed link - the token has probably been reset. "
    "Get a fresh URL from Calendar, Settings, Subscribe in LEARN and update "
    "LEARN_CALENDAR_FEED_URL in .env."
)

_CACHE_SECONDS = 300
_cache: tuple[float, list["Deadline"]] | None = None


class FeedError(RuntimeError):
    """Carries a message already written to be spoken to the user."""


# D2L tags a summary with what the date means ("Assignment 3 - Due"). Saying
# that verbatim gives "Assignment 3 - Due is due tomorrow", so the marker is
# lifted out of the title and turned into the verb instead. Longest first,
# since "Availability Ends" also ends with "Ends".
_STATUS_VERBS: tuple[tuple[str, str], ...] = (
    ("availability ends", "closes"),
    ("availability starts", "opens"),
    ("due date", "is due"),
    ("due", "is due"),
    ("ends", "closes"),
    ("end", "closes"),
    ("starts", "opens"),
    ("start", "opens"),
)

# Anything with no marker is a plain dated event - a lecture, an exam sitting -
# where "is due" would be wrong.
_DEFAULT_VERB = "is on"


@dataclass
class Deadline:
    title: str
    course: str | None
    due: datetime | date
    all_day: bool
    verb: str = _DEFAULT_VERB

    @property
    def due_date(self) -> date:
        return self.due.date() if isinstance(self.due, datetime) else self.due


def _local_now() -> datetime:
    return datetime.now().astimezone()


def _feed_url() -> str | None:
    url = (settings.learn_calendar_feed_url or "").strip()
    return url or None


def _fetch_feed(url: str) -> str:
    try:
        response = httpx.get(url, timeout=15.0, follow_redirects=True)
    except httpx.HTTPError as exc:
        raise FeedError(f"Couldn't reach LEARN to read the calendar feed: {exc}") from exc

    body = response.text
    # D2L answers a bad token with a 200 HTML page that redirects to login,
    # so the status code alone doesn't tell us whether this worked.
    if response.status_code != 200 or "BEGIN:VCALENDAR" not in body:
        if "d2l/login" in body or "<html" in body[:200].lower():
            raise FeedError(_STALE_TOKEN_HINT)
        raise FeedError(f"LEARN returned something that isn't a calendar feed (HTTP {response.status_code}).")
    return body


def _course_of(component) -> str | None:
    """
    Which course an event belongs to. D2L puts this in CATEGORIES on most
    feeds, but not all of them, so fall back to the bracketed or dash-suffixed
    course tag it writes into the summary.
    """
    categories = component.get("CATEGORIES")
    if categories is not None:
        try:
            values = getattr(categories, "cats", None) or [categories]
            name = ", ".join(str(v) for v in values).strip()
            if name:
                return name
        except Exception:  # noqa: BLE001 - malformed CATEGORIES shouldn't lose the event
            pass

    summary = str(component.get("SUMMARY") or "")
    for opener, closer in (("(", ")"), ("[", "]")):
        if summary.endswith(closer) and opener in summary:
            inner = summary[summary.rfind(opener) + 1 : -1].strip()
            if inner:
                return inner
    if " - " in summary:
        tail = summary.rsplit(" - ", 1)[-1].strip()
        # a trailing "- Due" or "- Availability Ends" is a status, not a course
        if tail and not tail.lower().startswith(("due", "avail", "end", "start")):
            return tail
    return None


def _strip_course_suffix(summary: str, course: str | None) -> str:
    if not course:
        return summary
    for form in (f" ({course})", f" [{course}]", f" - {course}"):
        if summary.endswith(form):
            return summary[: -len(form)].strip()
    return summary


def _split_status(summary: str) -> tuple[str, str]:
    """-> (title without the status marker, verb to use when saying it)"""
    if " - " in summary:
        head, _, tail = summary.rpartition(" - ")
        key = tail.strip().lower()
        for marker, verb in _STATUS_VERBS:
            if key == marker:
                return head.strip(), verb
    return summary, _DEFAULT_VERB


def _parse(text: str) -> list[Deadline]:
    calendar = Calendar.from_ical(text)
    deadlines: list[Deadline] = []

    for component in calendar.walk("VEVENT"):
        raw = component.get("DTEND") or component.get("DTSTART")
        if raw is None:
            continue
        value = raw.dt

        summary = str(component.get("SUMMARY") or "").strip()
        if not summary:
            continue

        course = _course_of(component)
        all_day = not isinstance(value, datetime)
        if isinstance(value, datetime):
            # astimezone() converts an aware time into local, and reads a
            # floating one as already local - both are what we want here.
            value = value.astimezone()

        title, verb = _split_status(_strip_course_suffix(summary, course))
        deadlines.append(
            Deadline(title=title, course=course, due=value, all_day=all_day, verb=verb)
        )

    deadlines.sort(key=lambda d: (d.due_date, d.title))
    return deadlines


def _load(force: bool = False) -> list[Deadline]:
    """Fetch and parse, reusing a recent result so repeated questions are cheap."""
    global _cache
    if not force and _cache is not None and time.time() - _cache[0] < _CACHE_SECONDS:
        return _cache[1]

    url = _feed_url()
    if url is None:
        raise FeedError(_SETUP_HINT)

    deadlines = _parse(_fetch_feed(url))
    _cache = (time.time(), deadlines)
    logger.info("learn_feed_loaded", events=len(deadlines))
    return deadlines


def _when(deadline: Deadline, today: date) -> str:
    """Spoken-friendly timing: relative for the near term, dated beyond that."""
    days = (deadline.due_date - today).days
    if days == 0:
        day = "today"
    elif days == 1:
        day = "tomorrow"
    elif days < 7:
        day = deadline.due_date.strftime("%A")
    else:
        day = deadline.due_date.strftime("%A, %B %-d")

    if deadline.all_day:
        return day
    clock = deadline.due.strftime("%-I:%M %p").lower().replace(":00", "")
    return f"{day} at {clock}"


@mcp.tool(
    description=(
        "Upcoming assignment deadlines, quiz windows and due dates from Waterloo LEARN "
        "(D2L, Brightspace, the course portal). Use whenever the user asks what's due, "
        "what's coming up, their deadlines, assignments, homework, quizzes, midterms, or "
        "their schedule for school. Covers all enrolled courses unless one is named."
    )
)
def get_learn_deadlines(days_ahead: int = 14, course: str | None = None, limit: int = 20) -> str:
    """
    Read upcoming deadlines from the LEARN calendar feed.

    Args:
        - days_ahead (int): how far forward to look, in days (default 14).
        - course (str | None): only this course, matched loosely (e.g. "ECE 203").
        - limit (int): most deadlines to return (default 20).

    Returns:
        - Spoken-friendly list of what's due and when.
    """
    try:
        deadlines = _load()
    except FeedError as exc:
        return str(exc)

    days_ahead = max(1, min(int(days_ahead), 365))
    today = _local_now().date()
    horizon = today + timedelta(days=days_ahead)

    window = [d for d in deadlines if today <= d.due_date <= horizon]

    if course:
        needle = course.replace(" ", "").lower()
        window = [
            d
            for d in window
            if needle in (d.course or "").replace(" ", "").lower()
            or needle in d.title.replace(" ", "").lower()
        ]
        if not window:
            return f"Nothing due for {course} in the next {days_ahead} days."

    if not window:
        return f"Nothing due on LEARN in the next {days_ahead} days."

    shown = window[: max(1, int(limit))]
    lines = []
    for d in shown:
        where = f" for {d.course}" if d.course else ""
        when = _when(d, today)
        # "is on today" - drop the preposition when the day is already relative
        verb = "is" if d.verb == _DEFAULT_VERB and when.startswith(("today", "tomorrow")) else d.verb
        lines.append(f"{d.title}{where} {verb} {when}.")

    header = (
        f"{len(window)} deadline{'s' if len(window) != 1 else ''} in the next {days_ahead} days"
    )
    if len(shown) < len(window):
        header += f" (first {len(shown)})"
    return f"{header}:\n" + "\n".join(lines)


@mcp.tool(
    description=(
        "List the courses the user is enrolled in on Waterloo LEARN (D2L, Brightspace), "
        "as they appear on their calendar. Use when asked what courses or classes they're "
        "taking this term."
    )
)
def get_learn_courses() -> str:
    """
    The distinct courses appearing in the LEARN calendar feed.

    Returns:
        - List of course names, or a note if the feed doesn't label them.
    """
    try:
        deadlines = _load()
    except FeedError as exc:
        return str(exc)

    courses = sorted({d.course for d in deadlines if d.course})
    if not courses:
        return (
            "The LEARN feed didn't label any events with a course. It's reachable, "
            "but it only carries dated items, so there may be nothing scheduled yet."
        )
    return f"{len(courses)} courses on LEARN: " + ", ".join(courses) + "."


def _check() -> None:
    """
    Setup check: python mcp_servers/d2l-learn/server.py --check

    Prints what the feed actually contains, which is the quickest way to see
    whether the URL works and how this particular feed labels its courses.
    """
    url = _feed_url()
    print(f"Feed URL configured: {'yes' if url else 'no'}")
    if not url:
        print(_SETUP_HINT)
        return
    try:
        raw = _fetch_feed(url)
    except FeedError as exc:
        print(f"FAILED: {exc}")
        return

    deadlines = _parse(raw)
    print(f"Feed OK - {len(raw)} bytes, {len(deadlines)} dated events.")
    courses = sorted({d.course for d in deadlines if d.course})
    print(f"Courses detected: {', '.join(courses) if courses else '(none labelled)'}")
    today = _local_now().date()
    upcoming = [d for d in deadlines if d.due_date >= today][:15]
    print(f"\nNext {len(upcoming)} upcoming:")
    for d in upcoming:
        print(f"  {d.due_date}  {d.course or '-':<24}  {d.title}")


if __name__ == "__main__":
    import sys

    if "--check" in sys.argv:
        _check()
    else:
        mcp.run(transport="stdio")
