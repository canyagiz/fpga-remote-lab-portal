import enum
from datetime import date, datetime, time

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    String,
    Table,
    Text,
    Time,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class UserRole(str, enum.Enum):
    user = "user"
    # Sits between user and admin: sees usage data and statistics, but only
    # for the groups they are assigned to teach (see group_instructors), and
    # can never manage accounts or permissions. Unlike `admin`, which is
    # derived from the email allowlist and re-synced on every login (see
    # services/admin.py), this one is assigned by hand and must survive that
    # sync - sync_user_role treats it as a role to preserve, not overwrite.
    instructor = "instructor"
    admin = "admin"


class LabStatus(str, enum.Enum):
    available = "available"
    occupied = "occupied"


class ReservationStatus(str, enum.Enum):
    pending = "pending"
    active = "active"
    completed = "completed"
    cancelled = "cancelled"
    expired = "expired"


class LabAccessPolicy(str, enum.Enum):
    """Who is allowed to book a board at all.

    Separate from `is_public`, which only decides whether a lab appears in
    the catalogue. Hiding something is not restricting it - a hidden lab is
    still bookable by anyone who knows its id, which is exactly the hole
    routers/labs.py::access_lab already warns about.

    `open` reproduces the behaviour every lab had before this column
    existed and stays the default, so nothing changes for an installation
    that never touches it. `groups` is the deliberate opt-in: from then on
    the board is reachable only through a GroupLabPermission row, and
    membership of a course is what unlocks it.
    """

    open = "open"
    groups = "groups"


class ReservationAccessType(str, enum.Enum):
    # Which experience the same physical board is served in. "demo" is the
    # button-driven walkthrough over pre-built bitstreams; "lab" hands the
    # user the drag-and-drop panel to program their own .sof/.bit. Same
    # board either way, so the mode is a property of the reservation, not
    # two separate catalogue entries - and the two can never run at once
    # because there is only one board behind them.
    demo = "demo"
    lab = "lab"


class ObjectiveMetric(str, enum.Enum):
    """What a completion criterion counts, and where that count comes from.

    Deliberately code-defined rather than free text: every member is bound
    to a specific piece of hardware traffic the observing proxy knows how
    to read (see services/objectives.py::record_action). An admin composes
    criteria out of these - the wording, the target and whether it is
    required are theirs to edit - but inventing a new metric means
    teaching the proxy to derive it first, which is a code change by
    definition.
    """

    # Arty MNIST demo. Counted on the transition of read_leds'
    # result_ready flag from false to true, not on every poll that reports
    # true - the lab page keeps polling the same ready result until the
    # user presses Reset, so counting polls would count one inference many
    # times over.
    inference_completed = "inference_completed"
    # The same transition, but only when the image sent to the board for
    # that run was the user's own drawing (send_current_image's `custom`
    # flag) rather than one of the ten preset MNIST digits.
    inference_custom_drawing = "inference_custom_drawing"
    drawing_created = "drawing_created"
    # Lab mode, any board: an upload the hardware host confirmed it
    # actually programmed. Reuses the signal already recorded on
    # UploadedBitstream.programmed_ok.
    bitstream_programmed_ok = "bitstream_programmed_ok"
    # Cyclone image-processing demo: how many of the three pre-built
    # experiments (invert, sharpen, edge) were programmed at least once.
    experiment_programmed = "experiment_programmed"
    # Cyclone: how many *distinct* images of the carousel were looked at.
    # The hardware's image-navigation replies carry no index, so this is
    # counted from a virtual cursor the proxy keeps (next +1, last -1,
    # home to 0, end to the far end) - which is what stops next/last
    # bouncing between the same two images from satisfying it.
    images_visited = "images_visited"


class TwoFactorType(str, enum.Enum):
    email = "email"


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    # Not unique=True/index=True here - uniqueness is enforced case-
    # insensitively instead (see __table_args__ below), so "Alice" and
    # "alice" can't register as two different accounts. A plain unique
    # column constraint would only catch an exact-case duplicate.
    username: Mapped[str] = mapped_column(String(50))
    email: Mapped[str] = mapped_column(String(100))
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[UserRole] = mapped_column(Enum(UserRole), default=UserRole.user)
    two_factor_enabled: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    # Regenerated on every successful login (see routers/auth.py) and
    # copied into that browser's session cookie. get_current_user compares
    # the two on every request - a second login from another device
    # overwrites this column, which silently invalidates the first
    # device's cookie on its very next request. Single-active-session-
    # per-account, enforced without a separate sessions table.
    active_session_token: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # Set only by POST /auth/guest (see routers/auth.py::start_guest_session).
    # Deliberately NOT a UserRole value: role stays "user" for a guest, so
    # every role-keyed check elsewhere (sync_user_role, the admin/instructor
    # frontend conditionals) is untouched and a guest can never be mistaken
    # for an allowlisted admin. This flag is the one place lab-mode access
    # is actually gated (see routers/reservations.py) - a real registered
    # account is never true here, even if named "guest_..." by coincidence.
    is_guest: Mapped[bool] = mapped_column(default=False)

    reservations: Mapped[list["Reservation"]] = relationship(back_populates="user")
    # passive_deletes=True: user_profiles.user_id already has ON DELETE
    # CASCADE at the DB level - without this, SQLAlchemy's ORM doesn't
    # trust that and instead tries to UPDATE the child's FK to NULL
    # before deleting the user, which fails outright since that column
    # is NOT NULL (this actually happened deleting a real account with a
    # filled-in profile). This tells the ORM to just issue the DELETE and
    # let Postgres cascade it, matching what the FK already promises.
    profile: Mapped["UserProfile | None"] = relationship(
        back_populates="user", uselist=False, passive_deletes=True
    )

    __table_args__ = (
        Index("ix_users_username_lower", func.lower(username), unique=True),
        Index("ix_users_email_lower", func.lower(email), unique=True),
    )


class UserProfile(Base):
    __tablename__ = "user_profiles"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True)
    full_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    school: Mapped[str | None] = mapped_column(String(150), nullable=True)
    department: Mapped[str | None] = mapped_column(String(150), nullable=True)
    date_of_birth: Mapped[date | None] = mapped_column(Date, nullable=True)
    bio: Mapped[str | None] = mapped_column(Text, nullable=True)
    # {"linkedin": "https://...", "github": "https://...", ...} - a fixed
    # small set of platforms rendered as named fields on the frontend, not
    # an open-ended list, to keep the profile form simple.
    social_links: Mapped[dict[str, str] | None] = mapped_column(JSON, nullable=True)
    # Master switch: when False, GET /api/profile/{username} (the public
    # view reachable from the Calendar) shows nothing at all, regardless
    # of hidden_fields below - a private profile isn't "everything hidden
    # field-by-field", it's a separate, higher-level gate. Defaults True
    # so existing filled-in profiles don't silently vanish from view the
    # moment this ships.
    is_public: Mapped[bool] = mapped_column(Boolean, default=True)
    # Field-level opt-outs that only take effect while is_public is True -
    # e.g. ["date_of_birth", "bio", "social:github"]. Turning is_public off and back
    # on must NOT reset this list - it's the person's own standing
    # preference, not something the master switch is allowed to touch.
    hidden_fields: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)

    user: Mapped["User"] = relationship(back_populates="profile")


class Lab(Base):
    __tablename__ = "labs"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[LabStatus] = mapped_column(Enum(LabStatus), default=LabStatus.available)
    image_url: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Direct CT300 hardware endpoint (host:port). Only ever handed to a
    # client that holds an active reservation for this lab - see
    # routers/labs.py::access_lab.
    backend_url: Mapped[str | None] = mapped_column(String(255), nullable=True)
    keywords: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    features: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    is_public: Mapped[bool] = mapped_column(Boolean, default=False)
    # Whether membership of a course is required to use this board at all -
    # see LabAccessPolicy and services/lab_access.py. server_default pins
    # every existing row to "open" at migration time rather than leaving
    # the answer to whichever process happens to write the row next, so a
    # deployment that upgrades mid-term does not lock its students out.
    access_policy: Mapped[LabAccessPolicy] = mapped_column(
        Enum(LabAccessPolicy), default=LabAccessPolicy.open, server_default="open"
    )
    # Self-hosted prerequisite/orientation reading (frontend/public/guides/) -
    # not a link to an external site. None means this lab has no guide yet.
    guide_url: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Per-lab override of the global demo/lab session length (see
    # app/config.py's settings.demo_session_duration_seconds /
    # lab_session_duration_seconds). NULL means "use the global default" -
    # see services/availability.py::session_length_for - not "0 seconds",
    # so a lab admins have never touched keeps tracking a future change to
    # the global default instead of freezing at whatever it happened to
    # be when this column was added.
    demo_session_duration_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    lab_session_duration_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)

    reservations: Mapped[list["Reservation"]] = relationship(back_populates="lab")


class Reservation(Base):
    __tablename__ = "reservations"

    id: Mapped[int] = mapped_column(primary_key=True)
    # No ondelete=CASCADE here on purpose: reservation history is an audit
    # trail of lab usage, so deleting a user with past reservations should
    # fail loudly (see routers/admin.py::delete_member) rather than silently
    # erasing that history.
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    lab_id: Mapped[int] = mapped_column(ForeignKey("labs.id"))
    reservation_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    reservation_time: Mapped[time | None] = mapped_column(Time, nullable=True)
    status: Mapped[ReservationStatus] = mapped_column(
        Enum(ReservationStatus), default=ReservationStatus.pending
    )
    # Demo (pre-built bitstreams, button-driven) vs Lab (user uploads and
    # programs their own bitstream). Chosen when the reservation is made
    # and honoured when it is accessed - the same board serves either, so
    # this rides on the reservation rather than duplicating the catalogue.
    access_type: Mapped[ReservationAccessType] = mapped_column(
        Enum(ReservationAccessType),
        default=ReservationAccessType.demo,
        server_default="demo",
    )
    queue_position: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    usage_start_time: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    usage_end_time: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Cached WebLab session URL from the hardware container (see
    # routers/labs.py::access_lab). Set once, on the first successful
    # access for this reservation, and reused after that - without this,
    # every call to /access (every tab, every click, every page refresh)
    # would start a brand-new independent session on the same physical
    # board, letting several tabs control the same hardware at once.
    weblab_session_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    # Set at booking time (either reserved for later or access-now'd) and
    # read back by routers/labs.py::access_lab. Not a new access_type: a
    # video-experiment session is booked/queued/quota'd/calendared exactly
    # like a plain "lab" one (access_type stays "lab") - this only records
    # which overlay page CT300 should render once the session opens, so a
    # reservation made from the Access Video Experiment button still opens
    # the video page later, however it ends up being opened (promoted from
    # the queue, resumed from "My reservations", a page reload...) without
    # the caller having to remember and re-pass it every time.
    requested_view: Mapped[str | None] = mapped_column(String(20), nullable=True)
    # Separate from usage_start_time on purpose: usage_start_time marks
    # when the reservation itself was promoted to active (used for the
    # board's occupied window, the calendar, and the "demoed" stat - see
    # services/availability.py and routers/stats.py), which must stay put
    # the instant a board is claimed. hardware_started_at instead marks
    # when start_weblab_session actually succeeded, and is what the
    # session countdown shown to the user (session_ends_at) is computed
    # from - so a deployment-health failure (a detached capture card, an
    # offline shuttle - see services/deployments.py) or a CT300-side
    # failure never counts against the user's session length before
    # they've even gotten in. Left null while stuck retrying; set once,
    # the first time access_lab's hardware call succeeds.
    hardware_started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Where the session was actually opened from, captured once when the
    # user first clicks Access (see routers/labs.py::access_lab) - not at
    # booking time, since a slot reserved on a laptop is routinely used
    # from somewhere else hours later. Null on reservations that expired or
    # were cancelled before anyone got in, which is exactly the
    # "never used" signal the admin usage log shows.
    origin_ip: Mapped[str | None] = mapped_column(String(45), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(500), nullable=True)
    # Running tally of what the user actually did with the board, keyed by
    # ObjectiveMetric value, plus the small amount of bookkeeping needed to
    # derive those tallies from a stream of hardware requests (the last
    # read_leds ready flag, whether the image now loaded is a custom
    # drawing, the virtual image cursor). Kept denormalised here, next to
    # the reservation, so rendering progress is one row read rather than a
    # scan of the event log - reservation_events stays the raw record.
    objectives_state: Mapped[dict] = mapped_column(JSON, default=dict, server_default="{}")
    # Stamped once, the first moment every *required* criterion for this
    # lab and mode is satisfied, and never cleared afterwards. Separate
    # from status on purpose: status answers "is this booking still
    # holding the board", this answers "did the student do the work" -
    # conflating them would have made every queue, sweep and calendar
    # decision depend on coursework.
    objectives_completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    user: Mapped["User"] = relationship(back_populates="reservations")
    lab: Mapped["Lab"] = relationship(back_populates="reservations")


class TwoFactorCode(Base):
    __tablename__ = "two_factor_codes"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    code: Mapped[str] = mapped_column(String(6))
    type: Mapped[TwoFactorType] = mapped_column(Enum(TwoFactorType), default=TwoFactorType.email)
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    used: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class RegistrationAttempt(Base):
    __tablename__ = "registration_attempts"

    id: Mapped[int] = mapped_column(primary_key=True)
    ip_address: Mapped[str] = mapped_column(String(45))
    attempt_time: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class LoginAttempt(Base):
    """One row per FAILED login attempt (unknown identifier or wrong
    password), keyed by source IP - see routers/auth.py::login. A
    successful login never writes a row here, so normal use (including a
    single mistyped password) never counts against the window - only a
    string of wrong guesses from the same IP does.
    """

    __tablename__ = "login_attempts"

    id: Mapped[int] = mapped_column(primary_key=True)
    ip_address: Mapped[str] = mapped_column(String(45))
    attempt_time: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class GuestSessionAttempt(Base):
    """One row per POST /auth/guest, keyed by source IP.

    Same sliding-window shape as RegistrationAttempt, kept as its own table
    rather than reusing that one: a guest session creates a real (if
    throwaway) account with no password or captcha to slow it down, so it
    is the single cheapest way to mint accounts on this server and needs
    its own, tighter limit rather than sharing a budget with registration.
    """

    __tablename__ = "guest_session_attempts"

    id: Mapped[int] = mapped_column(primary_key=True)
    ip_address: Mapped[str] = mapped_column(String(45))
    attempt_time: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class LoginEvent(Base):
    """One row per successful sign-in (plain login or the 2FA verify step).

    Powers the Dashboard's daily-login-frequency chart - nothing else
    reads it. CASCADE (unlike reservations) because login history is
    activity telemetry, not an audit trail worth blocking user deletion.
    """

    __tablename__ = "login_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class ShuttleRole(str, enum.Enum):
    master = "master"
    worker = "worker"


class Shuttle(Base):
    """One physical machine running an inventory agent.

    Created by an admin (enrolment), never by an agent announcing
    itself - a machine that merely sends a request must not become part
    of the fleet. The agent authenticates with a token issued at that
    moment; only its hash is kept here.
    """

    __tablename__ = "shuttles"

    id: Mapped[int] = mapped_column(primary_key=True)
    # Admin-chosen label, stable regardless of what the machine calls
    # itself. Reporting is keyed off the token, never off this.
    name: Mapped[str] = mapped_column(String(100))
    # Self-reported by the agent, kept for diagnostics only. Deliberately
    # not trusted for identity: an agent could claim any hostname.
    hostname: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Where this machine's lab containers are actually reached, e.g.
    # "10.30.70.23". Set by an admin at enrolment and NEVER taken from a
    # report: student browsers are redirected to a URL built from this,
    # so an agent able to set its own address could point users at a host
    # of its choosing. `hostname` above is for humans; this is the only
    # field allowed to influence where traffic goes.
    address: Mapped[str | None] = mapped_column(String(255), nullable=True)
    role: Mapped[ShuttleRole] = mapped_column(Enum(ShuttleRole), default=ShuttleRole.worker)
    # SHA-256 of the token secret. Not bcrypt: the secret is 256 bits of
    # CSPRNG output, so there is no dictionary to slow an attacker down,
    # and this is verified on every report from every shuttle - paying
    # bcrypt's deliberate cost here would buy nothing.
    token_hash: Mapped[str] = mapped_column(String(64))
    agent_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # Absence of this is what marks a node offline; see
    # services/inventory.py::shuttle_status.
    last_report_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # The source address the last report actually arrived from - observed
    # from the connection, never taken from the report body, so it cannot
    # be spoofed by an agent the way `hostname` can. `address` above says
    # where this machine's LAB containers are; the agent usually runs in a
    # different container with a different address, and this is the only
    # place that one is known. services/diagnostics.py probes it to tell
    # "the agent's container is down" apart from "the agent process died",
    # which is otherwise indistinguishable from silence alone. Diagnostic
    # only: nothing routes student traffic here.
    last_report_ip: Mapped[str | None] = mapped_column(String(45), nullable=True)
    enrolled_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    devices: Mapped[list["Device"]] = relationship(
        back_populates="shuttle", cascade="all, delete-orphan", passive_deletes=True
    )

    __table_args__ = (Index("ix_shuttles_name_lower", func.lower(name), unique=True),)


class Device(Base):
    """A piece of hardware an agent reported seeing on its shuttle.

    Every column here is owned by the scanner and overwritten on each
    report - nothing a human types belongs in this table. The human's
    interpretation ("this is EduPow CV #3") is a separate concern and
    binds to `usb_serial`, which is why the serial matters more than the
    row id or the port path.
    """

    __tablename__ = "devices"

    id: Mapped[int] = mapped_column(primary_key=True)
    shuttle_id: Mapped[int] = mapped_column(ForeignKey("shuttles.id", ondelete="CASCADE"))
    # Free-form rather than an Enum on purpose: the vocabulary belongs to
    # the agent, and agents are allowed to run ahead of the master (see
    # the versioning note in docs/agent-protocol.md). An unknown kind
    # must round-trip and be visible, not be rejected at the door.
    kind: Mapped[str] = mapped_column(String(32))
    usb_vendor_id: Mapped[str] = mapped_column(String(8))
    usb_product_id: Mapped[str] = mapped_column(String(8))
    # The stable identity when present. Devices without one can only be
    # tracked by port path, which breaks on replug - surfaced to admins
    # rather than silently tolerated.
    usb_serial: Mapped[str | None] = mapped_column(String(128), nullable=True)
    product: Mapped[str | None] = mapped_column(String(255), nullable=True)
    manufacturer: Mapped[str | None] = mapped_column(String(255), nullable=True)
    sysfs_path: Mapped[str] = mapped_column(String(64))
    signature: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # Full JTAG chain as last probed, e.g.
    # [{"idcode": "0x3727093", "name": "xc7z020", "kind": "zynq"}].
    # A list because a chain really can hold several parts - a Zynq puts
    # its ARM core alongside the fabric. Null means never probed, which
    # is the normal state: probing is active and takes the chain lock.
    jtag_chain: Mapped[list[dict] | None] = mapped_column(JSON, nullable=True)
    # Only meaningful for capture devices. None = could not determine,
    # which is deliberately distinct from False (positively no signal) -
    # only one of those is a fault worth hiding a lab for.
    has_video_signal: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    # False once a report no longer mentions it. Rows are kept rather
    # than deleted so that "this board was here yesterday" stays
    # answerable after someone unplugs it.
    is_present: Mapped[bool] = mapped_column(Boolean, default=True)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    shuttle: Mapped["Shuttle"] = relationship(back_populates="devices")

    __table_args__ = (
        Index("ix_devices_shuttle_serial", "shuttle_id", "usb_serial"),
        Index("ix_devices_shuttle_path", "shuttle_id", "sysfs_path"),
    )


class ShuttleUpdateStatus(str, enum.Enum):
    pending = "pending"
    running = "running"
    succeeded = "succeeded"
    failed = "failed"


class ShuttleRepoStatus(Base):
    """How far one shuttle's checkout of one named repo is from GitHub.

    Upserted wholesale on every agent report - there is nothing here
    worth keeping history of, only "what is true right now", so this is
    a cache of the agent's last check rather than a log. See
    services/fleet_updates.py.
    """

    __tablename__ = "shuttle_repo_statuses"

    id: Mapped[int] = mapped_column(primary_key=True)
    shuttle_id: Mapped[int] = mapped_column(ForeignKey("shuttles.id", ondelete="CASCADE"))
    # Matches the agent's own [repo:<name>] section name (e.g. "hardware",
    # "agent") - free-form, not an Enum, for the same reason Device.kind
    # is: the vocabulary belongs to the agent, which is allowed to define
    # repos the master has never heard of.
    name: Mapped[str] = mapped_column(String(64))
    current_commit: Mapped[str | None] = mapped_column(String(64), nullable=True)
    remote_commit: Mapped[str | None] = mapped_column(String(64), nullable=True)
    commits_behind: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Set when the agent's own check failed (SSH unreachable, git error) -
    # kept distinct from commits_behind=None ("never checked"), so the
    # Fleet page can tell a stale-but-known state apart from an active
    # fault worth an admin's attention.
    error: Mapped[str | None] = mapped_column(String(500), nullable=True)
    checked_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    shuttle: Mapped["Shuttle"] = relationship()

    __table_args__ = (UniqueConstraint("shuttle_id", "name", name="uq_shuttle_repo_status"),)


class ShuttleUpdateCommand(Base):
    """One "pull and apply" instruction an admin queued for a shuttle.

    The master never connects to a shuttle - every shuttle only ever
    connects out to report (see routers/inventory.py). This row is how an
    admin's click reaches the agent anyway: it rides inside the response
    to that shuttle's own next report as long as status is still
    'pending' (see services/fleet_updates.py::pending_commands_for), and
    the agent's OWN later report carries the result back, which is what
    moves this row to 'succeeded'/'failed'.
    """

    __tablename__ = "shuttle_update_commands"

    id: Mapped[int] = mapped_column(primary_key=True)
    shuttle_id: Mapped[int] = mapped_column(ForeignKey("shuttles.id", ondelete="CASCADE"), index=True)
    repo_name: Mapped[str] = mapped_column(String(64))
    status: Mapped[ShuttleUpdateStatus] = mapped_column(
        Enum(ShuttleUpdateStatus), default=ShuttleUpdateStatus.pending
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    # Set the moment this command is handed to the agent in a report
    # response - not when the admin clicked, and not when the agent
    # actually finishes - so "running" can be timed out and treated as
    # stalled if no result ever follows (see fleet_updates.py).
    sent_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    output_tail: Mapped[str | None] = mapped_column(Text, nullable=True)

    shuttle: Mapped["Shuttle"] = relationship()
    created_by: Mapped["User | None"] = relationship()


class FpgaFamily(str, enum.Enum):
    cyclone_iv = "cyclone_iv"
    cyclone_v = "cyclone_v"
    cyclone_10 = "cyclone_10"
    zynq_7020 = "zynq_7020"


class Board(Base):
    """A physical board as a human knows it.

    The bridge between an anonymous USB serial and "the EduPow board in
    room 3". Written once by an admin and rarely touched again - which is
    exactly why it is a separate table from Device, whose every column is
    overwritten on each scan.

    NOT tied to a shuttle by default. A board is wherever its programmer
    currently is; binding it to a machine would mean moving a cable
    required editing the record, which is the manual bookkeeping this
    system exists to remove. The shuttle is derived at query time by
    finding which one currently reports `programmer_serial`.

    That assumption breaks when two physical programmers share a
    serial - common on cheap USB-Blaster clones, whose EEPROM serial is
    a non-unique factory default rather than something burned in per
    unit. When that happens, `programmer_serial` alone can no longer say
    which shuttle (or which of two ports on the same shuttle) a board
    is really on, and `pinned_shuttle_id`/`pinned_sysfs_path` exist to
    record the one piece of information a serial number cannot provide:
    a human, watching the device disappear when it was unplugged,
    deciding which physical unit this row is. Left null (the common,
    uncontested case), resolution works exactly as before.

    A human step here is unavoidable, not a shortcut: an IDCODE
    identifies silicon, not a board. The USB-Blaster in this lab reads
    0x020F30DD, which Quartus resolves to "10CL025(Y|Z)/EP3C25/EP4CE22" -
    one code, three families. Discovery genuinely cannot conclude which
    board this is.
    """

    __tablename__ = "boards"

    id: Mapped[int] = mapped_column(primary_key=True)
    label: Mapped[str] = mapped_column(String(100))
    family: Mapped[FpgaFamily] = mapped_column(Enum(FpgaFamily))
    # What a JTAG probe should report. Optional, because probing is
    # disruptive and may never have run. When set, a mismatch means the
    # hardware behind this cable changed - which raises a question for a
    # human rather than triggering an automatic decision.
    expected_idcode: Mapped[str | None] = mapped_column(String(32), nullable=True)

    # The identity link. Matches Device.usb_serial, not a device row id:
    # device rows are transient (a replug can create a new one) while a
    # serial is burned into the hardware.
    programmer_serial: Mapped[str] = mapped_column(String(128))
    video_capture_serial: Mapped[str | None] = mapped_column(String(128), nullable=True)
    # Where the Raspberry Pi driving this board's switches listens, e.g.
    # "10.30.70.50:20000". Recorded, not yet probed - see
    # services/requirements.py::GpioRequirement.
    gpio_endpoint: Mapped[str | None] = mapped_column(String(128), nullable=True)

    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    registered_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    # Set only to resolve a serial collision (see class docstring): which
    # shuttle a human confirmed this specific programmer is on, by
    # watching it vanish from that shuttle's live device list when
    # unplugged. Null for the ordinary case of a genuinely unique serial,
    # where auto-resolution by serial alone is trusted.
    pinned_shuttle_id: Mapped[int | None] = mapped_column(
        ForeignKey("shuttles.id", ondelete="SET NULL"), nullable=True
    )
    # Which physical USB port on that shuttle, from Device.sysfs_path -
    # only needed when two colliding units sit on the SAME shuttle, where
    # the shuttle alone cannot tell them apart either.
    pinned_sysfs_path: Mapped[str | None] = mapped_column(String(255), nullable=True)

    __table_args__ = (
        # One board per (programmer, pin). Unpinned boards (the common
        # case) still collide on programmer_serial alone here - Postgres
        # treats NULL as distinct from NULL, so this index cannot catch
        # that on its own; register_board() enforces it there instead,
        # with an explicit exception for boards going through collision
        # resolution (which always set a pin, and are exactly the case
        # this index exists to allow).
        Index(
            "ix_boards_programmer_serial_pin",
            "programmer_serial",
            "pinned_shuttle_id",
            "pinned_sysfs_path",
            unique=True,
        ),
        Index("ix_boards_label_lower", func.lower(label), unique=True),
    )


class LabTemplate(Base):
    """What a lab NEEDS - never what it currently has.

    The requirements list is stored as JSON and parsed into typed
    objects by a pydantic discriminated union (see
    services/requirements.py). That choice keeps adding a new kind of
    hardware to a one-class change with no migration, and matches how
    the rest of this schema already stores structured values
    (Lab.keywords, UserProfile.social_links).
    """

    __tablename__ = "lab_templates"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    # e.g. [{"type": "fpga", "family": "cyclone_iv"},
    #       {"type": "video_capture", "require_signal": true}]
    requirements: Mapped[list[dict]] = mapped_column(JSON, default=list)
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    __table_args__ = (Index("ix_lab_templates_name_lower", func.lower(name), unique=True),)


class LabDeployment(Base):
    """Binds a catalogue entry to the physical board that serves it.

    Deliberately additive. A Lab with no deployment behaves exactly as it
    always has - its static backend_url is used and it is listed on the
    same rules as before - so shipping this changes nothing until an
    admin creates a deployment for a lab. That is what makes it safe to
    put in front of a running teaching lab.

    Once a deployment exists it takes over two things:
      * the address students are sent to, resolved from wherever the
        board currently is rather than a line in labs.yaml
      * whether the lab is offered at all, from the template's own
        requirements being met right now
    """

    __tablename__ = "lab_deployments"

    id: Mapped[int] = mapped_column(primary_key=True)
    # The student-facing catalogue entry this serves.
    lab_id: Mapped[int] = mapped_column(ForeignKey("labs.id", ondelete="CASCADE"), unique=True)
    # What it needs, checked against the shuttle holding the board.
    template_id: Mapped[int] = mapped_column(ForeignKey("lab_templates.id", ondelete="RESTRICT"))
    # Which physical board. No shuttle column: the board is wherever its
    # programmer serial is currently reported, so the shuttle is derived
    # and moving hardware needs no edit here.
    board_id: Mapped[int] = mapped_column(ForeignKey("boards.id", ondelete="RESTRICT"))
    # Port of the lab container on whichever shuttle holds the board.
    # A property of how shuttles are provisioned, not of the board, so it
    # travels with the deployment: moving a board to another machine
    # keeps the port and changes only the host. That assumes shuttles are
    # provisioned alike, which is true here and is why the fleet setup is
    # a documented checklist rather than ad-hoc.
    port: Mapped[int] = mapped_column(Integer)
    # Lets an admin take a lab out of service without deleting the
    # binding or touching the catalogue entry.
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    # The last time a student's browser actually tried to open a session
    # on this deployment's hardware and failed to, and why - distinct
    # from `available` above, which only reflects the periodic fleet
    # health check (hardware present, signal present). Present-and-
    # signalling hardware can still fail to initialize a real session,
    # and that failure is otherwise invisible anywhere in the fleet view
    # until a student reports it. Cleared the next time a session opens
    # successfully, so a stale failure does not linger after whatever
    # caused it is fixed.
    last_access_error: Mapped[str | None] = mapped_column(String, nullable=True)
    last_access_error_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    lab: Mapped["Lab"] = relationship()
    template: Mapped["LabTemplate"] = relationship()
    board: Mapped["Board"] = relationship()


class AdminEmail(Base):
    """An email granted admin rights at runtime by an existing admin.

    The full admin set is this table UNION settings.admin_emails (the
    immutable root admins in config, which are never stored here). An
    entry may point at a not-yet-registered address: when that person
    registers or logs in, services/admin.py::sync_user_role promotes
    them automatically. Removing a row here revokes the grant (and demotes
    the matching user, if any) - but the config root admins can't be
    revoked, so the panel can never lock itself out.
    """

    __tablename__ = "admin_emails"

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(100))
    # Who granted it (null for anything seeded/system-added). SET NULL so
    # deleting the granting admin doesn't erase the grant record.
    added_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    __table_args__ = (
        # Case-insensitive uniqueness, same pattern as users.email - one
        # grant per address regardless of how it was typed.
        Index("ix_admin_emails_email_lower", func.lower(email), unique=True),
    )


# Membership and teaching assignment are two separate links between the
# same pair of tables on purpose: an instructor who is also enrolled in a
# course would otherwise be indistinguishable from a student in it.
user_groups = Table(
    "user_groups",
    Base.metadata,
    Column("user_id", ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
    Column("group_id", ForeignKey("groups.id", ondelete="CASCADE"), primary_key=True),
)

group_instructors = Table(
    "group_instructors",
    Base.metadata,
    Column("user_id", ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
    Column("group_id", ForeignKey("groups.id", ondelete="CASCADE"), primary_key=True),
)


class Group(Base):
    """A cohort - in practice a course, or a term of one.

    Hierarchical (parent_id) because that is how the teaching actually
    nests: one long-lived "FPGA Vision Lab" umbrella with a child per
    course and term under it. A quota granted on the parent applies to
    every descendant (see services/quota.py), so the common case - "every
    course gets 4 minutes on the Cyclone V" - is one row rather than one
    per term.
    """

    __tablename__ = "groups"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(150))
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    # SET NULL rather than CASCADE: deleting an umbrella group must not
    # silently take a term's worth of enrolments down with it. The children
    # resurface as top-level groups instead, where they are visible and can
    # be re-parented or deleted deliberately.
    parent_id: Mapped[int | None] = mapped_column(
        ForeignKey("groups.id", ondelete="SET NULL"), nullable=True
    )
    # Whether this group appears in the "ask to join" list every logged-in
    # user can browse (see routers/group_requests.py). Off by default and
    # deliberately opt-in: most groups here are administrative rather than
    # advertised, and a list of every cohort on the installation is not
    # something a fresh account should be handed. Turning it on says "it
    # is fine for strangers to know this course exists and to ask" - it
    # never lets anyone in by itself, since an instructor still approves.
    is_open_for_requests: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false"
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    parent: Mapped["Group | None"] = relationship(
        back_populates="children", remote_side=[id]
    )
    children: Mapped[list["Group"]] = relationship(back_populates="parent")
    members: Mapped[list["User"]] = relationship(secondary=user_groups)
    instructors: Mapped[list["User"]] = relationship(secondary=group_instructors)

    __table_args__ = (
        Index("ix_groups_name_lower", func.lower(name), unique=True),
    )


class JoinRequestStatus(str, enum.Enum):
    pending = "pending"
    approved = "approved"
    rejected = "rejected"


class GroupJoinRequest(Base):
    """Someone asking to be let into a group, and the answer.

    The mirror image of Invitation: that one is the staff reaching out and
    enrolling whoever opens the link, this is the student reaching in and
    waiting to be let through. Both exist because neither covers the other
    case - a link works when you know who to send it to before term
    starts, and does nothing for the student who arrives late, finds the
    board they need is restricted, and has no one to ask.

    The row survives its decision rather than being deleted, so "did I
    already apply, and what happened" has an answer for both sides. A
    rejected applicant may apply again - the same row returns to pending,
    which is what the unique constraint is for: without it a refusal could
    be answered by a hundred fresh rows.
    """

    __tablename__ = "group_join_requests"

    id: Mapped[int] = mapped_column(primary_key=True)
    group_id: Mapped[int] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    status: Mapped[JoinRequestStatus] = mapped_column(
        Enum(JoinRequestStatus), default=JoinRequestStatus.pending, index=True
    )
    # The applicant's own words - "I'm on Prof X's course but registered
    # late". Optional, because requiring a justification to ask a question
    # mostly produces empty ceremony, but it is the single most useful
    # thing an approver has when the username tells them nothing.
    message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # SET NULL, not CASCADE: who decided is worth keeping as long as we
    # can, but a decision must not vanish because the instructor who made
    # it later left and had their account removed.
    decided_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    decision_note: Mapped[str | None] = mapped_column(Text, nullable=True)

    group: Mapped["Group"] = relationship()
    user: Mapped["User"] = relationship(foreign_keys=[user_id])
    decided_by: Mapped["User | None"] = relationship(foreign_keys=[decided_by_user_id])

    __table_args__ = (
        UniqueConstraint("group_id", "user_id", name="uq_group_join_request"),
    )


class Invitation(Base):
    """A shareable link that enrols whoever opens it into one group.

    The alternative - an admin creating 200 accounts by hand each term, or
    handing out a shared password - is what this replaces. The link is the
    credential, so it is deliberately limited on three independent axes
    (expiry, use count, and an on/off switch): a link posted in a lecture
    slide deck outlives the lecture, and there has to be a way to cut it
    off without deleting the group it points at.
    """

    __tablename__ = "invitations"

    id: Mapped[int] = mapped_column(primary_key=True)
    token: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    group_id: Mapped[int] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    # Null means "no expiry" / "unlimited" respectively, rather than
    # encoding forever as a sentinel date or a huge number.
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    max_uses: Mapped[int | None] = mapped_column(Integer, nullable=True)
    uses_count: Mapped[int] = mapped_column(Integer, default=0)
    # False turns the link into "existing accounts may join this group, but
    # it cannot be used to create a new account" - the setting you want once
    # a course has started and you are only adding stragglers who already
    # have logins.
    allow_register: Mapped[bool] = mapped_column(Boolean, default=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)

    group: Mapped["Group"] = relationship()


class InvitationRedemption(Base):
    """One row per account that actually came in through an invitation.

    Kept separately from invitations.uses_count (which is only a counter)
    so an admin can answer "who joined via this link", and so a repeat
    click by the same person cannot inflate the count.
    """

    __tablename__ = "invitation_redemptions"

    id: Mapped[int] = mapped_column(primary_key=True)
    invitation_id: Mapped[int] = mapped_column(
        ForeignKey("invitations.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    redeemed_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    user: Mapped["User"] = relationship()

    __table_args__ = (
        UniqueConstraint("invitation_id", "user_id", name="uq_invitation_redemption"),
    )


class UploadedBitstream(Base):
    """A bitstream a user pushed to a board in lab mode, archived.

    Before this, an upload overwrote the previous one at a fixed path on
    the hardware host and nothing recorded who sent what - so a session's
    contents were gone the moment the next user uploaded, and an FPGA's
    configuration RAM is volatile anyway (power cycle and the design is
    gone). The sha256 is what makes the copy-detection report possible at
    all: two students submitting byte-identical files collide here even
    though nothing else about their sessions matches.
    """

    __tablename__ = "uploaded_bitstreams"

    id: Mapped[int] = mapped_column(primary_key=True)
    # CASCADE, unlike reservations->users: a bitstream is an artefact *of*
    # a session, so it has no meaning once that session row is gone. The
    # file on disk is cleaned up by the same code path that deletes the
    # row (see services/bitstreams.py) - Postgres cannot unlink files.
    reservation_id: Mapped[int] = mapped_column(
        ForeignKey("reservations.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    lab_id: Mapped[int] = mapped_column(ForeignKey("labs.id", ondelete="CASCADE"))
    filename: Mapped[str] = mapped_column(String(255))
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    size_bytes: Mapped[int] = mapped_column(Integer)
    # Null when the bytes could not be written to the archive directory
    # (disk full, permissions). The row is still recorded in that case:
    # knowing *that* an upload happened, and its hash, still answers the
    # copy-detection and audit questions even without the file itself.
    stored_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    # Whether the hardware host reported a successful programming run for
    # this file. A rejected upload (bad file, JTAG chain down) is still
    # worth keeping - it is usually the evidence for the support question
    # that follows.
    programmed_ok: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    uploaded_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    user: Mapped["User"] = relationship()
    lab: Mapped["Lab"] = relationship()
    reservation: Mapped["Reservation"] = relationship()


class LabObjective(Base):
    """One completion criterion for one board in one mode.

    Exists because "completed" used to mean only that a booking closed
    cleanly - a session where the user clicked Access and left one second
    later was indistinguishable from one where they worked through the
    whole experiment. A criterion turns the thing being taught into
    something the portal can observe: not "was the board held", but "were
    five inferences actually run, two of them on a digit the student drew
    themselves".

    Rows are per (lab, access_type) because the same physical board asks
    for entirely different work in Demo and Lab mode. A lab with no rows
    here behaves exactly as it did before this table existed: no panel, no
    warning, nothing recorded.
    """

    __tablename__ = "lab_objectives"

    id: Mapped[int] = mapped_column(primary_key=True)
    lab_id: Mapped[int] = mapped_column(ForeignKey("labs.id", ondelete="CASCADE"), index=True)
    access_type: Mapped[ReservationAccessType] = mapped_column(
        Enum(ReservationAccessType), default=ReservationAccessType.demo
    )
    # Stable identifier used by the progress payload and the widget; the
    # label is what the student reads and can be reworded freely without
    # orphaning anything that refers to the criterion.
    key: Mapped[str] = mapped_column(String(50))
    label: Mapped[str] = mapped_column(String(200))
    metric: Mapped[ObjectiveMetric] = mapped_column(Enum(ObjectiveMetric))
    target: Mapped[int] = mapped_column(Integer, default=1)
    order_index: Mapped[int] = mapped_column(Integer, default=0)
    # False makes a criterion advisory: it is shown and counted, but an
    # unmet one neither blocks the "you have unfinished work" prompt nor
    # keeps the session from being recorded as complete. Useful for the
    # stretch goal you want visible without making it a requirement.
    is_required: Mapped[bool] = mapped_column(Boolean, default=True)
    # Retiring a criterion by clearing this, rather than deleting the row,
    # keeps historical sessions interpretable - objectives_state on old
    # reservations still refers to it.
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    lab: Mapped["Lab"] = relationship()

    __table_args__ = (
        UniqueConstraint("lab_id", "access_type", "key", name="uq_lab_objective_key"),
    )


class ReservationEvent(Base):
    """One observed hardware action inside a session.

    The raw record behind objectives_state: every tracked request the
    observing proxy forwarded to the board (see
    routers/hardware_proxy.py::proxy_tracked_action), with whatever small
    detail was needed to interpret it. Progress could be recomputed from
    this alone; it is kept because a bare counter cannot answer the
    questions an instructor actually asks - in what order did they work,
    where did they get stuck, how long between programming the board and
    looking at the result.

    Same cascade reasoning as UploadedBitstream: an event is an artefact
    *of* a session and has no meaning once that session row is gone.
    """

    __tablename__ = "reservation_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    reservation_id: Mapped[int] = mapped_column(
        ForeignKey("reservations.id", ondelete="CASCADE"), index=True
    )
    # The hardware path that was called (e.g. "read_leds"), not a metric
    # name: one action can feed several metrics, and an action nothing
    # currently counts is still worth recording for the timeline.
    kind: Mapped[str] = mapped_column(String(50))
    # Small, action-specific detail - the digit the board returned, the
    # index of the drawing that was used. Deliberately not the whole
    # request: this table gets a row per click of a live session.
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)

    reservation: Mapped["Reservation"] = relationship()


class GroupLabPermission(Base):
    """What one group is allowed on one board.

    This is the quota model the old WebLab admin expressed as an
    "experiment_allowed" permission, kept because the three knobs each
    answer a question a single global session length cannot:
    how long, who wins when two people want the same board, and whether
    the board's own setup time is billed to the student.

    It is also the grant itself, exactly as the old permission was: on a
    lab whose access_policy is `groups`, having a row here is what lets a
    cohort in (see services/lab_access.py). Keeping the grant and the
    quota as one row rather than two tables is what makes "this course
    gets the Cyclone for 4 minutes" a single thing an admin creates,
    reads and revokes - two tables would allow the state nobody wants,
    where a group is allowed on a board with no answer for how long.
    """

    __tablename__ = "group_lab_permissions"

    id: Mapped[int] = mapped_column(primary_key=True)
    group_id: Mapped[int] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"), index=True)
    lab_id: Mapped[int] = mapped_column(ForeignKey("labs.id", ondelete="CASCADE"), index=True)
    # Suspends the grant without discarding the numbers next to it - the
    # same reasoning as Invitation.is_active and LabObjective.enabled.
    # Turning a course off between terms and back on in September must not
    # cost the admin the quota they tuned, and deleting the row is the only
    # other way to say "not right now".
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    time_allowed_seconds: Mapped[int] = mapped_column(Integer)
    # Lower number wins, matching the convention the old system used (and
    # UNIX nice values): "priority 1" reading as first is what people
    # expect, so the queue sorts ascending.
    priority: Mapped[int] = mapped_column(Integer, default=5)
    # Programming an FPGA over JTAG takes a few seconds of wall clock
    # before the user can do anything. False (the default) starts their
    # clock once the board is actually theirs to drive; True bills that
    # setup time to them, which is what you want on a heavily contended
    # board where the setup itself is the scarce resource.
    initialization_in_accounting: Mapped[bool] = mapped_column(Boolean, default=False)

    group: Mapped["Group"] = relationship()
    lab: Mapped["Lab"] = relationship()

    __table_args__ = (
        UniqueConstraint("group_id", "lab_id", name="uq_group_lab_permission"),
    )


class ExperimentRestriction(Base):
    """One experiment withheld from one group, or from one person.

    The counterpart to GroupLabPermission a level down: that one says who
    may hold a board, this one says what they may not do while holding
    it. Restrictions are global rather than per board on purpose - the
    same experiments appear on several boards, so "this course does not
    do lane detection" has to hold wherever they open it (see
    services/experiments.py).

    Stored as subtractions rather than grants, so an experiment added to
    the catalogue later is available to everyone instead of silently
    disappearing for every group nobody thought to update. The admin UI
    still presents it as a list of enabled experiments - unticking one is
    what writes a row here.

    experiment_key is a plain string, not a foreign key: the catalogue
    lives in code because each entry is bound to hardware traffic and to
    button ids in pages CT300 serves, so there is no table for it to
    point at. A row whose key no longer exists in the catalogue is inert
    and ignored on read.
    """

    __tablename__ = "experiment_restrictions"

    id: Mapped[int] = mapped_column(primary_key=True)
    experiment_key: Mapped[str] = mapped_column(String(50), index=True)
    # Exactly one of these is set - see the check constraint below. Two
    # nullable columns rather than two tables because the resolution is
    # one query either way (services/experiments.py::blocked_keys), and
    # splitting them would mean writing that query twice.
    group_id: Mapped[int | None] = mapped_column(
        ForeignKey("groups.id", ondelete="CASCADE"), nullable=True, index=True
    )
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True
    )
    # Shown to whoever looks at the restriction later, and to the student
    # in the lab as the explanation on the disabled button - a control
    # that is greyed out with no reason given is the kind of thing that
    # turns into a support e-mail.
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    group: Mapped["Group | None"] = relationship()
    user: Mapped["User | None"] = relationship(foreign_keys=[user_id])

    __table_args__ = (
        # NULLs do not collide in a unique index, so these two constraints
        # each only police their own kind of row: the first dedupes group
        # restrictions, the second dedupes per-user ones.
        UniqueConstraint("experiment_key", "group_id", name="uq_experiment_restriction_group"),
        UniqueConstraint("experiment_key", "user_id", name="uq_experiment_restriction_user"),
        CheckConstraint(
            "(group_id IS NOT NULL AND user_id IS NULL) "
            "OR (group_id IS NULL AND user_id IS NOT NULL)",
            name="ck_experiment_restriction_one_subject",
        ),
    )


class Announcement(Base):
    """A notice shown in a tile on the landing page - maintenance windows,
    new labs, term-start reminders. is_active toggles visibility without
    deleting the text, since an admin re-announcing the same thing next
    term is common and losing the old wording each time is wasteful."""

    __tablename__ = "announcements"

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(150))
    # Markdown - rendered on the detail page, so a title (# heading),
    # links and embedded images (via standard ![]() syntax pointing at an
    # absolute URL, e.g. this same announcement's own /image endpoint)
    # all work without any extra field for them.
    body: Mapped[str] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    # Who wrote it (null for anything seeded/system-added). SET NULL so
    # deleting the author's account doesn't erase the announcement.
    created_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    # Just the stored filename ("7.jpg"), never a full URL - the frontend
    # always fetches it from GET /announcements/{id}/image, so this can
    # move disk location or storage backend without touching a single
    # stored row. None means no cover image.
    image_filename: Mapped[str | None] = mapped_column(String(20), nullable=True)


class EmailSettings(Base):
    """Singleton row (id is always 1) holding the live, admin-editable SMTP
    configuration and the master email-verification switch. This lives in
    the database - never in a file that could end up in the public repo -
    on purpose: publishing this project as open-education software means
    handing someone else the code with zero real credentials baked into
    it, while still letting an admin turn working mail on for their own
    deployment through the UI, live, with no config file edit or process
    restart. `config.Settings.smtp_*` (from .env) remain the bootstrap
    defaults used until an admin first saves a row here - see
    services/email_settings.py::get_effective_email_config.
    """

    __tablename__ = "email_settings"

    id: Mapped[int] = mapped_column(primary_key=True, default=1)
    # Master switch. Off means the whole email-verification step
    # (2FA-by-email on register/login) is skipped entirely - not just
    # "don't send mail" but "don't require it" - so a self-hosted demo
    # deployment with no mail server at all still works end to end. See
    # routers/auth.py.
    email_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    smtp_host: Mapped[str | None] = mapped_column(String(255), nullable=True)
    smtp_port: Mapped[int | None] = mapped_column(Integer, nullable=True)
    smtp_mode: Mapped[str | None] = mapped_column(String(20), nullable=True)
    smtp_username: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Plaintext, same trust boundary as config.Settings.smtp_password in
    # .env (both assume DB/host compromise is already game over) - never
    # returned by the admin API, see schemas.EmailSettingsOut.
    smtp_password: Mapped[str | None] = mapped_column(String(255), nullable=True)
    mail_from_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    mail_from_name: Mapped[str | None] = mapped_column(String(150), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    updated_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
