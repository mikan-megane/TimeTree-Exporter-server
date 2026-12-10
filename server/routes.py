"""API routes for the TimeTree Exporter web server."""

import logging
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request, Response, status
from icalendar import Calendar
from requests.exceptions import HTTPError

from server import __version__
from server.dependencies import CacheDep, CurrentUserDep, authenticate, get_session_store
from server.models import CalendarInfo
from timetree_exporter.api.auth import AuthenticationError
from timetree_exporter.api.calendar import TimeTreeCalendar
from timetree_exporter.event import TimeTreeEvent
from timetree_exporter.formatter import ICalEventFormatter

logger = logging.getLogger(__name__)

router = APIRouter()


def _is_session_error(exc: HTTPError) -> bool:
    """Check whether an API error looks like an expired session."""
    response = getattr(exc, "response", None)
    return response is not None and response.status_code in (401, 403)


def _call_with_session(user, operation):
    """
    Run an API operation, renewing the session once if TimeTree rejects it.

    TimeTree may invalidate a stored session at any time. When that happens the
    session is dropped and the account is signed in again with the password
    that came with the current request.
    """
    try:
        return operation(TimeTreeCalendar(user.session_id))
    except HTTPError as exc:
        if not _is_session_error(exc):
            raise
        logger.info("TimeTree session expired for %s, signing in again", user.email)
        get_session_store().invalidate(user.email)
        try:
            refreshed = authenticate(user.email, user.password)
        except AuthenticationError as auth_exc:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Authentication failed: Invalid credentials",
                headers={"WWW-Authenticate": 'Basic realm="TimeTree Exporter"'},
            ) from auth_exc
        user.session_id = refreshed.session_id
        return operation(TimeTreeCalendar(user.session_id))


@router.get("/calendars", response_model=list[CalendarInfo])
async def list_calendars(
    user: CurrentUserDep,
) -> list[CalendarInfo]:
    """
    List all available calendars for the authenticated user.

    Returns a list of calendars with their IDs, names, and codes.
    """
    try:
        metadatas = _call_with_session(user, lambda api: api.get_metadata())
        calendars = [
            CalendarInfo(
                id=m["id"],
                name=m["name"],
                code=m.get("alias_code", ""),
            )
            for m in metadatas
            if m.get("deactivated_at") is None
        ]
        logger.info("Found %d active calendars for user %s", len(calendars), user.email)
        return calendars
    except HTTPException:
        raise
    except Exception as e:
        logger.error("Failed to get calendars for user %s: %s", user.email, e)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to retrieve calendars: {e}",
        ) from e


def _resolve_calendar(metadatas, id_or_code: str) -> CalendarInfo:
    """
    Resolve calendar ID or code to CalendarInfo.

    Args:
        metadatas: Calendar metadata list from the TimeTree API
        id_or_code: Calendar ID (as int) or code (as string)

    Returns:
        CalendarInfo

    Raises:
        HTTPException: If calendar not found
    """

    # Try to parse as integer (calendar ID)
    try:
        calendar_id = int(id_or_code)
        for m in metadatas:
            if m["id"] == calendar_id and m.get("deactivated_at") is None:
                return CalendarInfo(
                    id=m["id"],
                    name=m["name"],
                    code=m.get("alias_code", ""),
                )
    except ValueError:
        pass

    # Try to match by code
    for m in metadatas:
        if m.get("alias_code") == id_or_code and m.get("deactivated_at") is None:
            return CalendarInfo(
                id=m["id"],
                name=m["name"],
                code=m.get("alias_code", ""),
            )

    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail=f"Calendar not found: {id_or_code}",
    )


@router.get("/calendar/{id_or_code}.ics")
async def get_ical_feed(
    id_or_code: str,
    request: Request,
    user: CurrentUserDep,
    cache: CacheDep,
) -> Response:
    """
    Get iCal feed for a specific calendar.

    The calendar can be specified by ID or code.
    Response is cached for 1 hour to minimize TimeTree API calls.

    Args:
        id_or_code: Calendar ID or code
        request: FastAPI request object
        user: Authenticated user context
        cache: Cache manager

    Returns:
        iCal formatted response
    """
    # Resolve calendar
    metadatas = _call_with_session(user, lambda api: api.get_metadata())
    calendar_info = _resolve_calendar(metadatas, id_or_code)
    cache_key = f"{user.email}:{calendar_info.id}"

    # Check cache
    if not cache.is_expired(cache_key):
        cached_data = cache.get(cache_key)
        if cached_data and "ical_bytes" in cached_data:
            logger.info("Cache HIT for calendar %s", calendar_info.name)
            # Encode filename for non-ASCII characters
            safe_name = quote(calendar_info.name.encode("utf-8"))
            filename = f"filename*=UTF-8''{safe_name}.ics"
            return Response(
                content=cached_data["ical_bytes"],
                media_type="text/calendar; charset=utf-8",
                headers={
                    "Content-Disposition": f"attachment; {filename}",
                    "X-Cache": "HIT",
                },
            )

    # Cache miss - fetch from TimeTree API
    logger.info("Cache MISS for calendar %s, fetching from TimeTree API", calendar_info.name)

    try:
        events_data = _call_with_session(
            user, lambda api: api.get_events(calendar_info.id, calendar_info.name)
        )

        # Generate iCal
        cal = Calendar()
        cal.add("prodid", f"-//TimeTree Exporter {__version__}//EN")
        cal.add("version", "2.0")
        cal.add("calscale", "GREGORIAN")
        cal.add("method", "PUBLISH")
        cal.add("x-wr-calname", calendar_info.name)
        cal.add("x-wr-timezone", "UTC")
        cal.add("x-wr-caldesc", f"Events from {calendar_info.name}")

        event_count = 0
        for event_data in events_data:
            try:
                time_tree_event = TimeTreeEvent.from_dict(event_data)
                formatter = ICalEventFormatter(time_tree_event)
                ical_event = formatter.to_ical()
                if ical_event:
                    cal.add_component(ical_event)
                    event_count += 1
            except Exception as e:
                logger.warning("Failed to format event %s: %s", event_data.get("uuid"), e)

        # Add timezones
        cal.add_missing_timezones()

        ical_bytes = cal.to_ical()

        logger.info(
            "Generated iCal for %s with %d events (%d bytes)",
            calendar_info.name,
            event_count,
            len(ical_bytes),
        )

        # Update cache
        cache.set(cache_key, {"ical_bytes": ical_bytes})

        # Encode filename for non-ASCII characters
        safe_name = quote(calendar_info.name.encode("utf-8"))
        filename = f"filename*=UTF-8''{safe_name}.ics"

        return Response(
            content=ical_bytes,
            media_type="text/calendar; charset=utf-8",
            headers={
                "Content-Disposition": f"attachment; {filename}",
                "X-Cache": "MISS",
            },
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error("Failed to generate iCal for calendar %s: %s", calendar_info.name, e)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to generate iCal feed: {e}",
        ) from e
