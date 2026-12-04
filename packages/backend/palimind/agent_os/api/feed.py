"""Private iCalendar feed for routines.

The feed lives outside ``/api`` so calendar clients do not need the install
bearer token; the URL carries its own private token instead.  Anyone with the
URL can read routine names and times, so it is only created on request.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response

from palimind.agent_os.services import routines as routine_service

router = APIRouter(tags=["routine-feed"])


@router.get("/routines/calendar.ics")
def routine_calendar(
    request: Request, token: str = "", agent_id: str = "", days: int = 30
) -> Response:
    if not routine_service.check_feed_token(token):
        raise HTTPException(status_code=404, detail="Routine feed not found")
    body = routine_service.calendar_ics(agent_id=agent_id, days=days)
    return Response(
        content=body,
        media_type="text/calendar; charset=utf-8",
        headers={
            "Cache-Control": "no-store",
            "Content-Disposition": 'inline; filename="palimind-routines.ics"',
        },
    )


__all__ = ["router"]
