from datetime import datetime, timezone

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import get_current_user, require_admin
from app.models import Lab, Reservation, ReservationAccessType, ReservationStatus, User, UserRole
from app.schemas import (
    BlockedExperimentOut,
    LabAccessOut,
    LabAccessPolicyUpdate,
    LabCreate,
    LabDurationsUpdate,
    LabOut,
    LabPublishRequest,
    SessionProgressOut,
)
from app.services.availability import next_available_at
from app.services import deployments
from app.services import experiments as experiment_service
from app.services import lab_access
from app.services import objectives as objectives_service
from app.services import quota as quota_service
from app.services.weblab import WeblabSessionError, start_weblab_session

router = APIRouter(prefix="/labs", tags=["labs"])


def _to_out(db: Session, lab: Lab, queue_count: int, viewer: User | None = None) -> LabOut:
    # This is a generic, mode-agnostic display (the Boards card isn't
    # asking about Demo or Lab specifically yet) - Lab's longer duration is
    # used deliberately as the conservative case, since a time reported
    # free for a Lab session is then also free for a shorter Demo one.
    #
    # `viewer` is passed on the catalogue read, where the answer is "when
    # can *you* start": a group quota changes how much contiguous free
    # time they need. The admin write endpoints below leave it out - the
    # board they just edited has no particular person waiting on it.
    available_at = next_available_at(db, lab, ReservationAccessType.lab, user=viewer)
    # None for a lab with no deployment, which is every lab until an
    # admin binds one - see services/deployments.py.
    resolved = deployments.resolve(db, lab)
    return LabOut(
        id=lab.id,
        name=lab.name,
        description=lab.description,
        status=lab.status,
        queue_count=queue_count,
        image_url=lab.image_url,
        keywords=lab.keywords,
        features=lab.features,
        is_public=lab.is_public,
        next_available_at=available_at.replace(tzinfo=timezone.utc) if available_at is not None else None,
        guide_url=lab.guide_url,
        demo_session_duration_seconds=lab.demo_session_duration_seconds,
        lab_session_duration_seconds=lab.lab_session_duration_seconds,
        access_policy=lab.access_policy,
        deployment_status=resolved.status if resolved else None,
        unavailable_reason=resolved.reason if resolved else None,
    )


@router.get("", response_model=list[LabOut])
def list_labs(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    rows = db.execute(
        select(
            Lab,
            func.count(Reservation.id).filter(Reservation.status == ReservationStatus.pending).label(
                "queue_count"
            ),
        )
        .outerjoin(Reservation, Reservation.lab_id == Lab.id)
        .group_by(Lab.id)
        .order_by(Lab.id)
    ).all()

    entries = [_to_out(db, lab, queue_count or 0, viewer=user) for lab, queue_count in rows]

    # A deployed lab whose hardware is not currently fit to serve is
    # withdrawn from the catalogue rather than left bookable - today that
    # failure is discovered by a student, mid-session, as a black video
    # feed. Admins keep seeing it, annotated with why, since hiding a
    # fault from the people who fix it helps nobody.
    #
    # is_public is filtered here too, not just left to the frontend: a
    # student calling this endpoint directly must see the exact same
    # catalogue the UI renders, not a "coming soon" placeholder built
    # from data that already leaked the lab's name/description/image.
    if user.role is UserRole.admin:
        return entries
    # One query for the whole catalogue rather than one per lab - see
    # services/lab_access.py. A group-restricted lab the caller has no
    # grant for is dropped entirely, exactly as an unpublished one is:
    # a course they are not on should not advertise itself to them.
    allowed = lab_access.allowed_lab_ids(db, user)
    labs_by_id = {lab.id: lab for lab, _ in rows}
    return [
        e
        for e in entries
        if e.is_public
        and e.deployment_status != "unavailable"
        and lab_access.can_use(db, user, labs_by_id[e.id], allowed=allowed)
    ]


@router.post("", response_model=LabOut, status_code=201)
def create_lab(payload: LabCreate, db: Session = Depends(get_db), _: User = Depends(require_admin)):
    # require_admin checks the role server-side - the old repo only hid the
    # "create lab" button in the UI and never verified this on the backend.
    lab = Lab(
        name=payload.name,
        description=payload.description,
        image_url=payload.image_url,
        backend_url=payload.backend_url,
        keywords=payload.keywords,
        features=payload.features,
        is_public=payload.is_public,
    )
    db.add(lab)
    db.commit()
    db.refresh(lab)
    return _to_out(db, lab, 0)


@router.patch("/{lab_id}/publish", response_model=LabOut)
def publish_lab(
    lab_id: int,
    payload: LabPublishRequest,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    """Show or hide a lab in the student catalogue - independent of
    whether it's bound to working hardware (see LabPublishRequest). The
    deliberate, separate step for "this is ready to announce", as
    opposed to "this happens to have a board attached right now"."""
    lab = db.get(Lab, lab_id)
    if lab is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Lab not found")
    lab.is_public = payload.is_public
    db.commit()

    queue_count = db.scalar(
        select(func.count(Reservation.id)).where(
            Reservation.lab_id == lab_id, Reservation.status == ReservationStatus.pending
        )
    )
    return _to_out(db, lab, queue_count or 0)


@router.patch("/{lab_id}/access-policy", response_model=LabOut)
def update_lab_access_policy(
    lab_id: int,
    payload: LabAccessPolicyUpdate,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    """Restrict a board to enrolled courses, or open it to everyone.

    Switching to `groups` takes effect on the next catalogue load and the
    next booking - it deliberately does not cancel reservations already
    made. Someone mid-session keeps the board until their time runs out,
    which is the humane behaviour and also the safe one: revoking
    hardware out from under a running JTAG programming run is how you
    leave an FPGA in a half-configured state.
    """
    lab = db.get(Lab, lab_id)
    if lab is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Lab not found")
    lab.access_policy = payload.access_policy
    db.commit()

    queue_count = db.scalar(
        select(func.count(Reservation.id)).where(
            Reservation.lab_id == lab_id, Reservation.status == ReservationStatus.pending
        )
    )
    return _to_out(db, lab, queue_count or 0)


@router.patch("/{lab_id}/durations", response_model=LabOut)
def update_lab_durations(
    lab_id: int,
    payload: LabDurationsUpdate,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    """Per-lab override of the global demo/lab session length (Fleet
    page). Flows straight into services/availability.py::session_length_for,
    which every reservation-window/quota/calendar calculation already goes
    through - so the calendar's slot width for this lab updates itself the
    moment this is saved, with nothing else to keep in sync by hand.

    This is the *default* length only: a group with a quota on this board
    (services/quota.py) keeps its granted length regardless of what is
    saved here, which is the point of granting it."""
    lab = db.get(Lab, lab_id)
    if lab is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Lab not found")
    lab.demo_session_duration_seconds = payload.demo_session_duration_seconds
    lab.lab_session_duration_seconds = payload.lab_session_duration_seconds
    db.commit()

    queue_count = db.scalar(
        select(func.count(Reservation.id)).where(
            Reservation.lab_id == lab_id, Reservation.status == ReservationStatus.pending
        )
    )
    return _to_out(db, lab, queue_count or 0)


@router.get("/{lab_id}/access", response_model=LabAccessOut)
def access_lab(
    lab_id: int,
    request: Request,
    view: str | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    lab = db.get(Lab, lab_id)
    if lab is None or lab.backend_url is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lab not found")

    # Checked before the reservation, not after: a restriction added while
    # someone held a booking has to take effect on their next entry, and a
    # reservation made before the lab was restricted must not act as a
    # standing key to it.
    if not lab_access.can_use(db, user, lab):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail=lab_access.denial_reason(lab)
        )

    # Enforced here as well as in the listing: hiding a lab from the
    # catalogue is not access control, and a user holding a reservation
    # from before the hardware broke still has a working link to it.
    resolved = deployments.resolve(db, lab)
    if resolved is not None and not resolved.available:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"This lab is temporarily unavailable: {resolved.reason}",
        )

    reservation = db.scalar(
        select(Reservation).where(
            Reservation.lab_id == lab_id,
            Reservation.user_id == user.id,
            Reservation.status == ReservationStatus.active,
        )
    )
    if reservation is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You need an active reservation to access this lab",
        )

    # Recorded on first access, not at booking time, and never overwritten:
    # a slot booked from a laptop is routinely used from somewhere else
    # hours later, and it is where the session was actually driven from
    # that matters. uvicorn runs with --proxy-headers behind nginx (see
    # deploy/fpga-remote-lab.service), so request.client.host is already
    # the real browser address rather than the proxy's.
    if reservation.origin_ip is None:
        reservation.origin_ip = request.client.host if request.client else None
        reservation.user_agent = (request.headers.get("user-agent") or "")[:500] or None
        # Committed here rather than riding along with the session-start
        # commit below: re-accessing an already-open session takes the
        # other branch entirely, which never commits, so the record would
        # be lost for exactly the users who reload the page.
        db.commit()

    # Reuse the session started for this reservation if one already
    # exists - each fresh call otherwise opens a brand-new WebLab session
    # on the same physical board, so opening several tabs (or clicking
    # Access more than once) would give each of them independent,
    # simultaneous control over the same hardware.
    if reservation.weblab_session_url is None:
        # How long this user gets on this board, and which clock that is
        # counted from, now comes from the quota granted to their group -
        # falling back to the single global session length when no group
        # of theirs has one for this lab. See services/quota.py for why
        # the two clocks (hardware_started_at vs usage_start_time) are not
        # interchangeable.
        quota = quota_service.resolve(db, user, lab, reservation.access_type)
        remaining = quota_service.remaining_seconds(reservation, quota)
        back_url = f"{str(request.base_url).rstrip('/')}/boards"

        # "video" is not a new access_type - it still books/queues/quotas
        # exactly like "lab" (see reservation.access_type below, unchanged).
        # It only picks which overlay page CT300 renders for this session,
        # via a distinct client_data mode value (see arty_lab_overlay's
        # _session_mode()). The query param is for an immediate access-now
        # click; reservation.requested_view is the same choice persisted at
        # booking time (see routers/reservations.py) so a reservation made
        # from Access Video Experiment still opens the video page later
        # however it ends up being opened (promoted from the queue, resumed
        # from "My reservations", a page reload...) without the caller
        # having to remember and re-pass `view` itself. Only takes effect
        # on the session's first open; see the reservation.weblab_session_url
        # reuse note above - a session already open in one mode is not
        # restarted into the other by a later call with a different view.
        effective_view = view or reservation.requested_view
        # "imgproc" is the same non-new-access_type trick as "video" above:
        # it books/queues under "demo" (see the Arty dashboard card), and
        # only exists so arty_lab_overlay's _session_mode() can tell this
        # apart from a plain Access Demo session and render its own page.
        if effective_view == "video":
            session_mode = "lab_video"
        elif effective_view == "imgproc":
            session_mode = "demo_imgproc"
        else:
            session_mode = reservation.access_type.value

        try:
            session_url = start_weblab_session(
                lab,
                user,
                duration_seconds=remaining,
                back_url=back_url,
                # Health already checked above, so this is the address of
                # the shuttle currently holding the board.
                backend_url=resolved.backend_url if resolved else None,
                # Demo vs Lab (vs the Arty-only video view), carried into
                # the hardware session so the overlay serves the matching
                # panel (see services/weblab.py).
                mode=session_mode,
            )
        except (httpx.HTTPError, WeblabSessionError) as err:
            # This reservation never opened a session (weblab_session_url
            # is still None, or this branch would not have run) - it is
            # exactly the "dead end" access-now already refuses to create
            # when the health check fails up front. The health check
            # cannot predict every failure, though - reachable-and-present
            # hardware can still fail to actually initialize - so the same
            # rule is enforced here too: a reservation that never got in
            # is cancelled rather than left "active" for the user to
            # notice and clear themselves.
            reservation.status = ReservationStatus.cancelled
            # Recorded on the deployment, not just this reservation, so
            # it survives past this one cancelled row and shows up on the
            # fleet page - the periodic health check that gates access
            # only knows the hardware is present and signalling; it has
            # no way to see a real session fail to initialize, so without
            # this an admin only learns about it if a student says so.
            if resolved is not None and resolved.deployment is not None:
                resolved.deployment.last_access_error = str(err)
                resolved.deployment.last_access_error_at = datetime.utcnow()
            db.commit()
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"Could not start a session on the lab hardware: {err}",
            )
        reservation.weblab_session_url = session_url
        reservation.hardware_started_at = datetime.utcnow()
        # A session just opened successfully - whatever the last failure
        # was, it no longer describes this deployment's current state.
        if resolved is not None and resolved.deployment is not None:
            resolved.deployment.last_access_error = None
            resolved.deployment.last_access_error_at = None
        db.commit()
    else:
        session_url = reservation.weblab_session_url

    # Send the browser through our own reverse proxy (see
    # routers/hardware_proxy.py) instead of straight at the bare CT300
    # host:port - the container's own root-relative asset/AJAX URLs only
    # resolve correctly against whatever origin the browser is currently
    # on, and CT300 alone doesn't serve them under this origin.
    parsed_session_url = httpx.URL(session_url)
    proxied_path = f"/hw/{lab.id}{parsed_session_url.path}"
    if parsed_session_url.query:
        proxied_path = f"{proxied_path}?{parsed_session_url.query.decode()}"
    proxied_url = f"{str(request.base_url).rstrip('/')}{proxied_path}"

    return LabAccessOut(backend_url=proxied_url)


@router.get("/session/progress", response_model=SessionProgressOut)
def my_session_progress(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """How far the caller is through the criteria of their live session.

    Polled by the progress panel injected into the lab page (see
    frontend/public/lab-progress.js). That page is served from the
    hardware container but under this origin, so the caller's session
    cookie identifies them here exactly as it would from the SPA - no
    token has to be handed across the boundary.

    404 rather than an empty payload when nothing is running: the panel
    treats it as "no live session, draw nothing", which is also the right
    answer for a lab page left open after the session ended.
    """
    reservation = db.scalar(
        select(Reservation).where(
            Reservation.user_id == user.id,
            Reservation.status == ReservationStatus.active,
        )
    )
    if reservation is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No active session")

    # Which controls the page should grey out, computed here rather than
    # left to the script: the browser must never be the thing deciding
    # what this user may run. The proxy refuses the action regardless
    # (see routers/hardware_proxy.py) - this only spares the student
    # pressing a button that was always going to fail.
    blocked = []
    for key in sorted(experiment_service.blocked_keys(db, user)):
        experiment = experiment_service.BY_KEY[key]
        blocked.append(
            BlockedExperimentOut(
                key=experiment.key,
                name=experiment.name,
                reason=experiment_service.restriction_reason(db, user, key),
                button_ids=list(experiment.button_ids),
            )
        )
    return SessionProgressOut(
        **objectives_service.progress_for(db, reservation), blocked_experiments=blocked
    )
