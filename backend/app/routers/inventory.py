"""Fleet inventory: the agent's one endpoint, plus admin management.

Two audiences with deliberately different powers:

  * Agents authenticate with a per-node bearer token and may call
    exactly one route - POST /inventory/report. A stolen agent token
    buys the ability to lie about one shuttle's hardware and nothing
    else: it cannot read users, publish a lab, or see another shuttle.
  * Admins (the existing root-admin allowlist) enrol and remove
    shuttles and read the whole fleet.

Enrolment is an explicit administrative act. There is no route by which
a machine can register itself, because "anything that can reach the API
becomes part of the fleet" is not a trust model.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import require_admin
from app.models import (
    Board,
    Device,
    FpgaFamily,
    Lab,
    LabDeployment,
    LabTemplate,
    Shuttle,
    ShuttleRole,
    User,
)
from app.schemas import (
    AgentReport,
    AgentReportAccepted,
    BoardCreate,
    BoardOut,
    BoardPinRequest,
    BoardUpdate,
    CreateShuttleRequest,
    DeploymentCreate,
    DeploymentOut,
    DeviceOccurrenceOut,
    DiscoveredHostOut,
    DeviceOut,
    GapReportOut,
    LabTemplateCreate,
    LabTemplateOut,
    MessageOut,
    RequirementResultOut,
    ScanResultOut,
    SerialCollisionOut,
    ShuttleAddressUpdate,
    ShuttleEnrolled,
    ShuttleNameUpdate,
    ShuttleOut,
    ProbeOut,
    ShuttleDiagnosisOut,
    ShuttleRepoStatusOut,
    UnclaimedDeviceOut,
)
from app.security import (
    generate_shuttle_token,
    parse_shuttle_token,
    verify_shuttle_secret,
)
from app.config import settings
from app.services import (
    deployments,
    diagnostics,
    discovery,
    fleet_updates,
    inventory,
    matching,
    rebrand,
)
from app.services import requirements as requirements_module

router = APIRouter(prefix="/inventory", tags=["inventory"])


def _diagnosis_out(diagnosis: diagnostics.Diagnosis) -> ShuttleDiagnosisOut:
    return ShuttleDiagnosisOut(
        code=diagnosis.code,
        headline=diagnosis.headline,
        hint=diagnosis.hint,
        probes=[
            ProbeOut(key=p.key, label=p.label, target=p.target, ok=p.ok, detail=p.detail, ms=p.ms)
            for p in diagnosis.probes
        ],
        checked_at=diagnosis.checked_at,
    )


def _shuttle_out(db: Session, shuttle: Shuttle) -> ShuttleOut:
    device_count = db.scalar(
        select(func.count(Device.id)).where(
            Device.shuttle_id == shuttle.id, Device.is_present.is_(True)
        )
    )
    status_now = inventory.shuttle_status(shuttle)
    # Only a node that is actually missing gets probed, and only from
    # cache: listing the fleet is the most-hit admin route there is, and
    # making it wait on ICMP timeouts would mean one dead shuttle slowed
    # down the page whose job is to tell you about it. The refresh this
    # kicks off lands in time for the next poll.
    if status_now != "online":
        diagnosis = diagnostics.diagnose_cached(db, shuttle)
    else:
        # An online shuttle still gets a verdict when its own agent
        # reported something broken inside the lab host. That case is
        # invisible to the network ladder by definition - every rung it
        # can reach is green - and it costs no probing to answer, since
        # the finding arrived with the last report.
        diagnosis = diagnostics.agent_fault(shuttle.id)
    return ShuttleOut(
        id=shuttle.id,
        name=shuttle.name,
        hostname=shuttle.hostname,
        address=shuttle.address,
        role=shuttle.role.value,
        agent_version=shuttle.agent_version,
        last_report_at=shuttle.last_report_at,
        last_report_ip=shuttle.last_report_ip,
        created_at=shuttle.created_at,
        status=status_now,
        device_count=device_count or 0,
        repos=fleet_updates.repo_statuses_for(db, shuttle),
        diagnosis=_diagnosis_out(diagnosis) if diagnosis else None,
    )


# ---- Agent-facing ----------------------------------------------------

def authenticate_agent(
    db: Session = Depends(get_db),
    authorization: str | None = Header(default=None),
) -> Shuttle:
    """Resolve which shuttle is reporting, from its bearer token.

    Every failure returns the same 401 with the same message. Telling a
    caller whether the shuttle id existed, or whether only the secret
    was wrong, would turn this into an oracle for enumerating the fleet.
    """
    unauthorised = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid agent token",
        headers={"WWW-Authenticate": "Bearer"},
    )
    if not authorization or not authorization.lower().startswith("bearer "):
        raise unauthorised

    parsed = parse_shuttle_token(authorization.split(" ", 1)[1].strip())
    if parsed is None:
        raise unauthorised

    shuttle_id, secret = parsed
    shuttle = db.get(Shuttle, shuttle_id)
    if shuttle is None or not verify_shuttle_secret(secret, shuttle.token_hash):
        raise unauthorised

    return shuttle


@router.post("/report", response_model=AgentReportAccepted)
def report(
    payload: AgentReport,
    request: Request,
    db: Session = Depends(get_db),
    shuttle: Shuttle = Depends(authenticate_agent),
):
    """The only route an agent may call.

    Note what is NOT taken from the body: which shuttle this is. That
    comes from the token alone - accepting a self-declared identity here
    would let any agent overwrite any other shuttle's inventory. The
    source address is read off the connection for the same reason - it is
    the one fact about an agent's whereabouts the agent cannot author.
    """
    source_ip = request.client.host if request.client else None
    count, notices = inventory.ingest(db, shuttle, payload, source_ip=source_ip)
    # Separate from ingest()'s own commit on purpose: this flips any
    # pending command to 'running' so it is never handed to the agent
    # twice, which only needs to happen once ingest has already recorded
    # whatever this same report said about a PREVIOUS command's result.
    commands = fleet_updates.pending_commands_for(db, shuttle)
    db.commit()
    return AgentReportAccepted(
        shuttle_id=shuttle.id, devices_recorded=count, notices=notices, commands=commands
    )


# ---- Admin-facing ----------------------------------------------------

admin_router = APIRouter(
    prefix="/admin/fleet", tags=["fleet"], dependencies=[Depends(require_admin)]
)


@admin_router.get("/shuttles", response_model=list[ShuttleOut])
def list_shuttles(db: Session = Depends(get_db)):
    shuttles = db.scalars(select(Shuttle).order_by(Shuttle.id)).all()
    return [_shuttle_out(db, s) for s in shuttles]


@admin_router.post("/shuttles/{shuttle_id}/diagnose", response_model=ShuttleDiagnosisOut)
def diagnose_shuttle(shuttle_id: int, db: Session = Depends(get_db)):
    """Probe a shuttle now and say which layer is actually broken.

    POST rather than GET because it is not a read of stored state: it
    puts packets on the network every time it is called, and `force`
    deliberately bypasses the cache an admin is asking to look past.

    Blocking is the point here - an admin pressed a button and is
    waiting for the answer, unlike the passive diagnosis carried on the
    shuttle list. The probes are individually short-deadlined so the
    all-timeouts worst case still returns in a few seconds.

    Not restricted to offline shuttles: "it says online but a student
    says the lab is dead" is exactly when the per-layer breakdown earns
    its keep.
    """
    shuttle = db.get(Shuttle, shuttle_id)
    if shuttle is None:
        raise HTTPException(status_code=404, detail="Shuttle not found")
    return _diagnosis_out(diagnostics.diagnose(db, shuttle, force=True))


@admin_router.post("/shuttles", response_model=ShuttleEnrolled, status_code=201)
def enrol_shuttle(
    payload: CreateShuttleRequest,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    """Admit a machine to the fleet and mint its token.

    The token is returned here and nowhere else - only its hash is
    stored, so this response is the single opportunity to capture it.

    `name` starts out equal to `address`: nobody has met the machine yet
    at enrolment time, so there is nothing truer to call it than where it
    is reached, and inventing a placeholder (a random slug, "shuttle-7")
    would only replace one guess with a worse one. `PUT .../name` renames
    it once an admin actually knows what to call it - unaffected by this,
    still the way to do that.
    """
    try:
        role = ShuttleRole(payload.role)
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Role must be one of: {', '.join(r.value for r in ShuttleRole)}",
        )

    address = payload.address.strip()
    shuttle = Shuttle(
        name=address,
        role=role,
        address=address,
        token_hash="",  # replaced below, once the row has an id
        enrolled_by_user_id=admin.id,
    )
    db.add(shuttle)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A shuttle at that address is already enrolled",
        )

    # The id has to exist before the token can embed it, hence flush
    # first and fill the hash in second - both inside one transaction, so
    # a shuttle row with an empty token_hash can never be committed.
    token, token_hash = generate_shuttle_token(shuttle.id)
    shuttle.token_hash = token_hash
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A shuttle with that name already exists",
        )
    db.refresh(shuttle)

    return ShuttleEnrolled(shuttle=_shuttle_out(db, shuttle), token=token)


@admin_router.post("/shuttles/{shuttle_id}/rotate-token", response_model=ShuttleEnrolled)
def rotate_token(shuttle_id: int, db: Session = Depends(get_db)):
    """Issue a new token and invalidate the old one immediately.

    The agent stops being able to report until it is reconfigured - that
    is the point, and it is the only remedy available if a token leaks,
    since the stored hash cannot be turned back into the original.
    """
    shuttle = db.get(Shuttle, shuttle_id)
    if shuttle is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Shuttle not found")

    token, token_hash = generate_shuttle_token(shuttle.id)
    shuttle.token_hash = token_hash
    db.commit()
    db.refresh(shuttle)
    return ShuttleEnrolled(shuttle=_shuttle_out(db, shuttle), token=token)


@admin_router.delete("/shuttles/{shuttle_id}", response_model=MessageOut)
def remove_shuttle(shuttle_id: int, db: Session = Depends(get_db)):
    shuttle = db.get(Shuttle, shuttle_id)
    if shuttle is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Shuttle not found")
    name = shuttle.name
    # Devices cascade: they describe this shuttle's hardware and mean
    # nothing without it. Any human-authored Board record will reference
    # a serial rather than a device row, so nothing hand-entered is lost.
    db.delete(shuttle)
    db.commit()
    return MessageOut(success=True, message=f"Shuttle {name} removed from the fleet")


@admin_router.post("/shuttles/{shuttle_id}/repos/{repo_name}/update", response_model=ShuttleRepoStatusOut)
def trigger_repo_update(
    shuttle_id: int,
    repo_name: str,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    """Queue an update for one of this shuttle's managed repos.

    Does not run anything itself - it only writes the row the agent picks
    up on its next report (see services/fleet_updates.py). For a
    "hardware" repo this restarts every board service on the shuttle that
    shares its image, not just the one whose change prompted the click;
    the Fleet page warns about that before this is ever called.
    """
    shuttle = db.get(Shuttle, shuttle_id)
    if shuttle is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Shuttle not found")

    known_repos = {row.name for row in fleet_updates.repo_statuses_for(db, shuttle)}
    if repo_name not in known_repos:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"This shuttle has no repo named {repo_name!r}",
        )

    try:
        fleet_updates.create_update_command(db, shuttle, repo_name, admin.id)
    except ValueError as err:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(err))

    matching_status = next(
        row for row in fleet_updates.repo_statuses_for(db, shuttle) if row.name == repo_name
    )
    return matching_status


@admin_router.get("/devices", response_model=list[DeviceOut])
def list_devices(
    shuttle_id: int | None = None,
    include_absent: bool = False,
    db: Session = Depends(get_db),
):
    query = select(Device).order_by(Device.shuttle_id, Device.id)
    if shuttle_id is not None:
        query = query.where(Device.shuttle_id == shuttle_id)
    if not include_absent:
        query = query.where(Device.is_present.is_(True))
    return list(db.scalars(query))


@admin_router.get("/devices/by-serial", response_model=list[DeviceOut])
def devices_by_serial(
    kind: str,
    usb_serial: str,
    include_absent: bool = False,
    db: Session = Depends(get_db),
):
    """Every device currently claiming one USB identity.

    What the collision-resolution ceremony polls: called once for a
    baseline, then again after a human unplugs one physical unit, so the
    row that disappeared identifies which shuttle it was on.
    """
    query = select(Device).where(Device.kind == kind, Device.usb_serial == usb_serial).order_by(
        Device.shuttle_id
    )
    if not include_absent:
        query = query.where(Device.is_present.is_(True))
    return list(db.scalars(query))


@admin_router.get("/collisions", response_model=list[SerialCollisionOut])
def list_collisions(db: Session = Depends(get_db)):
    """USB identities currently claimed by more than one live device.

    Almost always a non-unique factory serial on a cheap USB-Blaster
    clone rather than a real conflict - see services/matching.py's
    SerialCollision docstring. Each one blocks build_inventory() from
    resolving the affected Board anywhere until a human breaks the tie
    with the pin endpoint below.
    """
    shuttles = {s.id: s for s in db.scalars(select(Shuttle))}
    occurrences_of = []
    for c in matching.find_collisions(db):
        occurrences = []
        for d in c.devices:
            shuttle = shuttles.get(d.shuttle_id)
            rebrandable, block_reason = rebrand.classify(d.usb_vendor_id, d.usb_product_id)
            occurrences.append(
                DeviceOccurrenceOut(
                    device_id=d.id,
                    shuttle_id=d.shuttle_id,
                    shuttle_name=shuttle.name if shuttle else "?",
                    shuttle_address=shuttle.address if shuttle else None,
                    sysfs_path=d.sysfs_path,
                    product=d.product,
                    manufacturer=d.manufacturer,
                    first_seen_at=d.first_seen_at,
                    usb_vendor_id=d.usb_vendor_id,
                    usb_product_id=d.usb_product_id,
                    rebrandable=rebrandable,
                    rebrand_block_reason=block_reason,
                )
            )
        occurrences_of.append(SerialCollisionOut(kind=c.kind, usb_serial=c.usb_serial, occurrences=occurrences))
    return occurrences_of


# ---- Boards ----------------------------------------------------------
#
# A board is the human half of the model: discovery finds a cable, a
# person says what is on the end of it. That step cannot be automated
# away - an IDCODE identifies silicon, not a board, and the USB-Blaster
# in this lab reports one code shared by three chip families.


def _board_out(db: Session, board: Board) -> BoardOut:
    # Resolved live rather than stored: the board is wherever its
    # programmer is currently being reported from. Once pinned (see
    # BoardPinRequest), resolution trusts only that shuttle/port - the
    # same rule build_inventory() applies - instead of "whichever shuttle
    # happens to report this serial", which is exactly the ambiguity a
    # pin exists to remove.
    query = (
        select(Shuttle.id, Shuttle.name)
        .join(Device, Device.shuttle_id == Shuttle.id)
        .where(
            Device.usb_serial == board.programmer_serial,
            Device.is_present.is_(True),
        )
    )
    if board.pinned_shuttle_id is not None:
        query = query.where(Shuttle.id == board.pinned_shuttle_id)
        if board.pinned_sysfs_path:
            query = query.where(Device.sysfs_path == board.pinned_sysfs_path)
    row = db.execute(query.limit(1)).first()
    return BoardOut(
        id=board.id,
        label=board.label,
        family=board.family.value,
        expected_idcode=board.expected_idcode,
        programmer_serial=board.programmer_serial,
        video_capture_serial=board.video_capture_serial,
        gpio_endpoint=board.gpio_endpoint,
        notes=board.notes,
        created_at=board.created_at,
        pinned_shuttle_id=board.pinned_shuttle_id,
        pinned_sysfs_path=board.pinned_sysfs_path,
        shuttle_id=row[0] if row else None,
        shuttle_name=row[1] if row else None,
    )


@admin_router.get("/boards", response_model=list[BoardOut])
def list_boards(db: Session = Depends(get_db)):
    boards = db.scalars(select(Board).order_by(Board.id)).all()
    return [_board_out(db, b) for b in boards]


@admin_router.get("/boards/unclaimed", response_model=list[UnclaimedDeviceOut])
def list_unclaimed(db: Session = Depends(get_db)):
    """Programmers that are attached but that no board has claimed.

    This is the queue an admin works through after someone plugs
    something in.
    """
    shuttles = {s.id: s.name for s in db.scalars(select(Shuttle))}
    return [
        UnclaimedDeviceOut(
            device_id=d.id,
            shuttle_id=d.shuttle_id,
            shuttle_name=shuttles.get(d.shuttle_id, "?"),
            usb_serial=d.usb_serial,
            product=d.product,
            manufacturer=d.manufacturer,
            signature=d.signature,
            sysfs_path=d.sysfs_path,
            jtag_chain=d.jtag_chain,
            first_seen_at=d.first_seen_at,
        )
        for d in matching.unclaimed_devices(db)
    ]


def _validate_gpio_reachable(endpoint: str | None) -> None:
    """A GPIO controller must actually answer on the network when it is
    set - the point of tying this to discovery is that you cannot bind a
    board to a Pi that is not there. Skipped in tests (no such network).
    """
    if not endpoint or not settings.verify_endpoint_reachability:
        return
    parsed = discovery.parse_endpoint(endpoint)
    if parsed is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"GPIO endpoint must be host:port, e.g. 10.30.70.50:20000 (got {endpoint!r})",
        )
    host, port = parsed
    if not discovery.is_reachable(host, port):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"{endpoint} is not reachable on the network right now. Pick a controller "
                "from Discovery, or check the Pi is powered and its io_interface is running."
            ),
        )


@admin_router.post("/boards", response_model=BoardOut, status_code=201)
def register_board(
    payload: BoardCreate,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    try:
        family = FpgaFamily(payload.family)
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Family must be one of: {', '.join(f.value for f in FpgaFamily)}",
        )

    # Refuse a serial nothing has ever reported. Almost always a typo,
    # and a board bound to a serial that does not exist would silently
    # never satisfy any requirement - failing now, with the reason, beats
    # failing later without one.
    seen = db.scalar(
        select(Device.id).where(Device.usb_serial == payload.programmer_serial).limit(1)
    )
    if seen is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"No shuttle has reported a device with serial "
                f"{payload.programmer_serial!r}. Check the serial, or wait for the "
                "agent on that shuttle to report."
            ),
        )

    # The DB's unique index now allows a second board on the same serial
    # once pinned (that is exactly what resolving a collision needs) -
    # so the ordinary, unpinned path has to refuse the duplicate here
    # instead, to keep today's behaviour for the common case where the
    # serial really is unique.
    if payload.pinned_shuttle_id is None:
        already = db.scalar(
            select(Board.id).where(Board.programmer_serial == payload.programmer_serial).limit(1)
        )
        if already is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    "That programmer serial is already registered to a board. If this is "
                    "a serial collision (the same clone hardware reporting an identical, "
                    "non-unique ID on two different boards), resolve it from the "
                    "collision banner instead of registering here."
                ),
            )

    _validate_gpio_reachable(payload.gpio_endpoint)

    board = Board(
        label=payload.label.strip(),
        family=family,
        expected_idcode=payload.expected_idcode,
        programmer_serial=payload.programmer_serial,
        video_capture_serial=payload.video_capture_serial,
        gpio_endpoint=payload.gpio_endpoint,
        notes=payload.notes,
        registered_by_user_id=admin.id,
        pinned_shuttle_id=payload.pinned_shuttle_id,
        pinned_sysfs_path=payload.pinned_sysfs_path,
    )
    db.add(board)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="That label, or that programmer serial, is already registered to a board",
        )
    db.refresh(board)
    return _board_out(db, board)


@admin_router.post("/boards/{board_id}/pin", response_model=BoardOut)
def pin_board(board_id: int, payload: BoardPinRequest, db: Session = Depends(get_db)):
    """Record a human's resolution of a serial collision.

    Called once per board, once per collision, as an admin unplugs
    devices one at a time and watches which shuttle's report disappears
    (see GET .../devices/by-serial). Sending shuttle_id=None-equivalent
    is not offered here - to unpin, PATCH the board directly via
    BoardUpdate would need the same fields; this endpoint only ever
    narrows the match, since widening it back to "trust any shuttle
    reporting this serial" while a real collision is still live would
    reintroduce the exact ambiguity this exists to remove.
    """
    board = db.get(Board, board_id)
    if board is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Board not found")
    shuttle = db.get(Shuttle, payload.shuttle_id)
    if shuttle is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Shuttle not found")

    board.pinned_shuttle_id = payload.shuttle_id
    board.pinned_sysfs_path = payload.sysfs_path
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Another board is already pinned to that exact shuttle and port",
        )
    db.refresh(board)
    return _board_out(db, board)


@admin_router.patch("/boards/{board_id}", response_model=BoardOut)
def update_board(board_id: int, payload: BoardUpdate, db: Session = Depends(get_db)):
    """Revise a board's recorded details.

    Only fields actually present in the request are touched, so a client
    sending one field cannot blank the rest. An empty string clears an
    optional field - that is how a capture card or GPIO controller gets
    unassigned - while omitting the field leaves it alone.
    """
    board = db.get(Board, board_id)
    if board is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Board not found")

    fields = payload.model_dump(exclude_unset=True)

    if "family" in fields and fields["family"] is not None:
        try:
            board.family = FpgaFamily(fields.pop("family"))
        except ValueError:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Family must be one of: {', '.join(f.value for f in FpgaFamily)}",
            )

    if fields.get("video_capture_serial"):
        # Refuse a serial nothing has reported, same as at registration -
        # a board pointed at a capture card that does not exist would
        # report "not attached" forever with no hint that the value was
        # simply mistyped.
        seen = db.scalar(
            select(Device.id)
            .where(Device.usb_serial == fields["video_capture_serial"])
            .limit(1)
        )
        if seen is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"No shuttle has reported a device with serial "
                    f"{fields['video_capture_serial']!r}"
                ),
            )

    if fields.get("gpio_endpoint"):
        _validate_gpio_reachable(fields["gpio_endpoint"])

    for name, value in fields.items():
        if name == "family":
            continue
        # Empty string means "clear this", None means "not supplied".
        setattr(board, name, value if value != "" else None)

    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="That label is already in use"
        )
    db.refresh(board)
    return _board_out(db, board)


@admin_router.delete("/boards/{board_id}", response_model=MessageOut)
def delete_board(board_id: int, db: Session = Depends(get_db)):
    board = db.get(Board, board_id)
    if board is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Board not found")
    label = board.label
    db.delete(board)
    db.commit()
    return MessageOut(success=True, message=f"Board {label} deregistered")


# ---- Lab templates ---------------------------------------------------


@admin_router.get("/templates", response_model=list[LabTemplateOut])
def list_templates(db: Session = Depends(get_db)):
    return list(db.scalars(select(LabTemplate).order_by(LabTemplate.id)))


@admin_router.post("/templates", response_model=LabTemplateOut, status_code=201)
def create_template(
    payload: LabTemplateCreate,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    # Parse before storing, so a template can never hold a shape the
    # matching engine will later choke on. The error text names the
    # accepted types rather than leaking a pydantic traceback.
    try:
        requirements_module.parse(payload.requirements)
    except ValidationError as err:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Invalid requirements: {err.errors()[0].get('msg', 'unrecognised shape')}",
        )

    template = LabTemplate(
        name=payload.name.strip(),
        description=payload.description,
        requirements=payload.requirements,
        created_by_user_id=admin.id,
    )
    db.add(template)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="A template with that name already exists"
        )
    db.refresh(template)
    return template


@admin_router.delete("/templates/{template_id}", response_model=MessageOut)
def delete_template(template_id: int, db: Session = Depends(get_db)):
    template = db.get(LabTemplate, template_id)
    if template is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Template not found")
    name = template.name
    db.delete(template)
    db.commit()
    return MessageOut(success=True, message=f"Template {name} deleted")


# ---- The gap report --------------------------------------------------


def _gap_out(report: matching.GapReport) -> GapReportOut:
    return GapReportOut(
        shuttle_id=report.shuttle_id,
        shuttle_name=report.shuttle_name,
        template_id=report.template_id,
        template_name=report.template_name,
        deployable=report.deployable,
        missing_count=report.missing_count,
        results=[
            RequirementResultOut(type=r.type, status=r.status.value, message=r.message)
            for r in report.results
        ],
        board_id=report.board_id,
        family=report.family,
    )


@admin_router.get("/templates/{template_id}/gaps", response_model=list[GapReportOut])
def template_gaps(template_id: int, db: Session = Depends(get_db)):
    """Where can this lab run, and what is stopping it everywhere else?"""
    template = db.get(LabTemplate, template_id)
    if template is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Template not found")
    return [_gap_out(r) for r in matching.evaluate_across_fleet(db, template)]


@admin_router.get("/gaps", response_model=list[GapReportOut])
def all_gaps(db: Session = Depends(get_db)):
    """Every template against every shuttle - the fleet overview."""
    reports = []
    for template in db.scalars(select(LabTemplate).order_by(LabTemplate.id)):
        reports.extend(matching.evaluate_across_fleet(db, template))
    return [_gap_out(r) for r in reports]


@admin_router.post("/scan", response_model=ScanResultOut)
def scan_network(db: Session = Depends(get_db)):
    """Discover what is on the lab network - the Raspberry Pis driving
    board switches, other shuttles, any reachable host - the way a Wi-Fi
    scan lists what is in range.

    Read-only and admin-only (see the router dependency). Results are
    annotated with what we already know: a Pi already assigned to a
    board reads as that, an unassigned one that answers on the
    io_interface port reads as usable for a GPIO endpoint.
    """
    shuttle_addr = {s.address: s.name for s in db.scalars(select(Shuttle)) if s.address}
    gpio: dict[str, str] = {}
    for board in db.scalars(select(Board)):
        if board.gpio_endpoint:
            gpio[board.gpio_endpoint.split(":")[0]] = board.label

    result = discovery.scan(shuttle_addr, gpio)
    return ScanResultOut(
        subnet=result.subnet,
        duration_ms=result.duration_ms,
        hosts=[
            DiscoveredHostOut(
                ip=h.ip, mac=h.mac, vendor=h.vendor, kind=h.kind,
                open_ports=h.open_ports, note=h.note,
            )
            for h in result.hosts
        ],
    )


@admin_router.get("/unused", response_model=list[DeviceOut])
def unused(db: Session = Depends(get_db)):
    """Hardware no template has any use for - the spare side of the report."""
    return matching.unused_devices(db)


# ---- Deployments -----------------------------------------------------
#
# Binding a catalogue entry to a physical board. Until one of these
# exists for a lab, that lab behaves exactly as it always has.


def _deployment_out(db: Session, deployment: LabDeployment) -> DeploymentOut:
    resolved = deployments.resolve(db, deployment.lab)
    return DeploymentOut(
        id=deployment.id,
        lab_id=deployment.lab_id,
        lab_name=deployment.lab.name,
        template_id=deployment.template_id,
        template_name=deployment.template.name,
        board_id=deployment.board_id,
        board_label=deployment.board.label,
        port=deployment.port,
        is_enabled=deployment.is_enabled,
        created_at=deployment.created_at,
        shuttle_id=resolved.shuttle.id if resolved and resolved.shuttle else None,
        shuttle_name=resolved.shuttle.name if resolved and resolved.shuttle else None,
        backend_url=resolved.backend_url if resolved else None,
        available=bool(resolved and resolved.available),
        reason=resolved.reason if resolved else None,
        last_access_error=deployment.last_access_error,
        last_access_error_at=deployment.last_access_error_at,
    )


@admin_router.get("/deployments", response_model=list[DeploymentOut])
def list_deployments(db: Session = Depends(get_db)):
    rows = db.scalars(select(LabDeployment).order_by(LabDeployment.id)).all()
    return [_deployment_out(db, d) for d in rows]


@admin_router.post("/deployments", response_model=DeploymentOut, status_code=201)
def create_deployment(payload: DeploymentCreate, db: Session = Depends(get_db)):
    """Bind a lab to a board. This is the moment a lab starts being
    governed by the inventory instead of by its static backend_url."""
    lab = db.get(Lab, payload.lab_id)
    if lab is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lab not found")
    template = db.get(LabTemplate, payload.template_id)
    if template is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Template not found")
    board = db.get(Board, payload.board_id)
    if board is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Board not found")

    deployment = LabDeployment(
        lab_id=lab.id,
        template_id=template.id,
        board_id=board.id,
        port=payload.port,
    )
    db.add(deployment)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="That lab already has a deployment - delete it first to rebind",
        )
    db.refresh(deployment)
    # Deliberately does NOT touch lab.is_public: a freshly-bound board
    # stays hidden from students until an admin explicitly publishes it
    # via PATCH /labs/{id}/publish (see that endpoint's docstring - having
    # hardware and being announced to students are separate questions).
    return _deployment_out(db, deployment)


@admin_router.post("/deployments/{deployment_id}/enable", response_model=DeploymentOut)
def set_deployment_enabled(
    deployment_id: int, enabled: bool = True, db: Session = Depends(get_db)
):
    """Take a lab in or out of service without unbinding it."""
    deployment = db.get(LabDeployment, deployment_id)
    if deployment is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Deployment not found")
    deployment.is_enabled = enabled
    db.commit()
    db.refresh(deployment)
    return _deployment_out(db, deployment)


@admin_router.delete("/deployments/{deployment_id}", response_model=MessageOut)
def delete_deployment(deployment_id: int, db: Session = Depends(get_db)):
    """Unbind. The lab reverts to its static backend_url, exactly as
    before it was ever deployed - which is what makes this reversible."""
    deployment = db.get(LabDeployment, deployment_id)
    if deployment is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Deployment not found")
    name = deployment.lab.name
    db.delete(deployment)
    db.commit()
    return MessageOut(
        success=True, message=f"{name} is no longer bound to a board; its static URL applies again"
    )


@admin_router.put("/shuttles/{shuttle_id}/name", response_model=ShuttleOut)
def rename_shuttle(shuttle_id: int, payload: ShuttleNameUpdate, db: Session = Depends(get_db)):
    """Change a shuttle's admin-chosen label.

    Reporting is keyed off the agent's token, never off this name (see
    Shuttle.name), so renaming never disturbs a running agent or session
    - it only changes what the fleet page displays.
    """
    shuttle = db.get(Shuttle, shuttle_id)
    if shuttle is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Shuttle not found")
    shuttle.name = payload.name.strip()
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A shuttle with that name already exists",
        )
    db.refresh(shuttle)
    return _shuttle_out(db, shuttle)


@admin_router.put("/shuttles/{shuttle_id}/address", response_model=ShuttleOut)
def set_shuttle_address(
    shuttle_id: int, payload: ShuttleAddressUpdate, db: Session = Depends(get_db)
):
    """Set where this shuttle's lab containers are reached.

    Kept as an explicit admin action rather than something an agent can
    report, because this is the value student browsers are ultimately
    sent to.
    """
    shuttle = db.get(Shuttle, shuttle_id)
    if shuttle is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Shuttle not found")
    shuttle.address = payload.address.strip()
    db.commit()
    db.refresh(shuttle)
    return _shuttle_out(db, shuttle)
