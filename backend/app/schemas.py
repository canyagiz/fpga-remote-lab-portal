import re
from datetime import date, datetime, time
from typing import Literal
from urllib.parse import urlparse

import email_validator
from pydantic import BaseModel, Field, field_validator, model_validator

from app.config import settings
from app.models import (
    JoinRequestStatus,
    LabAccessPolicy,
    LabStatus,
    ObjectiveMetric,
    ReservationAccessType,
    ReservationStatus,
    UserRole,
)


class MessageOut(BaseModel):
    success: bool
    message: str


class CaptchaOut(BaseModel):
    success: bool = True
    # Photo-based slide-to-fit puzzle (see app/services/captcha.py and
    # components/PuzzleCaptcha.tsx). background_image already has the
    # "hole" baked into its pixels and piece_image is the real photo
    # content that belongs there - the x position that solves it is
    # deliberately NOT included here, only kept server-side in the
    # session, so solving this requires actually looking at the images.
    background_image: str
    piece_image: str
    canvas_width: int
    canvas_height: int
    piece_width: int
    piece_height: int
    piece_top: int


class RegisterRequest(BaseModel):
    # Deliberately untyped/unconstrained here (plain str, no EmailStr, no
    # Field length limits, no complexity validators) - FastAPI validates
    # the request body against this model *before* the route function
    # body runs, so anything checked here (or via a pydantic
    # field_validator) never counts toward the registration rate limit,
    # which lives inside routers/auth.py::register(). A bad email or a
    # weak password used to skip the limit entirely; a wrong captcha
    # answer still does (see the comment in register() for why that one
    # is a separate, deliberate exception). Real validation - email
    # format/deliverability, password complexity, username length - now
    # happens in register() itself, after the rate-limit gate, via
    # validate_registration_email/validate_registration_password below.
    username: str
    email: str
    password: str
    # Untyped, empty-string default like the other plain fields here (not
    # EmailStr/Field-constrained) - a blank full_name is a real content-
    # validation failure (see validate_registration_full_name below), and
    # must be rejected inside register() itself, after the rate-limit
    # gate, not by pydantic 422'ing the request before that check runs.
    full_name: str = ""
    captcha_answer: int
    csrf_token: str
    # Hidden honeypot field: real users never fill this in.
    website: str = ""
    # Optional: set when the visitor arrived through an invitation link,
    # which enrols them in that group the moment the account exists. An
    # unknown or expired token is *not* a registration failure - the
    # account is still created, it just joins no group. Refusing the
    # whole registration over a stale link would strand a student who was
    # given the wrong URL, with nothing they can do about it.
    invitation_token: str | None = None


def validate_registration_username(username: str) -> None:
    if len(username) < 3 or len(username) > 50:
        raise ValueError("Username must be between 3 and 50 characters")


def validate_registration_email(email: str) -> None:
    # A real DNS MX lookup, not just syntax - confirmed live that it
    # rejects a domain with no mail exchanger (e.g. "gmail.co", a
    # plausible typo of gmail.com) while accepting real ones. A 2FA code
    # can never arrive at an address that can't receive mail, so letting
    # registration succeed anyway just produces an account that can
    # never be verified.
    try:
        email_validator.validate_email(email, check_deliverability=settings.verify_email_deliverability)
    except email_validator.EmailNotValidError as err:
        raise ValueError(f"This email address can't receive mail: {err}")


def validate_registration_password(password: str) -> None:
    if len(password) < 8:
        raise ValueError("Password must be at least 8 characters")
    # Length alone (the only rule until now) let straight-digit or
    # single-case passwords like "password" or "12345678" through.
    # Requiring upper+lower+digit is a middle ground: real complexity
    # without going as far as mandating a symbol, which tends to push
    # people toward predictable substitutions instead of actual
    # strength (see PasswordStrength.tsx, which still shows a symbol
    # as an optional "Excellent" bonus, not a requirement).
    if not re.search(r"[A-Z]", password):
        raise ValueError("Password must contain at least one uppercase letter")
    if not re.search(r"[a-z]", password):
        raise ValueError("Password must contain at least one lowercase letter")
    if not re.search(r"[0-9]", password):
        raise ValueError("Password must contain at least one number")


def validate_registration_full_name(full_name: str) -> None:
    # Matches user_profiles.full_name's own String(100) column length.
    # Checked last in register()'s validation chain (after username/
    # email/password) so it can't change the status code any existing
    # test for those already asserts.
    if len(full_name.strip()) == 0:
        raise ValueError("Full name is required")
    if len(full_name) > 100:
        raise ValueError("Full name must be 100 characters or fewer")


class LoginRequest(BaseModel):
    # Despite the name, this is matched against either username or email
    # (see routers/auth.py::login) - kept as "username" rather than
    # renamed to avoid unrelated churn across the frontend/schema/API.
    username: str
    password: str


class LoginResult(BaseModel):
    success: bool
    require_2fa: bool
    message: str | None = None


class Verify2FARequest(BaseModel):
    code: str = Field(min_length=6, max_length=6)


class UserOut(BaseModel):
    id: int
    username: str
    email: str
    role: UserRole
    # Read off the separate UserProfile row rather than a User column, so
    # it cannot come from from_attributes and is built explicitly by
    # routers/auth.py::_user_out. Nullable because accounts created
    # before full_name was required at registration have no profile row.
    full_name: str | None = None
    # Drives the frontend's Lab-mode restriction (see DashboardPage.tsx) -
    # the real gate is server-side (routers/reservations.py), this is only
    # what lets the UI grey the button out instead of letting a guest
    # discover the 403 by clicking it.
    is_guest: bool = False

    model_config = {"from_attributes": True}


class ProfileOut(BaseModel):
    full_name: str | None
    school: str | None
    department: str | None
    date_of_birth: date | None
    bio: str | None
    social_links: dict[str, str] | None
    # Master share switch and the set of individually-hidden field names -
    # see models.py::UserProfile for what each means.
    is_public: bool
    hidden_fields: list[str] | None

    model_config = {"from_attributes": True}


class PublicProfileOut(BaseModel):
    # Shown to any other signed-in user (e.g. tapping a name on the
    # Calendar). is_public reflects the owner's master switch - when
    # False every other field stays at its default (None), regardless of
    # hidden_fields, which only matters while is_public is True.
    username: str
    is_public: bool
    full_name: str | None = None
    school: str | None = None
    department: str | None = None
    date_of_birth: date | None = None
    bio: str | None = None
    social_links: dict[str, str] | None = None


#  hostname(s) a social link under this key must point to - anything not
# listed here (currently just "website") is unrestricted.
_SOCIAL_LINK_DOMAINS: dict[str, tuple[str, ...]] = {
    "linkedin": ("linkedin.com", "www.linkedin.com"),
    "github": ("github.com", "www.github.com"),
    "instagram": ("instagram.com", "www.instagram.com"),
    "x": ("x.com", "www.x.com", "twitter.com", "www.twitter.com"),
}


class ProfileUpdate(BaseModel):
    full_name: str | None = Field(default=None, max_length=100)
    school: str | None = Field(default=None, max_length=150)
    department: str | None = Field(default=None, max_length=150)
    date_of_birth: date | None = None
    bio: str | None = Field(default=None, max_length=1000)
    social_links: dict[str, str] | None = None
    is_public: bool = True
    hidden_fields: list[str] | None = None

    @field_validator("date_of_birth")
    @classmethod
    def date_of_birth_must_be_reasonable(cls, value: date | None) -> date | None:
        # 14/120 is a generous real-world bound for a university lab's user
        # base, not a strict age-verification gate - mirrors the old
        # ge=14/le=120 bound that used to apply directly to an age field.
        if value is None:
            return value
        today = date.today()
        if value > today:
            raise ValueError("Date of birth cannot be in the future")
        age_years = (today - value).days / 365.25
        if not (14 <= age_years <= 120):
            raise ValueError("Date of birth must correspond to an age between 14 and 120")
        return value

    @field_validator("social_links")
    @classmethod
    def social_links_must_point_to_their_own_platform(
        cls, links: dict[str, str] | None
    ) -> dict[str, str] | None:
        # Checked by hostname only, not by fetching/scraping the URL - the
        # backend never makes an outbound request to a user-supplied URL
        # (that would be an SSRF hole: a malicious "linkedin" link could
        # point at an internal address instead). A hostname check can't
        # catch someone else's real profile URL entered by mistake, but it
        # does catch the actual reported problem: a GitHub URL parked in
        # the LinkedIn field, or any link that isn't even a URL.
        if not links:
            return links
        for key, url in links.items():
            if not url:
                continue
            parsed = urlparse(url)
            if parsed.scheme not in ("http", "https") or not parsed.netloc:
                raise ValueError(f"{key}: '{url}' is not a valid link")
            allowed = _SOCIAL_LINK_DOMAINS.get(key)
            if allowed and parsed.netloc.lower() not in allowed:
                raise ValueError(f"{key} link must point to {allowed[0]}, not {parsed.netloc}")
        return links


class LabOut(BaseModel):
    id: int
    name: str
    description: str | None
    status: LabStatus
    queue_count: int
    image_url: str | None
    keywords: list[str] | None
    features: list[str] | None
    is_public: bool
    # None means available right now; otherwise the earliest moment a new
    # session could start without overlapping an existing reservation -
    # see services/availability.py::next_available_at.
    next_available_at: datetime | None
    guide_url: str | None
    # None means this lab has no per-lab override and is still using the
    # global settings.demo_session_duration_seconds/lab_session_duration_seconds
    # default - see services/availability.py::session_length_for.
    demo_session_duration_seconds: int | None = None
    lab_session_duration_seconds: int | None = None
    # "open" for every lab that has not been deliberately restricted to a
    # set of courses - see models.LabAccessPolicy. Surfaced to the client
    # so an admin can tell a restricted board from an open one at a
    # glance; a student only ever receives labs they may use anyway.
    access_policy: LabAccessPolicy = LabAccessPolicy.open
    # None for a lab with no deployment - which is every lab until an
    # admin binds one, so adding these changes nothing about the
    # catalogue as it stands today.
    deployment_status: str | None = None
    unavailable_reason: str | None = None

    model_config = {"from_attributes": True}


class LabCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    description: str = Field(min_length=1)
    image_url: str | None = None
    backend_url: str | None = None
    keywords: list[str] | None = None
    features: list[str] | None = None
    is_public: bool = False
    guide_url: str | None = None


class LabPublishRequest(BaseModel):
    """Separate from deployment binding on purpose: a lab can be bound to
    working hardware and still not be publicised yet (an admin verifying
    a freshly-bound board before announcing it to students), and a
    deployment failing later withdraws it from the catalogue without
    ever touching this flag - the two questions ("does this have
    hardware right now" and "should students be told about it at all")
    are answered independently and both have to be true to serve it."""

    is_public: bool


class LabDurationsUpdate(BaseModel):
    """Per-lab override of the global demo/lab session length (Fleet page,
    admin-only). Both are required and always overwrite whatever was there
    before, rather than a partial patch - there's no "reset to the global
    default" affordance in the UI yet, so every save fully specifies both
    numbers the admin currently sees on screen."""

    demo_session_duration_seconds: int = Field(ge=10, le=10800)
    lab_session_duration_seconds: int = Field(ge=10, le=10800)


class LabAccessPolicyUpdate(BaseModel):
    """Switch a board between "anyone logged in" and "enrolled courses only".

    Deliberately its own endpoint rather than a field on LabPublishRequest:
    publishing answers "should students be told this exists", while this
    answers "which students may use it", and an admin restricting a board
    mid-term must not have to restate its publication status to do it.
    """

    access_policy: LabAccessPolicy


class LabAccessOut(BaseModel):
    backend_url: str


class ReservationCreate(BaseModel):
    lab_id: int
    reservation_date: date
    reservation_time: time
    # Which mode this scheduled slot is for - defaults to demo so any
    # older client that doesn't send it keeps the pre-Lab-mode behaviour.
    access_type: ReservationAccessType = ReservationAccessType.demo
    # "video" for the Arty video experiment, otherwise omitted - see
    # Reservation.requested_view. Not validated against a fixed set here:
    # an unrecognised value just falls through to the plain access_type
    # behaviour in access_lab, the same as omitting it.
    view: str | None = None


class JoinQueueRequest(BaseModel):
    lab_id: int
    access_type: ReservationAccessType = ReservationAccessType.demo
    view: str | None = None


class ReservationOut(BaseModel):
    id: int
    lab_id: int
    lab_name: str
    reservation_date: date | None
    reservation_time: time | None
    status: ReservationStatus
    access_type: ReservationAccessType
    queue_position: int
    created_at: datetime
    # Only set once the session is actually running (status == active).
    # session_ends_at lets the frontend count down and disable Finish /
    # drop the card once the allotted time is up, without needing to know
    # session_duration_seconds itself.
    usage_start_time: datetime | None
    session_ends_at: datetime | None
    # Only set for a pending, scheduled reservation whose slot has a fixed
    # time - the moment Access stops working for it if nobody clicks it
    # (see services/availability.py::access_deadline). Lets the frontend
    # count down the same grace period access_now itself enforces, instead
    # of guessing at a duplicated magic number.
    access_deadline: datetime | None

    model_config = {"from_attributes": True}


class LabUsageStat(BaseModel):
    lab_id: int
    lab_name: str
    image_url: str | None
    session_count: int


class MyStatsOut(BaseModel):
    # Labs the user has actually run at least one session on (demoed),
    # regardless of how that session ended, vs. labs with at least one
    # cleanly completed session.
    labs_demoed: list[LabUsageStat]
    labs_completed: list[LabUsageStat]
    total_reservations: int
    completed_count: int
    cancelled_count: int
    expired_count: int
    upcoming_count: int
    # Raw sign-in timestamps (tz-aware UTC) rather than server-side daily
    # buckets: the browser groups them by the viewer's local day, same
    # UTC-storage/local-display convention as everywhere else.
    login_times: list[datetime]


class CalendarEntryOut(BaseModel):
    lab_id: int
    lab_name: str
    # Deliberately just the username, not a full profile - see
    # routers/reservations.py::calendar.
    username: str
    status: ReservationStatus
    start_time: datetime
    end_time: datetime


# ---- Admin panel ------------------------------------------------------

class AdminUserSummary(BaseModel):
    """One row in the admin members table."""

    id: int
    username: str
    email: str
    role: UserRole
    created_at: datetime
    # Whether this address is a config-level root admin (Andrea / Yagiz) -
    # the frontend uses it to hide the demote/delete controls, and the
    # backend refuses those operations regardless.
    is_root_admin: bool
    # Distinct labs the user has at least one completed session on, and the
    # total number of completed sessions across all labs.
    completed_labs: int
    completed_sessions: int
    total_reservations: int
    has_profile: bool


class AdminReservationOut(BaseModel):
    id: int
    lab_id: int
    lab_name: str
    status: ReservationStatus
    reservation_date: date | None
    reservation_time: time | None
    created_at: datetime
    usage_start_time: datetime | None
    usage_end_time: datetime | None

    model_config = {"from_attributes": True}


class AdminUserDetail(BaseModel):
    """Full drill-down for one member: identity, the profile fields they
    filled in (admins see everything, ignoring the public/hidden switches
    that only gate peer-to-peer viewing), and their whole reservation
    history."""

    id: int
    username: str
    email: str
    role: UserRole
    created_at: datetime
    is_root_admin: bool
    profile: ProfileOut | None
    reservations: list[AdminReservationOut]
    # Cohorts this member belongs to, and the ones they teach - the two
    # things that decide what they may access and what they may see.
    groups: list[str] = []
    teaches: list[str] = []


class AdminEntry(BaseModel):
    """One entry in the admin-management list - a root config admin or a
    runtime-granted one, whether or not a matching account exists yet."""

    email: str
    is_root_admin: bool
    # True once someone has actually registered with this address; a
    # granted-but-unregistered admin shows as pending until then.
    is_registered: bool
    user_id: int | None
    username: str | None
    granted_at: datetime | None


class GrantAdminRequest(BaseModel):
    email: str = Field(min_length=3, max_length=100)


class DeleteAccountRequest(BaseModel):
    # Re-entered to confirm identity before an irreversible delete - the
    # session cookie alone is a ~30-day sliding window, so an abandoned
    # open session shouldn't be enough to wipe the account.
    password: str


# ---- Fleet inventory -------------------------------------------------
#
# The agent-contract version this master was written against. A mismatch
# is reported back to the agent as a notice, not rejected: agents are
# deployed per shuttle and will legitimately run ahead of, or behind,
# the portal. See docs/agent-protocol.md.
SCHEMA_VERSION_SUPPORTED = "0.1"
#
# The AgentReport* models below are the master's half of the agent
# contract (docs/agent-protocol.md). Everything an agent sends is
# attacker-controlled input as far as this app is concerned: a shuttle
# holds a token, not trust. Hence the explicit length and list-size
# caps - without them a compromised or buggy agent could push unbounded
# data straight into the database.


class AgentJtagDevice(BaseModel):
    idcode: str = Field(max_length=32)
    name: str | None = Field(default=None, max_length=128)
    kind: str | None = Field(default=None, max_length=64)


class AgentJtagScan(BaseModel):
    tool: str = Field(max_length=32)
    ok: bool
    # A chain can hold several parts (a Zynq reports its ARM core next to
    # the fabric); 16 is far above anything real and well below abuse.
    devices: list[AgentJtagDevice] = Field(default_factory=list, max_length=16)
    error: str | None = Field(default=None, max_length=512)


class AgentDevice(BaseModel):
    kind: str = Field(max_length=32)
    usb_vendor_id: str = Field(max_length=8)
    usb_product_id: str = Field(max_length=8)
    usb_serial: str | None = Field(default=None, max_length=128)
    product: str | None = Field(default=None, max_length=255)
    manufacturer: str | None = Field(default=None, max_length=255)
    sysfs_path: str = Field(max_length=64)
    signature: str | None = Field(default=None, max_length=64)
    jtag: AgentJtagScan | None = None


class AgentVideoDevice(BaseModel):
    dev_node: str = Field(max_length=255)
    card: str | None = Field(default=None, max_length=255)
    driver: str | None = Field(default=None, max_length=64)
    usb_serial: str | None = Field(default=None, max_length=128)
    has_signal: bool | None = None


class AgentRepoStatus(BaseModel):
    """Matches agent/model.py's RepoStatus on the agent side exactly -
    this IS the wire format, not a coincidence."""

    name: str = Field(max_length=64)
    checked_at: str = Field(max_length=64)
    current_commit: str | None = Field(default=None, max_length=64)
    remote_commit: str | None = Field(default=None, max_length=64)
    commits_behind: int | None = None
    error: str | None = Field(default=None, max_length=500)


class AgentUpdateResult(BaseModel):
    """Matches agent/model.py's RepoUpdateResult on the agent side."""

    name: str = Field(max_length=64)
    command_id: int
    status: str = Field(max_length=16)
    output_tail: str = Field(default="", max_length=4000)
    finished_at: str | None = Field(default=None, max_length=64)


class AgentReport(BaseModel):
    # Agents and the master are deliberately allowed to run different
    # versions, so unknown extra fields are ignored rather than rejected
    # (pydantic's default) - a newer agent must not break an older
    # master. A schema_version mismatch is surfaced as a warning by the
    # ingest service instead of a hard failure.
    schema_version: str = Field(max_length=16)
    agent_version: str = Field(max_length=32)
    hostname: str = Field(max_length=255)
    scanned_at: str = Field(max_length=64)
    machine_id: str | None = Field(default=None, max_length=64)
    devices: list[AgentDevice] = Field(default_factory=list, max_length=64)
    video: list[AgentVideoDevice] = Field(default_factory=list, max_length=64)
    warnings: list[str] = Field(default_factory=list, max_length=64)
    # Both empty for an agent with no [repo:*] configured, or an older
    # agent build that predates this field entirely (pydantic defaults
    # them in, so a report missing these keys is not a validation error).
    repos: list[AgentRepoStatus] = Field(default_factory=list, max_length=16)
    update_results: list[AgentUpdateResult] = Field(default_factory=list, max_length=16)
    # Health of the lab-hardware containers running on the shuttle itself,
    # as the agent sees them from inside - the complement to
    # services/diagnostics.py's own probes, which only measure the shuttle
    # from the outside (network reachability) and so can never see "the
    # container is up but wedged" the way the agent standing next to it
    # can. Untyped on purpose - services/diagnostics.py::record_agent_health
    # only ever stores whatever shape arrives (model_dump() if it has one,
    # else the raw value) rather than interpreting it, so a future agent
    # build can change what it reports here without a schema migration on
    # this side. None (the default) is what every agent build sends today
    # - none of them populate this key yet - and is handled as "not
    # measured", not "unhealthy" (see record_agent_health).
    local_health: object | None = None


class AgentCommandOut(BaseModel):
    """One pending instruction handed back to the agent in the very
    report response it just sent - see services/fleet_updates.py."""

    id: int
    repo: str = Field(max_length=64)


class AgentReportAccepted(BaseModel):
    success: bool = True
    shuttle_id: int
    devices_recorded: int
    # Anything the master noticed about the report itself - a schema
    # skew, a device it had to drop. Returned so the agent can log it
    # rather than the finding dying in a server log nobody reads.
    notices: list[str] = Field(default_factory=list)
    # Pending update commands for this shuttle, if any - the one place
    # the master ever tells an agent to do something, since the agent
    # never accepts an inbound connection. See services/fleet_updates.py.
    commands: list[AgentCommandOut] = Field(default_factory=list)


class DeviceOut(BaseModel):
    model_config = {"from_attributes": True}

    id: int
    shuttle_id: int
    kind: str
    usb_vendor_id: str
    usb_product_id: str
    usb_serial: str | None
    product: str | None
    manufacturer: str | None
    sysfs_path: str
    signature: str | None
    jtag_chain: list[dict] | None
    has_video_signal: bool | None
    is_present: bool
    first_seen_at: datetime
    last_seen_at: datetime


class ShuttleRepoStatusOut(BaseModel):
    model_config = {"from_attributes": True}

    name: str
    current_commit: str | None
    remote_commit: str | None
    commits_behind: int | None
    error: str | None
    checked_at: datetime
    # None when nothing is queued or in flight for this repo right now -
    # the Fleet page's whole reason for existing: an admin should never
    # need to guess whether a click already landed.
    update_status: str | None = None
    # The tail of what that update actually printed on the shuttle, and
    # when it stopped. Carried inline rather than behind a separate
    # "fetch the log" endpoint: a failed update with nothing readable
    # attached is exactly the dead end this feature exists to remove, and
    # the Fleet page already fetches this row anyway.
    update_output: str | None = None
    update_finished_at: datetime | None = None


class ProbeOut(BaseModel):
    """One rung of the diagnostic ladder, with its evidence.

    `ok` is a tri-state: true passed, false failed, null not applicable.
    A skipped rung is not a failed one and must not be coloured as though
    it were - see services/diagnostics.py::Probe.
    """

    key: str
    label: str
    target: str
    ok: bool | None
    detail: str
    ms: int | None = None


class ShuttleDiagnosisOut(BaseModel):
    """Why a shuttle is not reporting, and what to do about it.

    Admin-only. `headline` and `hint` name internal addresses, ports and
    container names on purpose - they are for whoever can go and fix the
    machine. The student-facing wording is a separate, address-free
    sentence that reaches the catalogue through
    services/deployments.py::resolve, not through this model.
    """

    code: str
    headline: str
    hint: str | None
    probes: list[ProbeOut] = Field(default_factory=list)
    checked_at: datetime


class ShuttleOut(BaseModel):
    model_config = {"from_attributes": True}

    id: int
    name: str
    # Self-reported by the agent - diagnostic only, never trusted.
    hostname: str | None
    # Admin-set, and the only field allowed to influence where student
    # traffic is sent. Surfaced so an admin can actually verify it.
    address: str | None
    role: str
    agent_version: str | None
    last_report_at: datetime | None
    # Where the last report came from, observed from the connection.
    # Diagnostic only - see Shuttle.last_report_ip.
    last_report_ip: str | None = None
    created_at: datetime
    # Derived, not stored: a node is online if it reported recently
    # enough. See services/inventory.py::shuttle_status.
    status: str
    device_count: int
    repos: list[ShuttleRepoStatusOut] = Field(default_factory=list)
    # Only ever set for a shuttle that is NOT online, and only once a
    # probe has actually run - never blocks this response waiting for
    # one. See services/diagnostics.py::diagnose_cached.
    diagnosis: ShuttleDiagnosisOut | None = None


class CreateShuttleRequest(BaseModel):
    # No `name` here on purpose: at enrolment nobody has met the machine
    # yet, so a typed-in label is either a guess or a placeholder either
    # way - see enrol_shuttle for what it defaults to instead. Renaming
    # once the admin knows what to call it is a separate, existing action
    # (PUT .../name) that stays available any time after.
    role: str = Field(default="worker", max_length=16)
    # Required at enrolment, not left for a later "Set address" click: a
    # shuttle with no address is unusable (deployable=True can never be
    # reached), and it used to be trivial to create one and forget the
    # follow-up step. See ShuttleAddressUpdate for why this stays admin-set
    # rather than agent-reported.
    address: str = Field(min_length=1, max_length=255)


class ShuttleEnrolled(BaseModel):
    success: bool = True
    shuttle: ShuttleOut
    # Shown exactly once. Only its hash is stored, so it cannot be
    # recovered later - a lost token means issuing a new one.
    token: str
    message: str = (
        "Store this token now - it is shown only once and cannot be retrieved later."
    )


# ---- Boards and lab templates ----------------------------------------


class BoardCreate(BaseModel):
    label: str = Field(min_length=1, max_length=100)
    family: str = Field(max_length=32)
    # The device this board is identified by. Must currently be reported
    # by some shuttle - claiming a serial nothing has ever seen is almost
    # always a typo, and is refused with that explanation.
    programmer_serial: str = Field(min_length=1, max_length=128)
    expected_idcode: str | None = Field(default=None, max_length=32)
    video_capture_serial: str | None = Field(default=None, max_length=128)
    gpio_endpoint: str | None = Field(default=None, max_length=128)
    notes: str | None = Field(default=None, max_length=2000)
    # Set only when this registration is resolving a serial collision -
    # see BoardPinRequest. Left null for the ordinary case, where the
    # serial is trusted to be genuinely unique on its own.
    pinned_shuttle_id: int | None = None
    pinned_sysfs_path: str | None = Field(default=None, max_length=255)


class BoardOut(BaseModel):
    model_config = {"from_attributes": True}

    id: int
    label: str
    family: str
    expected_idcode: str | None
    programmer_serial: str
    video_capture_serial: str | None
    gpio_endpoint: str | None
    notes: str | None
    created_at: datetime
    pinned_shuttle_id: int | None = None
    pinned_sysfs_path: str | None = None
    # Derived, not stored: a board lives wherever its programmer is
    # currently reported, so this changes by itself when hardware moves.
    # Once pinned, resolved only against that pin - see _board_out().
    shuttle_id: int | None = None
    shuttle_name: str | None = None


class UnclaimedDeviceOut(BaseModel):
    """A programmer no board has claimed yet - the "new hardware" queue."""

    device_id: int
    shuttle_id: int
    shuttle_name: str
    usb_serial: str
    product: str | None
    manufacturer: str | None
    signature: str | None
    sysfs_path: str
    jtag_chain: list[dict] | None
    first_seen_at: datetime


class DeviceOccurrenceOut(BaseModel):
    """One live device behind a serial collision - see SerialCollisionOut."""

    device_id: int
    shuttle_id: int
    shuttle_name: str
    # Where a fix actually gets typed - the collision UI has no way to
    # execute anything on the shuttle itself (see services/rebrand.py), so
    # this is shown to the admin as "ssh into this address".
    shuttle_address: str | None
    sysfs_path: str
    product: str | None
    manufacturer: str | None
    first_seen_at: datetime
    usb_vendor_id: str
    usb_product_id: str
    # Whether this specific chip is a known-safe EEPROM rewrite target -
    # see services/rebrand.py.classify(). False for anything not
    # explicitly verified, e.g. the Magewell capture cards, which use
    # unrelated silicon with no known-safe rewrite path.
    rebrandable: bool
    rebrand_block_reason: str | None


class SerialCollisionOut(BaseModel):
    """The same USB identity reported live by more than one device at once -
    almost always a non-unique factory serial on a cheap clone, not a
    software bug. `occurrences` lists every currently-present device
    claiming it; resolving one means unplugging all-but-one and pinning
    each as it's identified by elimination (see the pin endpoint)."""

    kind: str
    usb_serial: str
    occurrences: list[DeviceOccurrenceOut]


class BoardPinRequest(BaseModel):
    """Records a human's resolution of a serial collision: 'this board is
    physically on this shuttle' (and, if two colliding units sit on the
    SAME shuttle, at this port), confirmed by watching the device vanish
    from the live list when unplugged rather than trusting the serial
    alone."""

    shuttle_id: int
    sysfs_path: str | None = None


class LabTemplateCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=2000)
    # Validated against the requirement union in
    # services/requirements.py before being stored, so a template can
    # never hold a shape the engine cannot later parse.
    requirements: list[dict] = Field(default_factory=list, max_length=32)


class LabTemplateOut(BaseModel):
    model_config = {"from_attributes": True}

    id: int
    name: str
    description: str | None
    requirements: list[dict]
    created_at: datetime


class RequirementResultOut(BaseModel):
    type: str
    status: str
    message: str


class GapReportOut(BaseModel):
    shuttle_id: int
    shuttle_name: str
    template_id: int
    template_name: str
    deployable: bool
    missing_count: int
    results: list[RequirementResultOut]
    # Which board the per-board results (video_capture, gpio) were
    # checked against - None if the template names no family, or if it
    # names one this shuttle has no board of yet (the "fpga: missing"
    # case, where there is nothing existing to fix a field on).
    board_id: int | None = None
    family: str | None = None


class DeploymentCreate(BaseModel):
    lab_id: int
    template_id: int
    board_id: int
    port: int = Field(ge=1, le=65535)


class DeploymentOut(BaseModel):
    id: int
    lab_id: int
    lab_name: str
    template_id: int
    template_name: str
    board_id: int
    board_label: str
    port: int
    is_enabled: bool
    created_at: datetime
    # All recomputed per request rather than stored: a cached
    # "available" that has gone stale sends a student into a lab that is
    # not there.
    shuttle_id: int | None
    shuttle_name: str | None
    backend_url: str | None
    available: bool
    reason: str | None
    # The last time a real access attempt failed to initialize a session
    # here, distinct from `available` - health-check-passing hardware can
    # still fail a real session open. None once a session opens
    # successfully again.
    last_access_error: str | None
    last_access_error_at: datetime | None


class ShuttleAddressUpdate(BaseModel):
    # Admin-set, never taken from an agent report: this is what student
    # browsers are ultimately pointed at.
    address: str = Field(min_length=1, max_length=255)


class ShuttleNameUpdate(BaseModel):
    # Purely cosmetic - reporting is keyed off the agent token, never off
    # this, so renaming never touches a running session.
    name: str = Field(min_length=1, max_length=100)


class BoardUpdate(BaseModel):
    """Fields a human can revise after registration.

    Deliberately excludes programmer_serial: that is the board's
    identity, and letting it be edited would silently reassign every
    deployment and gap report that resolved through it. Re-register
    instead, which forces the decision to be explicit.
    """

    label: str | None = Field(default=None, min_length=1, max_length=100)
    family: str | None = Field(default=None, max_length=32)
    expected_idcode: str | None = Field(default=None, max_length=32)
    video_capture_serial: str | None = Field(default=None, max_length=128)
    gpio_endpoint: str | None = Field(default=None, max_length=128)
    notes: str | None = Field(default=None, max_length=2000)


class DiscoveredHostOut(BaseModel):
    ip: str
    mac: str | None
    vendor: str
    # "raspberry_pi" | "proxmox" | "host"
    kind: str
    open_ports: list[int]
    # Ties the host back to what we already know, so the list is not a
    # wall of anonymous addresses.
    note: str | None = None


class ScanResultOut(BaseModel):
    subnet: str
    duration_ms: int
    hosts: list[DiscoveredHostOut]


# ---- Provisioning (setup wizard) -------------------------------------


class ProvisionRequest(BaseModel):
    # SSH credentials for first contact with the shuttle's Proxmox host.
    # Used only to run the playbook, then discarded - never stored.
    ssh_user: str = Field(min_length=1, max_length=64)
    ssh_password: str = Field(min_length=1, max_length=256)
    # Where to reach it over SSH; defaults to the shuttle's address.
    ssh_host: str | None = Field(default=None, max_length=255)
    # The wizard's "detected devices" step: which boards are attached and
    # how this shuttle's hardware is wired.
    boards: list[str] = Field(default_factory=list)
    device_map: dict[str, str] = Field(default_factory=dict)
    board_uart: dict[str, dict] = Field(default_factory=dict)
    # Intel boards only: path on the shuttle to the licensed installer.
    quartus_installer_path: str = Field(default="", max_length=512)

    # Network: "dhcp" needs nothing else below. "manual" makes lab_ip and
    # agent_ip required - confirmed necessary in practice, not
    # theoretical: this fleet's own lab VLAN has no DHCP server at all (a
    # DHCPDISCOVER there gets no DHCPOFFER), so a network like that has no
    # sane default to fall back to. Validated below rather than left to
    # the playbook's own assert, so a missing IP is rejected before a job
    # (and its SSH connection, container creation, ...) ever starts.
    network_mode: str = Field(default="dhcp", max_length=16)
    lab_ip: str = Field(default="", max_length=64)
    agent_ip: str = Field(default="", max_length=64)
    network_gateway: str = Field(default="10.30.70.1", max_length=64)
    # Independent of network_mode - a network can have working DHCP and
    # still hand out resolvers this container can't use (confirmed
    # separately here: DHCP's own DNS worked for addressing, but every
    # public resolver - 8.8.8.8, 1.1.1.1, 9.9.9.9 - was refused on port 53
    # for actual lookups, evidently policy). Space-separated IPs.
    dns_nameservers: str = Field(default="", max_length=128)

    # The lab container's Flask app entrypoint (wsgi_app_patched.py) is
    # .gitignore'd in the hardware repo because it needs this - the HTTP
    # credential nginx/the portal use to reach it. No default: it has to
    # match whatever the portal is actually configured to send, so a
    # guessed value would silently produce a lab nobody can reach rather
    # than fail loudly.
    weblab_password: str = Field(min_length=1, max_length=256)

    @model_validator(mode="after")
    def _manual_network_needs_both_ips(self):
        if self.network_mode == "manual" and not (self.lab_ip.strip() and self.agent_ip.strip()):
            raise ValueError(
                "network_mode=manual requires both lab_ip and agent_ip - "
                "this network has no DHCP to fall back to."
            )
        # Confirmed in practice on shuttle13: nothing else caught the same
        # address being entered for both, so both containers came up with
        # the identical static IP - an active layer-2 collision (whichever
        # one last answered ARP "won", intermittently, until one container's
        # own networking effectively stopped working at all).
        if (
            self.network_mode == "manual"
            and self.lab_ip.strip()
            and self.lab_ip.strip() == self.agent_ip.strip()
        ):
            raise ValueError(
                "lab_ip and agent_ip must be different addresses - both "
                f"containers would otherwise collide on {self.lab_ip.strip()}."
            )
        return self


class ProvisionJobStarted(BaseModel):
    success: bool = True
    job_id: str
    shuttle_id: int
    status: str


class ProvisionJobStatus(BaseModel):
    job_id: str
    shuttle_id: int
    # pending | running | succeeded | failed
    status: str
    returncode: int | None
    started_at: datetime | None
    finished_at: datetime | None
    # The whole log so far; the client remembers how many lines it has
    # already rendered and appends only the rest.
    log: list[str]


# ---- Installer upload (setup wizard) ---------------------------------


class InstallerUploaded(BaseModel):
    # Where the uploaded installer now lives on the shuttle.
    path: str


# ---- SSH check + device detection (setup wizard) ---------------------


class SshCredentials(BaseModel):
    ssh_user: str = Field(min_length=1, max_length=64)
    ssh_password: str = Field(min_length=1, max_length=256)
    ssh_host: str | None = Field(default=None, max_length=255)


class SshCheckResult(BaseModel):
    ok: bool
    message: str


class DetectedDevice(BaseModel):
    present: bool
    path: str
    info: str = ""


class DetectedDevices(BaseModel):
    pve: str = ""
    usb_blaster: DetectedDevice
    capture: DetectedDevice
    videos: list[str] = []
    serial: list[str] = []


# ---- Generic hardware scan (setup wizard) ----------------------------


class HwDevice(BaseModel):
    id: str
    path: str
    label: str


class HardwareScan(BaseModel):
    kind: str
    devices: list[HwDevice]


class ScanHardwareRequest(SshCredentials):
    kind: str


class DockerPortOut(BaseModel):
    """One lab container docker actually has running on a shuttle right
    now, and the port it published - or, for a host-network container,
    the port its own launch command bound to. What a Deployment's `port`
    should be copied from, rather than typed by hand and left to drift
    silently wrong."""

    container: str
    family: str
    port: int | None


# ---- Pi companion provisioning (setup wizard) -------------------------


class PiProvisionRequest(BaseModel):
    pi_host: str = Field(min_length=1, max_length=255)
    ssh_user: str = Field(default="pi", min_length=1, max_length=64)
    ssh_password: str = Field(min_length=1, max_length=256)
    # "civ" | "arty" today - cyclone-x/cyclone-v have no script yet.
    board: str = Field(min_length=1, max_length=32)


class PiProvisionJobStarted(BaseModel):
    success: bool = True
    job_id: str
    pi_host: str
    status: str


# ---- Groups (cohorts / courses) ---------------------------------------


class GroupCreate(BaseModel):
    name: str = Field(min_length=1, max_length=150)
    description: str | None = Field(default=None, max_length=2000)
    parent_id: int | None = None
    is_open_for_requests: bool = False


class GroupUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=150)
    description: str | None = Field(default=None, max_length=2000)
    # Distinguishing "leave the parent alone" from "make this a top-level
    # group" needs three states, and JSON has no way to express the
    # difference between a missing key and an explicit null through a
    # plain `int | None`. The extra flag carries it.
    parent_id: int | None = None
    clear_parent: bool = False
    is_open_for_requests: bool | None = None


class GroupMemberOut(BaseModel):
    user_id: int
    username: str
    email: str
    role: UserRole


class GroupOut(BaseModel):
    id: int
    name: str
    description: str | None
    parent_id: int | None
    created_at: datetime
    member_count: int
    instructor_count: int
    # Members of this group and everything under it - the number that
    # actually answers "how big is this course", since enrolment usually
    # sits on the term-level children rather than the umbrella.
    total_member_count: int
    depth: int
    is_open_for_requests: bool
    # Only ever non-zero for an admin or the instructor of this group -
    # it is the number the review inbox is worth opening for.
    pending_request_count: int = 0


class GroupDetailOut(GroupOut):
    members: list[GroupMemberOut]
    instructors: list[GroupMemberOut]
    quotas: list["QuotaOut"]


class AddMembersRequest(BaseModel):
    """Add people by id, or by pasting a list of emails/usernames.

    The paste path is what makes enrolling a class practical - the old
    system's "add multiple users" panel existed for the same reason.
    """

    user_ids: list[int] = Field(default_factory=list)
    identifiers: list[str] = Field(default_factory=list)


class AddMembersResult(BaseModel):
    added: list[str]
    already_members: list[str]
    # Identifiers that match no account. Reported rather than silently
    # skipped: a typo in a pasted list is the most likely reason a student
    # later says they cannot see the lab.
    unknown: list[str]


# ---- Invitations ------------------------------------------------------


class InvitationCreate(BaseModel):
    group_id: int
    expires_at: datetime | None = None
    max_uses: int | None = Field(default=None, ge=1, le=10000)
    allow_register: bool = True


class InvitationOut(BaseModel):
    id: int
    token: str
    url: str
    group_id: int
    group_name: str
    created_at: datetime
    expires_at: datetime | None
    max_uses: int | None
    uses_count: int
    allow_register: bool
    is_active: bool
    # Computed server-side so the panel and the redeem endpoint can never
    # disagree about whether a link still works.
    is_usable: bool


class InvitationRedemptionOut(BaseModel):
    user_id: int
    username: str
    email: str
    redeemed_at: datetime


class InvitationInfoOut(BaseModel):
    """What an unauthenticated visitor is told about an invitation link.

    Deliberately thin: the group name (so they know what they are
    joining) and whether the link still works. No member list, no
    inviter, nothing that turns a leaked link into a roster.
    """

    valid: bool
    reason: str | None = None
    group_name: str | None = None
    allow_register: bool = False
    expires_at: datetime | None = None
    remaining_uses: int | None = None


# ---- Quotas (group x lab permissions) ---------------------------------


class QuotaCreate(BaseModel):
    lab_id: int
    # Upper bound is a guard against a typo (a stray zero) silently
    # handing one cohort a board for a week.
    time_allowed_seconds: int = Field(ge=30, le=86400)
    priority: int = Field(default=5, ge=0, le=100)
    initialization_in_accounting: bool = False
    # Defaults to on, so creating a grant grants it - an admin adding a
    # course to a restricted board expects that course to be able to use
    # it, not to have to flip a second switch afterwards.
    enabled: bool = True


class QuotaUpdate(BaseModel):
    time_allowed_seconds: int | None = Field(default=None, ge=30, le=86400)
    priority: int | None = Field(default=None, ge=0, le=100)
    initialization_in_accounting: bool | None = None
    enabled: bool | None = None


class QuotaOut(BaseModel):
    id: int
    group_id: int
    group_name: str
    lab_id: int
    lab_name: str
    time_allowed_seconds: int
    priority: int
    initialization_in_accounting: bool
    enabled: bool
    # What the row actually does for this group depends on the lab it
    # points at: on an `open` lab it is a quota and nothing more, on a
    # `groups` lab it is also the thing letting them in. Sent along so
    # the admin UI can say which, instead of leaving the reader to
    # cross-reference the lab list themselves.
    lab_access_policy: LabAccessPolicy


class ExperimentOut(BaseModel):
    """One entry of the code-defined experiment catalogue."""

    key: str
    name: str
    description: str
    # Where it turns up, as prose for the admin list. The catalogue is
    # global - an experiment is not owned by one board - so this is a
    # hint, not a filter.
    boards: str


class GroupExperimentAccessOut(BaseModel):
    """What one group may run, as a checklist rather than a list of bans.

    Presented the way an admin thinks about it ("which experiments does
    this course do"), even though it is stored as subtractions - see
    models.ExperimentRestriction for why the storage is the other way up.
    """

    experiment: ExperimentOut
    enabled: bool
    reason: str | None = None
    # True when the block comes from a parent group rather than this one,
    # so the UI can show it as inherited instead of offering a toggle
    # that would appear not to work.
    inherited_from_group_id: int | None = None
    inherited_from_group_name: str | None = None


class ExperimentAccessUpdate(BaseModel):
    enabled: bool
    # Shown to the student on the disabled button, so it is worth
    # writing something. Ignored when enabling.
    reason: str | None = Field(default=None, max_length=500)


class BlockedExperimentOut(BaseModel):
    """A withheld experiment, as the in-lab script needs it.

    Carries the button ids rather than a CSS selector: the ids are stable
    and load-bearing in the overlays CT300 serves (their own JS looks
    them up), which is what makes them safe to key on from a script
    injected from outside.
    """

    key: str
    name: str
    reason: str | None
    button_ids: list[str]


class JoinableGroupOut(BaseModel):
    """A group a user may ask to join, as they see it.

    Deliberately thin: name, description, and where their own application
    stands. No membership numbers, no instructor names, no parent chain -
    this endpoint is readable by every account on the installation, so it
    carries only what someone needs to decide which course to ask about.
    """

    id: int
    name: str
    description: str | None
    is_member: bool
    # None when they have never applied. Otherwise the state of their one
    # application to this group.
    request_status: JoinRequestStatus | None = None
    request_id: int | None = None
    decision_note: str | None = None


class JoinRequestCreate(BaseModel):
    message: str | None = Field(default=None, max_length=1000)


class JoinRequestOut(BaseModel):
    """One application, as its reviewer sees it."""

    id: int
    group_id: int
    group_name: str
    user_id: int
    username: str
    email: str
    status: JoinRequestStatus
    message: str | None
    created_at: datetime
    decided_at: datetime | None
    decided_by_username: str | None
    decision_note: str | None


class JoinRequestDecision(BaseModel):
    # Shown back to the applicant, so a refusal can say "wrong term, ask
    # again in April" instead of leaving them to guess.
    note: str | None = Field(default=None, max_length=1000)


class EffectiveQuotaOut(BaseModel):
    """What a specific user actually gets on a specific lab, and why."""

    user_id: int
    lab_id: int
    time_allowed_seconds: int
    priority: int
    initialization_in_accounting: bool
    source_group_id: int | None
    source_group_name: str | None


# ---- Usage log --------------------------------------------------------


class AdminUsageRow(BaseModel):
    reservation_id: int
    user_id: int
    username: str
    email: str
    lab_id: int
    lab_name: str
    status: ReservationStatus
    access_type: ReservationAccessType
    created_at: datetime
    usage_start_time: datetime | None
    usage_end_time: datetime | None
    origin_ip: str | None
    # Null while a session is still running, or when it never started.
    duration_seconds: int | None
    bitstream_count: int
    # How much of the work this board asks for in this mode was actually
    # done. Zero out of zero means the board has no criteria configured -
    # which is every board until an admin adds some, and reads as "not
    # applicable" rather than as a failure.
    objectives_total: int = 0
    objectives_done: int = 0
    objectives_complete: bool = False


class AdminUsagePage(BaseModel):
    total: int
    limit: int
    offset: int
    rows: list[AdminUsageRow]


class AdminUsageDetail(AdminUsageRow):
    """Everything recorded about one session.

    The equivalent of the old panel's log detail page, including its
    "commands and files sent" section - which here means the bitstreams
    the user actually pushed to the board.
    """

    user_agent: str | None
    reservation_date: date | None
    reservation_time: time | None
    hardware_started_at: datetime | None
    weblab_session_started: bool
    groups: list[str]
    bitstreams: list["BitstreamOut"]
    objectives: list["ObjectiveProgressOut"] = []
    # The ordered record of what was done with the board during this
    # session - the "commands sent" view, one row per meaningful action.
    events: list["ReservationEventOut"] = []


# ---- Admin dashboard --------------------------------------------------


class UsagePoint(BaseModel):
    date: date
    count: int


class LabSeries(BaseModel):
    lab_id: int
    lab_name: str
    points: list[UsagePoint]


class HeatmapCell(BaseModel):
    # 0 = Monday, matching Python's date.weekday().
    weekday: int
    hour: int
    count: int


class DurationBucket(BaseModel):
    lower_seconds: int
    upper_seconds: int
    count: int


class LabUsageCount(BaseModel):
    lab_id: int
    lab_name: str
    count: int


class TopUserEntry(BaseModel):
    user_id: int
    username: str
    session_count: int
    total_seconds: int


class GeoCount(BaseModel):
    # ISO 3166-1 alpha-2, or the literal "LOCAL" for sessions driven from
    # inside the lab's own networks - those are real, but they have no
    # country, and placing them on the map would be an invention.
    country_code: str
    count: int


class AdminOverviewOut(BaseModel):
    total_users: int
    total_sessions: int
    sessions_last_7_days: int
    active_now: int
    total_seconds_used: int
    # Sessions per day, for the whole window and per lab - the two series
    # the old home page drew ("Total" plus one line per experiment).
    daily_total: list[UsagePoint]
    daily_by_lab: list[LabSeries]
    heatmap: list[HeatmapCell]
    duration_histogram: list[DurationBucket]
    per_lab: list[LabUsageCount]
    top_users: list[TopUserEntry]
    latest_uses: list[AdminUsageRow]
    # Sessions by country, plus the two things the map must not hide: how
    # many sessions have no recorded origin at all, and whether a lookup
    # database is even installed. Without those, an empty map is
    # indistinguishable from a broken one.
    geo: list[GeoCount]
    geo_unlocated: int
    geo_available: bool


# ---- Bitstream archive ------------------------------------------------


class BitstreamOut(BaseModel):
    id: int
    reservation_id: int
    user_id: int
    username: str
    lab_id: int
    lab_name: str
    filename: str
    sha256: str
    size_bytes: int
    programmed_ok: bool | None
    uploaded_at: datetime
    # False once the row outlives its file (archive pruned, disk failure) -
    # the download button is hidden rather than returning a 404.
    has_file: bool


class BitstreamPage(BaseModel):
    total: int
    limit: int
    offset: int
    rows: list[BitstreamOut]


class CopyUploadOut(BaseModel):
    user_id: int
    username: str
    uploaded_at: datetime


class CopyClusterOut(BaseModel):
    sha256: str
    filename: str
    size_bytes: int
    lab_id: int
    lab_name: str
    uploads: list[CopyUploadOut]


class CopyGraphNode(BaseModel):
    user_id: int
    username: str
    out_degree: int
    in_degree: int


class CopyGraphEdge(BaseModel):
    source_user_id: int
    target_user_id: int
    weight: int


class PlagiarismReportOut(BaseModel):
    clusters: list[CopyClusterOut]
    nodes: list[CopyGraphNode]
    edges: list[CopyGraphEdge]


class SetRoleRequest(BaseModel):
    # Only these two are assignable here: `admin` comes from the email
    # allowlist (see services/admin.py) and granting it through a plain
    # role field would put two sources of truth in conflict.
    role: UserRole

    @field_validator("role")
    @classmethod
    def only_assignable_roles(cls, value: UserRole) -> UserRole:
        if value not in (UserRole.user, UserRole.instructor):
            raise ValueError("Only 'user' and 'instructor' can be assigned here")
        return value


# ---- Completion criteria (what makes a session "done") ----------------


class LabObjectiveCreate(BaseModel):
    lab_id: int
    access_type: ReservationAccessType = ReservationAccessType.demo
    key: str = Field(min_length=1, max_length=50)
    label: str = Field(min_length=1, max_length=200)
    metric: ObjectiveMetric
    # Upper bound is a sanity rail, not a policy: a criterion asking for
    # 500 inferences in a four-minute session would only ever be a typo.
    target: int = Field(default=1, ge=1, le=100)
    order_index: int = Field(default=0, ge=0, le=999)
    is_required: bool = True
    enabled: bool = True


class LabObjectiveUpdate(BaseModel):
    label: str | None = Field(default=None, min_length=1, max_length=200)
    metric: ObjectiveMetric | None = None
    target: int | None = Field(default=None, ge=1, le=100)
    order_index: int | None = Field(default=None, ge=0, le=999)
    is_required: bool | None = None
    enabled: bool | None = None


class LabObjectiveOut(BaseModel):
    id: int
    lab_id: int
    access_type: ReservationAccessType
    key: str
    label: str
    metric: ObjectiveMetric
    target: int
    order_index: int
    is_required: bool
    enabled: bool


class ObjectiveMetricOut(BaseModel):
    """One of the things the portal knows how to observe.

    Sent to the admin UI so the metric field is a menu of what is actually
    measurable rather than free text - a criterion counting something the
    proxy cannot derive would silently never advance.
    """

    metric: ObjectiveMetric
    label: str
    description: str
    # Which boards this metric can ever fire on, for the admin's benefit:
    # asking a Cyclone board for MNIST inferences is a criterion no
    # student could ever meet.
    applies_to: str


class ObjectiveProgressOut(BaseModel):
    key: str
    label: str
    metric: ObjectiveMetric
    target: int
    current: int
    is_required: bool
    done: bool


class SessionProgressOut(BaseModel):
    reservation_id: int
    lab_id: int
    access_type: ReservationAccessType
    objectives: list[ObjectiveProgressOut]
    required_total: int
    required_done: int
    all_required_done: bool
    completed_at: datetime | None
    # Rides along on the poll the in-lab widget already makes rather than
    # getting an endpoint of its own: the script needs both on the same
    # cadence, and a second same-origin poll every few seconds against
    # the same session would buy nothing. Empty for almost every session,
    # since restrictions are opt-in.
    blocked_experiments: list[BlockedExperimentOut] = Field(default_factory=list)


class ReservationEventOut(BaseModel):
    kind: str
    payload: dict
    created_at: datetime


class AnnouncementUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=150)
    body: str | None = Field(default=None, min_length=1)
    is_active: bool | None = None


class AnnouncementOut(BaseModel):
    id: int
    title: str
    body: str
    is_active: bool
    created_at: datetime
    # Never the stored filename itself - just whether GET
    # /announcements/{id}/image has something to serve.
    has_image: bool


class AnnouncementMediaOut(BaseModel):
    """An image dropped into the editor body. The url is what gets written
    into the markdown as ![](url), so it has to be the path the browser can
    fetch later, not the on-disk location."""

    filename: str
    url: str


class EmailSettingsOut(BaseModel):
    """The effective SMTP configuration (an admin-saved DB row overlaid on
    the .env bootstrap defaults) shown in the admin panel. smtp_password is
    deliberately never echoed back - see EmailSettingsUpdate.smtp_password
    for how a save leaves it untouched without needing to resend it."""

    email_enabled: bool
    smtp_host: str
    smtp_port: int
    smtp_mode: Literal["ssl", "starttls", "plain"]
    smtp_username: str
    has_password: bool
    mail_from_email: str
    mail_from_name: str
    # False until an admin saves anything here - lets the UI say "these
    # are your .env defaults" rather than implying they were chosen here.
    is_customized: bool


class EmailSettingsUpdate(BaseModel):
    """A PUT only changes the fields it actually sends (see
    routers/admin_settings.py's use of `exclude_unset`) - flipping just
    email_enabled doesn't require resending host/port/credentials the
    admin never touched. For any field here: omitting it leaves the
    stored value alone, sending it as `null` resets it back to following
    the .env default again, and sending a real (possibly empty) string is
    an explicit override.
    """

    email_enabled: bool | None = None
    smtp_host: str | None = Field(default=None, max_length=255)
    smtp_port: int | None = Field(default=None, ge=1, le=65535)
    smtp_mode: Literal["ssl", "starttls", "plain"] | None = None
    smtp_username: str | None = Field(default=None, max_length=255)
    # A plaintext secret can't be shown back for editing like the other
    # fields - the admin UI only ever sends this when the password input
    # was actually typed into, so day-to-day saves (toggling
    # email_enabled, changing the host) never touch it at all.
    smtp_password: str | None = Field(default=None, max_length=255)
    mail_from_email: str | None = Field(default=None, max_length=255)
    mail_from_name: str | None = Field(default=None, max_length=150)


# Both of these reference a model defined further down the file, so their
# forward references cannot resolve at class-creation time.
GroupDetailOut.model_rebuild()
AdminUsageDetail.model_rebuild()
