"""Which experiments inside a board a person may run.

A layer below services/lab_access.py, and answering a different question.
That one decides who may hold a board at all; this one decides what they
may do once they are holding it. A course can be given the Cyclone and
still be kept off the edge-detection experiment on it - which is the
thing a teaching lab actually asks for, since the boards are shared and
the syllabus is not.

Experiments are deliberately *global*, not per board. The same three
image-processing experiments exist on all three Cyclone boards, so "this
cohort does not do lane detection" has to mean it wherever they go. Tying
a restriction to one board would leave the other two open and read as a
bug.

The catalogue only holds actual course exercises - the graded thing a
student is or isn't allowed to run - not generic board controls like the
drawing pad or the built-in image carousel. Those aren't experiments and
have no reason to be individually withheld, so they were deliberately
left out rather than added as two more rows.

The catalogue is code-defined, for the same reason models.ObjectiveMetric
is: every entry is bound to specific hardware traffic the proxy already
knows how to recognise, and to specific button ids in the lab pages that
CT300 serves. Inventing an experiment means teaching both of those about
it first, which is a code change by definition - so a database table of
admin-invented experiments would only be able to hold rows that do
nothing.

Restrictions *subtract*. Everything is available until someone takes it
away, which is the opposite of how board access works and is deliberate:
a board is a scarce physical resource where "who may hold this" is the
natural question, while an experiment is a capability inside a session
you already have. It also fails safe - adding a new experiment to this
catalogue must not silently remove it from every group that was never
asked about it.
"""

from dataclasses import dataclass, field

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.models import ExperimentRestriction, User, UserRole
from app.services.groups import quota_group_ids


@dataclass(frozen=True)
class Experiment:
    key: str
    name: str
    description: str
    # Hardware actions this experiment is performed by. These are the
    # paths nginx routes through routers/hardware_proxy.py, which is what
    # makes a restriction enforceable rather than cosmetic - see
    # deploy/nginx-fpga-remote-lab.conf.j2 for the whitelist they come
    # from. An experiment with no actions here could only ever be a
    # greyed-out button, so there are none.
    actions: tuple[str, ...]
    # Element ids of the controls that start it, in the lab pages served
    # by CT300 (arty_lab_overlay and c_x_lab_overlay). Sent to the
    # injected script so it can disable them; the ids are stable and
    # load-bearing - the overlays' own JS looks them up by id and would
    # null-crash without them, which is what makes them safe to key on
    # from outside.
    button_ids: tuple[str, ...] = field(default_factory=tuple)
    # Rough note about where it shows up, for the admin list only.
    boards: str = ""


CATALOGUE: tuple[Experiment, ...] = (
    Experiment(
        key="invert",
        name="Experiment 1: Inverting Signals",
        description="Programs the invert bitstream and shows the inverted picture.",
        actions=("prog_invert",),
        button_ids=("bitfile1_button",),
        boards="Cyclone 10 / IV / V",
    ),
    Experiment(
        key="sharpen",
        name="Experiment 2: Sharpening Filter",
        description="Programs the sharpening filter bitstream.",
        actions=("prog_filter",),
        button_ids=("bitfile2_button",),
        boards="Cyclone 10 / IV / V",
    ),
    Experiment(
        key="edge",
        name="Experiment 3: Lane Detection",
        description="Programs the edge/lane detection bitstream.",
        actions=("prog_edge",),
        button_ids=("bitfile3_button",),
        boards="Cyclone 10 / IV / V",
    ),
    Experiment(
        key="mnist",
        name="MNIST digit recognition",
        description="Sends the selected image to the board and reads back the digit it recognised.",
        # read_leds is deliberately absent. It is the shared result poll,
        # not an experiment: blocking it would stop every *permitted*
        # experiment from ever showing its result.
        actions=("send_current_image",),
        button_ids=("start_experiment_button",),
        boards="Arty Z7",
    ),
)

BY_KEY: dict[str, Experiment] = {experiment.key: experiment for experiment in CATALOGUE}

# Reverse index, built once. An action appears under exactly one
# experiment - two experiments sharing a programming path would make
# "which one was blocked" unanswerable.
EXPERIMENT_BY_ACTION: dict[str, Experiment] = {
    action: experiment for experiment in CATALOGUE for action in experiment.actions
}


def blocked_keys(db: Session, user: User) -> set[str]:
    """Experiment keys this user may not run.

    Group restrictions are collected from the user's own groups *and
    their ancestors* - the same direction quotas inherit in
    services/quota.py, so a restriction placed on the umbrella course
    reaches every term underneath it rather than having to be repeated.
    """
    # Exempt for the same reason they bypass board restrictions: an admin
    # has to be able to try the thing they just turned off, and a
    # restriction configured blind is worse than none.
    if user.role is UserRole.admin:
        return set()

    group_ids = quota_group_ids(db, user.id)
    conditions = [ExperimentRestriction.user_id == user.id]
    if group_ids:
        conditions.append(ExperimentRestriction.group_id.in_(group_ids))

    keys = set(
        db.scalars(select(ExperimentRestriction.experiment_key).where(or_(*conditions))).all()
    )
    # A key left over from an experiment that has since been removed from
    # the catalogue is dropped rather than reported: it can block nothing
    # (no action maps to it any more) and would otherwise show up in the
    # UI as a restriction on something that no longer exists.
    return {key for key in keys if key in BY_KEY}


def restriction_reason(db: Session, user: User, key: str) -> str | None:
    """The note an admin left when withholding this experiment, if any.

    A personal restriction wins over a group one when both exist: it is
    the more specific statement about this person, and the more likely to
    say something they can act on.
    """
    group_ids = quota_group_ids(db, user.id)
    conditions = [ExperimentRestriction.user_id == user.id]
    if group_ids:
        conditions.append(ExperimentRestriction.group_id.in_(group_ids))
    rows = db.scalars(
        select(ExperimentRestriction).where(
            ExperimentRestriction.experiment_key == key, or_(*conditions)
        )
    ).all()
    for row in sorted(rows, key=lambda r: r.user_id is None):
        if row.reason:
            return row.reason
    return None


def denial_reason(db: Session, user: User, experiment: Experiment) -> str:
    """What to tell someone who tried a withheld experiment.

    Names the experiment, since they can see perfectly well which button
    they pressed, but says nothing about which group carries the
    restriction - that would leak the shape of other people's enrolment
    to anyone willing to click a disabled button.
    """
    note = restriction_reason(db, user, experiment.key)
    base = f'"{experiment.name}" is not part of your course.'
    return f"{base} {note}" if note else f"{base} Ask your instructor if you need it."


def blocked_for_action(db: Session, user: User, action: str) -> Experiment | None:
    """The experiment standing in the way of this action, if any.

    None both for an action that belongs to no experiment (most of them -
    /status, /video_feed, the result poll) and for one the user is
    allowed. Callers treat both the same way: let it through.
    """
    experiment = EXPERIMENT_BY_ACTION.get(action)
    if experiment is None:
        return None
    return experiment if experiment.key in blocked_keys(db, user) else None
