import json
import logging
from datetime import datetime

import httpx
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, status
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.models import Lab, Reservation, ReservationStatus, User
from app.services import bitstreams as bitstream_service
from app.services import experiments as experiment_service
from app.services import objectives as objectives_service
from app.services.weblab import close_weblab_session

router = APIRouter(tags=["hardware-proxy"])
logger = logging.getLogger("fpga_remote_lab")

# Headers that must not be copied verbatim between the browser <-> our
# proxy <-> the CT300 container hop (either meaningless out of context, or
# managed automatically by the ASGI server / httpx for the new hop).
_HOP_BY_HOP_HEADERS = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailers",
    "transfer-encoding",
    "upgrade",
    "content-encoding",
    "content-length",
    "host",
}


@router.api_route("/hw/{lab_id}/upload_bitstream", methods=["POST"])
async def proxy_upload_and_archive_bitstream(lab_id: int, request: Request, db: Session = Depends(get_db)):
    """Archive a lab-mode bitstream on its way to the board.

    The second path (after /logout) that nginx carves out of the
    otherwise-direct /hw/{lab_id}/* route to CT300. Doing the capture here
    rather than in the hardware container's own upload handler is what
    keeps this feature out of `c_x_lab_overlay`, which is shared by three
    labs and is not ours to change - and it means the archive works
    identically for every board, including ones added later, with no
    per-overlay code at all.

    The request is forwarded byte-for-byte, with its original multipart
    boundary: the container re-parses it and must see exactly what the
    browser sent, including the CSRF field it checks. We only read a copy.
    """
    lab = db.get(Lab, lab_id)
    if lab is None or lab.backend_url is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lab not found")

    # Length check before reading: buffering the body is what this limit
    # exists to bound, so it has to happen first. The hardware containers
    # apply their own, tighter per-board limits after this.
    declared_length = request.headers.get("content-length")
    if declared_length is not None and declared_length.isdigit():
        if int(declared_length) > settings.bitstream_max_upload_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail="That file is too large to upload",
            )

    body = await request.body()
    if len(body) > settings.bitstream_max_upload_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="That file is too large to upload",
        )

    # The board's current holder. Single-active-session-per-board is the
    # invariant that makes this correct (the same assumption /logout
    # already relies on): whoever is uploading right now is whoever the
    # active reservation belongs to.
    reservation = db.scalar(
        select(Reservation).where(
            Reservation.lab_id == lab_id,
            Reservation.status == ReservationStatus.active,
        )
    )

    filename: str | None = None
    content: bytes | None = None
    if reservation is not None:
        try:
            # Safe after body(): Starlette replays the cached body rather
            # than re-reading the (already consumed) stream.
            form = await request.form()
            try:
                uploaded = form.get("file")
                if uploaded is not None and hasattr(uploaded, "read"):
                    filename = uploaded.filename or "upload.bin"
                    content = await uploaded.read()
            finally:
                await form.close()
        except Exception:
            # A body we cannot parse is not our problem to report - the
            # container is about to reject it and tell the user why. All
            # we lose is the archive copy.
            logger.exception("Could not parse bitstream upload for lab %d", lab_id)

    target_url = f"{lab.backend_url}/upload_bitstream"
    upstream_headers = {k: v for k, v in request.headers.items() if k.lower() not in _HOP_BY_HOP_HEADERS}
    upstream_headers.update(
        {
            "X-Forwarded-Prefix": f"/hw/{lab_id}",
            "X-Forwarded-Host": request.headers.get("host", ""),
            "X-Forwarded-Proto": request.url.scheme,
        }
    )

    async with httpx.AsyncClient(follow_redirects=False, timeout=120.0) as client:
        # Generous timeout: this call blocks on a real JTAG programming
        # run on the far side, not just an HTTP round trip.
        upstream_response = await client.request(
            "POST", target_url, headers=upstream_headers, params=request.query_params, content=body
        )

    if reservation is not None and content is not None:
        programmed_ok: bool | None = None
        try:
            payload = upstream_response.json()
            if isinstance(payload, dict) and "error" in payload:
                programmed_ok = payload["error"] is False
        except ValueError:
            pass

        user = db.get(User, reservation.user_id)
        if user is not None:
            bitstream_service.store(
                db,
                reservation=reservation,
                user=user,
                lab=lab,
                filename=filename or "upload.bin",
                content=content,
                programmed_ok=programmed_ok,
            )
        # Lab mode's completion criterion is exactly this: a file the board
        # confirmed it programmed. The signal is already here, so it costs
        # nothing to record - see services/objectives.py.
        objectives_service.record_bitstream_programmed(db, reservation, bool(programmed_ok))

    response_headers = {
        k: v for k, v in upstream_response.headers.items() if k.lower() not in _HOP_BY_HOP_HEADERS
    }
    return Response(
        content=upstream_response.content, status_code=upstream_response.status_code, headers=response_headers
    )


def _close_arty_session_after_logout(lab: Lab, session_url: str, reservation_id: int, lab_id: int) -> None:
    """Runs after the response to the browser's own /logout click has
    already gone out (see the BackgroundTasks call below) - failures here
    can only be logged, not surfaced to whoever clicked Leave Session."""
    try:
        close_weblab_session(lab, session_url, backend_url=lab.backend_url)
    except httpx.HTTPError:
        logger.warning(
            "Could not close hardware session for reservation %d (lab %d) after in-lab logout",
            reservation_id,
            lab_id,
        )


@router.api_route("/hw/{lab_id}/logout", methods=["POST"])
async def proxy_logout_and_close_reservation(
    lab_id: int, request: Request, background_tasks: BackgroundTasks, db: Session = Depends(get_db)
):
    """
    The *only* hardware-container traffic still routed to this app - see
    [[project_ct210_migration_plan]] for why the rest moved to nginx
    (nginx's own reverse-proxy config now forwards /hw/{lab_id}/* and
    /labfiles/* straight to CT300, with an explicit exception carving
    this one path out to us first).

    The in-lab "Log out" button (arty_lab_overlay's /logout route,
    calling labdiscoverylib's logout()/force_exit()) ends the session on
    CT300 immediately, but our own Reservation row - and therefore the
    "occupied" state everyone else sees - has no way to learn that on its
    own. Buffering this one (small, one-line JSON) response instead of
    streaming it lets us inspect it and, on success, close the lab's
    active reservation in the very same request - no waiting for the
    background sweep (services/queue.py::sweep_logged_out_sessions, still
    in place as a fallback for a closed tab or dropped connection that
    never sends this request at all).
    """
    lab = db.get(Lab, lab_id)
    if lab is None or lab.backend_url is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lab not found")

    target_url = f"{lab.backend_url}/logout"
    upstream_headers = {k: v for k, v in request.headers.items() if k.lower() not in _HOP_BY_HOP_HEADERS}
    upstream_headers.update(
        {
            "X-Forwarded-Prefix": f"/hw/{lab_id}",
            "X-Forwarded-Host": request.headers.get("host", ""),
            "X-Forwarded-Proto": request.url.scheme,
        }
    )
    body = await request.body()

    async with httpx.AsyncClient(follow_redirects=False, timeout=30.0) as client:
        upstream_response = await client.request(
            request.method, target_url, headers=upstream_headers, params=request.query_params, content=body
        )

    if upstream_response.status_code == 200:
        try:
            payload = upstream_response.json()
        except ValueError:
            payload = None
        if isinstance(payload, dict) and payload.get("error") is False:
            reservation = db.scalar(
                select(Reservation).where(
                    Reservation.lab_id == lab_id,
                    Reservation.status == ReservationStatus.active,
                )
            )
            if reservation is not None:
                reservation.status = ReservationStatus.completed
                reservation.usage_end_time = datetime.utcnow()
                db.commit()
                logger.info("Closed reservation %d immediately after in-lab logout", reservation.id)
                # This only ever updated our own database - labdiscoverylib's
                # own DELETE /sessions/{id} (close_weblab_session) is what
                # actually triggers the container's on_dispose hook, and
                # nothing here was calling it (same gap as
                # services/queue.py::sweep_logged_out_sessions, whose own
                # fix explains the scoping below in more detail). Since
                # this route is the fast path nearly every in-lab logout
                # actually takes, that sweep's fallback rarely even sees
                # the reservation still active by the time it runs -
                # this is the fix that needs to actually fire.
                #
                # Scheduled as a background task, not awaited here: Arty's
                # on_dispose reprograms the board over JTAG (~6s), and this
                # route's whole point is answering fast, in the same
                # request the "Log out" click made - the page's own
                # logout() only closes the tab once THIS response comes
                # back, so awaiting that ~6s inline turned a click that
                # used to close the tab immediately into one that visibly
                # hangs for it.
                if lab.name == "Arty Z7 Lab" and reservation.weblab_session_url is not None:
                    background_tasks.add_task(
                        _close_arty_session_after_logout,
                        lab,
                        reservation.weblab_session_url,
                        reservation.id,
                        lab_id,
                    )

    response_headers = {
        k: v for k, v in upstream_response.headers.items() if k.lower() not in _HOP_BY_HOP_HEADERS
    }
    return Response(
        content=upstream_response.content, status_code=upstream_response.status_code, headers=response_headers
    )


@router.api_route("/hw/{lab_id}/{action}", methods=["POST"])
async def proxy_tracked_action(
    lab_id: int, action: str, request: Request, db: Session = Depends(get_db)
):
    """Watch one meaningful hardware action go past, then forward it.

    The third and last path nginx carves out of the otherwise-direct
    /hw/{lab_id}/* route (see deploy/nginx-fpga-remote-lab.conf.j2). Which
    requests arrive here is decided by nginx's own whitelist, so this
    handler is never on the path of the endless /video_feed stream or the
    per-second /status poll; the TRACKED_ACTIONS check below is a second
    lock on the same door, in case a future config sends something else.

    Everything about the forward is unchanged from the caller's point of
    view - same method, same body, same headers, same reply - because the
    lab page that made the request belongs to the hardware container, not
    to us. We only get to look.

    Declared after the /logout and /upload_bitstream routes on purpose:
    those are more specific paths, and FastAPI resolves in declaration
    order, so they keep their own handlers.
    """
    lab = db.get(Lab, lab_id)
    if lab is None or lab.backend_url is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lab not found")

    # One active session per board, so the board's active reservation is
    # whoever is driving it right now. Looked up before the forward
    # rather than after it (the way the objectives tally is) because this
    # one has to be able to stop the request, and an experiment refused
    # only *after* the FPGA was programmed would have refused nothing.
    reservation = db.scalar(
        select(Reservation).where(
            Reservation.lab_id == lab_id,
            Reservation.status == ReservationStatus.active,
        )
    )

    if reservation is not None:
        # The real boundary for a withheld experiment. The injected
        # script greys the button out (see frontend/public/lab-progress.js),
        # but that is a courtesy to the student - anyone with the console
        # open can re-enable it, and this is what actually decides.
        blocked = experiment_service.blocked_for_action(db, reservation.user, action)
        if blocked is not None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=experiment_service.denial_reason(db, reservation.user, blocked),
            )

    body = await request.body()
    request_data: dict = {}
    content_type = request.headers.get("content-type", "")
    if "application/json" in content_type:
        try:
            parsed = json.loads(body or b"{}")
            if isinstance(parsed, dict):
                request_data = parsed
        except ValueError:
            pass

    target_url = f"{lab.backend_url}/{action}"
    upstream_headers = {k: v for k, v in request.headers.items() if k.lower() not in _HOP_BY_HOP_HEADERS}
    upstream_headers.update(
        {
            "X-Forwarded-Prefix": f"/hw/{lab_id}",
            "X-Forwarded-Host": request.headers.get("host", ""),
            "X-Forwarded-Proto": request.url.scheme,
        }
    )

    async with httpx.AsyncClient(follow_redirects=False, timeout=90.0) as client:
        # Generous, because one of these actions is not a quick call:
        # send_current_image pushes 784 pixels to the Pi over UART one
        # acknowledged byte at a time before it answers.
        upstream_response = await client.request(
            "POST", target_url, headers=upstream_headers, params=request.query_params, content=body
        )

    if (
        reservation is not None
        and action in objectives_service.TRACKED_ACTIONS
        and upstream_response.status_code == 200
    ):
        response_data: dict = {}
        try:
            parsed = upstream_response.json()
            if isinstance(parsed, dict):
                response_data = parsed
        except ValueError:
            pass
        objectives_service.record_action(db, reservation, action, request_data, response_data)

    response_headers = {
        k: v for k, v in upstream_response.headers.items() if k.lower() not in _HOP_BY_HOP_HEADERS
    }
    return Response(
        content=upstream_response.content, status_code=upstream_response.status_code, headers=response_headers
    )
