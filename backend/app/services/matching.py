"""Comparing what a lab needs against what a shuttle actually has.

The whole engine is one loop over polymorphic objects; the interesting
decisions live in services/requirements.py, and this module only assembles
the view they check against.

Two answers come out of it, and both were asked for:

    what is missing   evaluate a template against each shuttle
    what is spare     hardware no template has any use for
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Board, Device, FpgaFamily, LabTemplate, Shuttle
from app.services import requirements as req


@dataclass
class ShuttleInventory:
    """One shuttle's hardware, as a requirement needs to see it.

    `boards` are resolved rather than stored: a Board records the serial
    of its programmer, so the boards "on" this shuttle are whichever ones
    the shuttle is currently reporting that serial for. Moving a board to
    another machine therefore needs no edit anywhere - it simply starts
    appearing in a different inventory.
    """

    shuttle: Shuttle
    devices: list[Device] = field(default_factory=list)
    boards: list[Board] = field(default_factory=list)
    # Which board this particular evaluation is about, resolved from the
    # template's own fpga requirement (see evaluate). Requirements that
    # are per-board rather than per-shuttle - a capture card serves ONE
    # board's HDMI output, not the machine - check against this instead
    # of taking whatever else happens to be plugged into the same
    # shuttle. None when the template names no family, in which case the
    # question genuinely is about the shuttle.
    subject_board: Board | None = None
    # What the template ASKED for, as opposed to what was found. The two
    # differ in a way that matters: a template naming no family is
    # genuinely a question about the shuttle, while a template naming
    # one whose board is absent cannot have its per-board requirements
    # answered at all - and answering them against whatever else is
    # plugged in reports a capture card as healthy for a board that is
    # not there.
    subject_family: FpgaFamily | None = None

    def find_board(self, family: FpgaFamily) -> Board | None:
        for board in self.boards:
            if board.family == family:
                return board
        return None

    def find_device(self, *, kind: str, signature: str | None = None) -> Device | None:
        for device in self.devices:
            if device.kind != kind:
                continue
            if signature is not None and device.signature != signature:
                continue
            return device
        return None

    def find_device_by_serial(self, serial: str) -> Device | None:
        for device in self.devices:
            if device.usb_serial == serial:
                return device
        return None

    def device_for_board(self, board: Board) -> Device | None:
        for device in self.devices:
            if device.usb_serial == board.programmer_serial:
                return device
        return None


@dataclass
class GapReport:
    shuttle_id: int
    shuttle_name: str
    template_id: int
    template_name: str
    results: list[req.RequirementResult]
    # Which board every per-board requirement in `results` was resolved
    # against (video_capture, gpio) - one value for the whole report,
    # not per-result, because `evaluate` resolves it once and every
    # requirement checks against that same board. None when the template
    # names no family (a whole-shuttle question) OR when it names one
    # this shuttle has no board of yet - the latter is exactly the case
    # a "fpga: missing" result needs the UI to offer registering a new
    # board for, rather than fixing a field on one that doesn't exist.
    board_id: int | None = None
    # The family the template asked for, so the UI can pre-fill a
    # "register a board" fix without re-deriving it from prose.
    family: str | None = None

    @property
    def deployable(self) -> bool:
        # Degraded counts as not deployable: hardware that is present but
        # not working produces a lab that looks fine in the catalogue and
        # fails once a student is inside it, which is worse than one that
        # is honestly unavailable.
        return all(r.status is req.RequirementStatus.satisfied for r in self.results)

    @property
    def missing_count(self) -> int:
        return sum(1 for r in self.results if r.status is not req.RequirementStatus.satisfied)


@dataclass
class SerialCollision:
    """The same USB identity, reported live by more than one device at once.

    Not a bug in this software - it means two physical units share a
    serial number that was supposed to be unique (a known defect in
    cheap USB-Blaster clones, whose EEPROM serial is a factory default
    rather than burned in per unit). `devices` holds every currently
    present Device row that reported it, so a human can resolve the
    ambiguity by unplugging one and watching which row disappears - see
    routers/inventory.py's collision endpoints.
    """

    kind: str
    usb_serial: str
    devices: list[Device]


def find_collisions(db: Session) -> list[SerialCollision]:
    """Live identity collisions still needing a human's attention.

    Excludes ones every occurrence of which is already pinned - once a
    human has told each colliding device which board it is (by shuttle
    and, if needed, port), build_inventory() already resolves it
    correctly, and surfacing it here forever would leave an admin
    unable to tell a real, unresolved collision from one already fixed.
    """
    devices = db.scalars(
        select(Device).where(Device.is_present.is_(True), Device.usb_serial.isnot(None))
    ).all()
    by_identity: dict[tuple[str, str], list[Device]] = {}
    for d in devices:
        by_identity.setdefault((d.kind, d.usb_serial), []).append(d)

    colliding = {
        (kind, serial): ds for (kind, serial), ds in by_identity.items() if len(ds) > 1
    }
    serials = {serial for (_, serial) in colliding}
    pins_by_serial: dict[str, list[Board]] = {}
    if serials:
        for b in db.scalars(select(Board).where(Board.programmer_serial.in_(serials))):
            if b.pinned_shuttle_id is not None:
                pins_by_serial.setdefault(b.programmer_serial, []).append(b)

    def _covered(serial: str, device: Device) -> bool:
        # Mirrors build_inventory()'s own pin match: shuttle must agree,
        # and port only has to agree when a pin bothered to record one -
        # cross-shuttle collisions are fully resolved by shuttle alone.
        return any(
            pin.pinned_shuttle_id == device.shuttle_id
            and (pin.pinned_sysfs_path is None or pin.pinned_sysfs_path == device.sysfs_path)
            for pin in pins_by_serial.get(serial, [])
        )

    return [
        SerialCollision(kind=kind, usb_serial=serial, devices=ds)
        for (kind, serial), ds in colliding.items()
        if not all(_covered(serial, d) for d in ds)
    ]


def _serial_is_live_colliding(db: Session, serial: str) -> bool:
    count = db.scalar(
        select(func.count(Device.id)).where(
            Device.usb_serial == serial, Device.is_present.is_(True)
        )
    )
    return (count or 0) > 1


def shuttle_status_is_offline(db: Session, shuttle: Shuttle) -> bool:
    """Has this node gone quiet?

    Thin wrapper over services/inventory.shuttle_status so callers that
    only care about the yes/no do not have to know the vocabulary, and
    so "never reported" counts as offline rather than being a third case
    every caller has to remember to handle.
    """
    from app.services import inventory

    return inventory.shuttle_status(shuttle) != "online"


def build_inventory(db: Session, shuttle: Shuttle) -> ShuttleInventory:
    devices = list(
        db.scalars(
            select(Device).where(
                Device.shuttle_id == shuttle.id, Device.is_present.is_(True)
            )
        )
    )
    device_by_serial = {d.usb_serial: d for d in devices if d.usb_serial}
    serials = set(device_by_serial)

    boards: list[Board] = []
    if serials:
        for board in db.scalars(select(Board).where(Board.programmer_serial.in_(serials))):
            if board.pinned_shuttle_id is not None:
                # Pinned: trust only the exact shuttle (and port, if that
                # was needed to separate two colliding units on the same
                # shuttle) a human confirmed - never wherever else the
                # same serial happens to show up.
                if board.pinned_shuttle_id != shuttle.id:
                    continue
                if board.pinned_sysfs_path:
                    device = device_by_serial.get(board.programmer_serial)
                    if device is None or device.sysfs_path != board.pinned_sysfs_path:
                        continue
            elif _serial_is_live_colliding(db, board.programmer_serial):
                # Unresolved collision: more than one live device claims
                # this serial right now, and nothing has pinned this
                # board to a specific one yet. Reporting it "attached"
                # here would just be a guess dressed up as a fact -
                # refuse to resolve it until a human breaks the tie (see
                # find_collisions / the pin endpoint).
                continue
            boards.append(board)

    return ShuttleInventory(shuttle=shuttle, devices=devices, boards=boards)


def evaluate(template: LabTemplate, inventory: ShuttleInventory) -> GapReport:
    """Check one template against one shuttle.

    Polymorphism does the work: this loop does not grow when a new
    requirement type is introduced.
    """
    parsed = req.parse(template.requirements or [])

    # Resolve which board this template is about before checking
    # anything, so per-board requirements know what they are asking
    # about. A template that names no fpga family is not about a
    # particular board, and subject_board stays None.
    subject = None
    family = None
    for requirement in parsed:
        if isinstance(requirement, req.FpgaRequirement):
            family = requirement.family
            subject = inventory.find_board(family=family)
            break
    scoped = replace(inventory, subject_board=subject, subject_family=family)

    return GapReport(
        shuttle_id=inventory.shuttle.id,
        shuttle_name=inventory.shuttle.name,
        template_id=template.id,
        template_name=template.name,
        results=[requirement.check(scoped) for requirement in parsed],
        board_id=subject.id if subject else None,
        family=family.value if family else None,
    )


def evaluate_across_fleet(db: Session, template: LabTemplate) -> list[GapReport]:
    """Where can this lab run, and what is stopping it there?

    Only asked of shuttles that actually hold a board of the family this
    template names. A shuttle with no such board is not a configuration
    gap anyone here can close - there is no admin action that attaches a
    board that does not exist - so evaluating it would only report the
    same "no board of this family" finding on every shuttle in the
    fleet, for every template defined, whether or not it was ever meant
    to run anywhere yet. Creating a template describes a possible lab;
    it does not commit any shuttle to providing one, and the fleet-wide
    view should only ever surface gaps a shuttle admin can actually act
    on. A template naming no family at all is a whole-shuttle question
    and is still asked everywhere.
    """
    parsed = req.parse(template.requirements or [])
    family = next((r.family for r in parsed if isinstance(r, req.FpgaRequirement)), None)

    reports = []
    for shuttle in db.scalars(select(Shuttle).order_by(Shuttle.id)):
        inventory = build_inventory(db, shuttle)
        if family is not None and inventory.find_board(family=family) is None:
            continue
        reports.append(evaluate(template, inventory))
    return reports


def unused_devices(db: Session) -> list[Device]:
    """Hardware no template has a use for - the "spare" side of the report.

    A device counts as used if it backs a registered board that some
    template's requirements can be satisfied by, or if it is a capture
    card or programmer that a template asks for by signature. Anything
    left over is sitting idle, which is worth knowing before someone buys
    another one.
    """
    templates = db.scalars(select(LabTemplate)).all()
    if not templates:
        # With nothing declaring a need, "unused" has no meaning - every
        # device would trivially qualify, and a list of all the hardware
        # under the heading "no lab template asks for it" reads as a
        # fault when the real state is simply that no templates exist
        # yet. Answer nothing rather than answer misleadingly.
        return []

    wanted_families: set[FpgaFamily] = set()
    wanted_signatures: set[str] = set()
    wants_capture = False

    for template in templates:
        for requirement in req.parse(template.requirements or []):
            if isinstance(requirement, req.FpgaRequirement):
                wanted_families.add(requirement.family)
            elif isinstance(requirement, req.ProgrammerRequirement):
                wanted_signatures.add(requirement.signature)
            elif isinstance(requirement, req.VideoCaptureRequirement):
                wants_capture = True

    boards_by_serial = {b.programmer_serial: b for b in db.scalars(select(Board))}
    devices = db.scalars(select(Device).where(Device.is_present.is_(True))).all()

    spare = []
    for device in devices:
        if device.kind == "video_capture" and wants_capture:
            continue
        if device.signature and device.signature in wanted_signatures:
            continue
        board = boards_by_serial.get(device.usb_serial or "")
        if board is not None and board.family in wanted_families:
            continue
        spare.append(device)
    return spare


def unclaimed_devices(db: Session) -> list[Device]:
    """Programmers present on some shuttle that no Board has claimed.

    This is the "new hardware found" queue: a cable nobody has yet said
    what is on the end of. Only programmers, because those are what a
    board is identified by - a stray capture card is not an unregistered
    board.
    """
    claimed = {b.programmer_serial for b in db.scalars(select(Board))}
    devices = db.scalars(
        select(Device).where(Device.is_present.is_(True), Device.kind == "programmer")
    ).all()
    return [d for d in devices if d.usb_serial and d.usb_serial not in claimed]
