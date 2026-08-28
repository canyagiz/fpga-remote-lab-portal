"""Turning a stream of hardware requests into a measure of the work done.

The portal used to know only that a session opened and closed. Everything
a student actually does happens in the lab page served by the hardware
host, so the only place the portal can observe that work without owning
that page is the hop the traffic already makes through it: a small set of
"meaningful action" requests is routed via routers/hardware_proxy.py,
which hands each one here before forwarding it to the board.

Counting here rather than in the browser is deliberate. A tally the page
reports could be typed into a console; a tally derived from the requests
that reached the board can only be produced by driving the board.

Two things in this module are subtler than they look:

  * An inference is counted on the *transition* of read_leds'
    `result_ready` from false to true. The lab page polls that endpoint
    while it waits and keeps polling after the answer arrives (until the
    user presses Reset), so counting replies that say "ready" would score
    one inference dozens of times.
  * Image navigation replies carry no index, so distinctness is measured
    against a virtual cursor kept here (next +1, last -1, home to 0, end
    to the far end). Bouncing next/last between the same two images
    therefore cannot satisfy "look at three different images".
"""

import logging
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    LabObjective,
    ObjectiveMetric,
    Reservation,
    ReservationAccessType,
    ReservationEvent,
)

logger = logging.getLogger("fpga_remote_lab")

# The hardware paths worth observing. Anything not listed here is still
# forwarded normally - it is simply not recorded. Two paths are kept out
# on purpose: /video_feed is an endless MJPEG stream (buffering it would
# break the live video), and /status is a per-second countdown poll that
# says nothing about what the user did.
TRACKED_ACTIONS = (
    "read_leds",
    "send_current_image",
    "draw_image",
    "use_drawing",
    "prog_invert",
    "prog_filter",
    "prog_edge",
    "img_home",
    "img_next",
    "img_last",
    "img_end",
)

# Which pre-built Cyclone experiment each programming path stands for.
_EXPERIMENT_BY_ACTION = {
    "prog_invert": "invert",
    "prog_filter": "filter",
    "prog_edge": "edge",
}

# Where the carousel cursor lands for the absolute moves. "end" is a
# sentinel rather than a real index because the number of images is a
# property of the board's own image set, which the portal never sees - it
# only has to be a position that is not 0 and not reachable by counting.
_IMAGE_HOME = 0
_IMAGE_END = -1


def _blank_state() -> dict:
    return {
        "counts": {},
        # Last read_leds `result_ready` we saw, for transition detection.
        "leds_ready": False,
        # Whether the image currently loaded on the board is one the user
        # drew, decided by the last send_current_image / use_drawing.
        "pending_custom": False,
        "experiments": [],
        "image_positions": [],
        "image_cursor": _IMAGE_HOME,
    }


def _state_of(reservation: Reservation) -> dict:
    state = _blank_state()
    stored = reservation.objectives_state or {}
    if isinstance(stored, dict):
        state.update(stored)
    # Copied, never mutated in place: a JSON column that is edited through
    # its own reference is not detected as changed by SQLAlchemy and would
    # silently never be written back.
    state["counts"] = dict(state.get("counts") or {})
    state["experiments"] = list(state.get("experiments") or [])
    state["image_positions"] = list(state.get("image_positions") or [])
    return state


def _bump(state: dict, metric: ObjectiveMetric, amount: int = 1) -> None:
    counts = state["counts"]
    counts[metric.value] = counts.get(metric.value, 0) + amount


def objectives_for(
    db: Session, lab_id: int, access_type: ReservationAccessType
) -> list[LabObjective]:
    """The enabled criteria for one board in one mode, in display order."""
    return list(
        db.scalars(
            select(LabObjective)
            .where(
                LabObjective.lab_id == lab_id,
                LabObjective.access_type == access_type,
                LabObjective.enabled.is_(True),
            )
            .order_by(LabObjective.order_index, LabObjective.id)
        )
    )


def _apply(state: dict, action: str, request_data: dict, response_data: dict) -> tuple[bool, dict]:
    """Fold one observed action into the tally.

    Returns (worth_recording, event payload). Not every tracked request is
    worth a row: a read_leds poll that reports the same result as the last
    one is noise, and a live session polls it several times a second.
    """
    if action == "read_leds":
        ready = bool(response_data.get("result_ready"))
        was_ready = bool(state.get("leds_ready"))
        state["leds_ready"] = ready
        if not (ready and not was_ready):
            return False, {}
        _bump(state, ObjectiveMetric.inference_completed)
        custom = bool(state.get("pending_custom"))
        if custom:
            _bump(state, ObjectiveMetric.inference_custom_drawing)
        return True, {"digit": response_data.get("digit"), "custom": custom}

    if action == "send_current_image":
        custom = bool(request_data.get("custom"))
        state["pending_custom"] = custom
        # A new image on the board means the previous result is stale; the
        # next ready flag is a new inference, not the old one still shown.
        state["leds_ready"] = False
        payload = {"custom": custom}
        if custom:
            payload["custom_index"] = request_data.get("custom_index")
        else:
            payload["image_no"] = request_data.get("image_no")
        return True, payload

    if action == "draw_image":
        if response_data.get("error"):
            return False, {}
        _bump(state, ObjectiveMetric.drawing_created)
        return True, {"index": response_data.get("index")}

    if action == "use_drawing":
        if response_data.get("error"):
            return False, {}
        # Authoritative only until the next send_current_image, which
        # carries the flag the board actually acts on.
        state["pending_custom"] = True
        return True, {}

    if action in _EXPERIMENT_BY_ACTION:
        name = _EXPERIMENT_BY_ACTION[action]
        if name not in state["experiments"]:
            state["experiments"].append(name)
            state["counts"][ObjectiveMetric.experiment_programmed.value] = len(
                state["experiments"]
            )
        return True, {"experiment": name}

    if action in ("img_home", "img_next", "img_last", "img_end"):
        cursor = state.get("image_cursor", _IMAGE_HOME)
        if action == "img_home":
            cursor = _IMAGE_HOME
        elif action == "img_end":
            cursor = _IMAGE_END
        elif action == "img_next":
            cursor = _IMAGE_HOME if cursor == _IMAGE_END else cursor + 1
        else:
            cursor = _IMAGE_HOME if cursor == _IMAGE_END else cursor - 1
        state["image_cursor"] = cursor
        if cursor not in state["image_positions"]:
            state["image_positions"].append(cursor)
            state["counts"][ObjectiveMetric.images_visited.value] = len(
                state["image_positions"]
            )
        return True, {"cursor": cursor}

    return False, {}


def _refresh_completion(db: Session, reservation: Reservation, state: dict) -> None:
    """Stamp the moment every required criterion is first satisfied."""
    if reservation.objectives_completed_at is not None:
        return
    objectives = objectives_for(db, reservation.lab_id, reservation.access_type)
    required = [o for o in objectives if o.is_required]
    if not required:
        return
    counts = state["counts"]
    if all(counts.get(o.metric.value, 0) >= o.target for o in required):
        reservation.objectives_completed_at = datetime.utcnow()


def record_action(
    db: Session,
    reservation: Reservation,
    action: str,
    request_data: dict | None = None,
    response_data: dict | None = None,
) -> None:
    """Fold one observed hardware action into a session's progress.

    Never raises. This runs on the path of a request the user is waiting
    on to drive real hardware - a bookkeeping failure must cost them a
    tally, never the action itself (the same rule services/bitstreams.py
    follows for the archive).
    """
    try:
        state = _state_of(reservation)
        worth_recording, payload = _apply(state, action, request_data or {}, response_data or {})
        if not worth_recording:
            # State can still have moved (a poll that flipped back to
            # not-ready), so it is written back even when no row is added.
            reservation.objectives_state = state
            db.commit()
            return
        db.add(ReservationEvent(reservation_id=reservation.id, kind=action, payload=payload))
        reservation.objectives_state = state
        _refresh_completion(db, reservation, state)
        db.commit()
    except Exception:
        logger.exception("Could not record objective progress for reservation %s", reservation.id)
        db.rollback()


def record_bitstream_programmed(db: Session, reservation: Reservation, programmed_ok: bool) -> None:
    """Lab mode's one criterion: a bitstream the board confirmed it ran.

    Fed from the upload proxy, which already learns this from the hardware
    host's reply - see routers/hardware_proxy.py.
    """
    try:
        state = _state_of(reservation)
        if programmed_ok:
            _bump(state, ObjectiveMetric.bitstream_programmed_ok)
        db.add(
            ReservationEvent(
                reservation_id=reservation.id,
                kind="upload_bitstream",
                payload={"programmed_ok": programmed_ok},
            )
        )
        reservation.objectives_state = state
        _refresh_completion(db, reservation, state)
        db.commit()
    except Exception:
        logger.exception("Could not record bitstream objective for reservation %s", reservation.id)
        db.rollback()


def progress_for(db: Session, reservation: Reservation) -> dict:
    """The full progress payload for one session.

    A lab with no criteria returns an empty list, which is what tells the
    in-lab widget to render nothing at all and the usage log to show a
    dash instead of a score.
    """
    # Arty's Image Processing Demo books under the same "demo" access_type
    # as its plain MNIST demo (see routers/labs.py's "imgproc" view), so
    # objectives_for's (lab_id, access_type) lookup alone can't tell them
    # apart - without this, the MNIST inference criteria ("run 5
    # inferences", "draw a digit") would show up on a page that has
    # neither a drawing canvas nor an inference button. requested_view is
    # the one thing that does distinguish them.
    if reservation.requested_view == "imgproc":
        objectives = []
    else:
        objectives = objectives_for(db, reservation.lab_id, reservation.access_type)
    counts = (reservation.objectives_state or {}).get("counts") or {}
    items = []
    for objective in objectives:
        current = int(counts.get(objective.metric.value, 0))
        items.append(
            {
                "key": objective.key,
                "label": objective.label,
                "metric": objective.metric.value,
                "target": objective.target,
                # Capped for display: "7/5 done" reads like a bug, and the
                # raw count is still in objectives_state for anyone
                # auditing.
                "current": min(current, objective.target),
                "is_required": objective.is_required,
                "done": current >= objective.target,
            }
        )
    required = [i for i in items if i["is_required"]]
    return {
        "reservation_id": reservation.id,
        "lab_id": reservation.lab_id,
        "access_type": reservation.access_type.value,
        "objectives": items,
        "required_total": len(required),
        "required_done": len([i for i in required if i["done"]]),
        "all_required_done": bool(required) and all(i["done"] for i in required),
        "completed_at": reservation.objectives_completed_at,
    }


def summaries_for(db: Session, reservations: list[Reservation]) -> dict[int, dict]:
    """Compact per-reservation scores for a page of the usage log.

    One query for every criterion in play instead of one per row - the log
    routinely shows fifty sessions across a handful of boards.
    """
    if not reservations:
        return {}
    lab_ids = {r.lab_id for r in reservations}
    rows = db.scalars(
        select(LabObjective).where(
            LabObjective.lab_id.in_(lab_ids), LabObjective.enabled.is_(True)
        )
    )
    by_lab_mode: dict[tuple[int, ReservationAccessType], list[LabObjective]] = {}
    for objective in rows:
        by_lab_mode.setdefault((objective.lab_id, objective.access_type), []).append(objective)

    summaries: dict[int, dict] = {}
    for reservation in reservations:
        objectives = by_lab_mode.get((reservation.lab_id, reservation.access_type), [])
        required = [o for o in objectives if o.is_required]
        if not required:
            summaries[reservation.id] = {
                "required_total": 0,
                "required_done": 0,
                "all_required_done": False,
                "completed_at": None,
            }
            continue
        counts = (reservation.objectives_state or {}).get("counts") or {}
        done = len([o for o in required if int(counts.get(o.metric.value, 0)) >= o.target])
        summaries[reservation.id] = {
            "required_total": len(required),
            "required_done": done,
            "all_required_done": done == len(required),
            "completed_at": reservation.objectives_completed_at,
        }
    return summaries
