"""Repo status tracking and the update-command queue for the fleet.

The master never connects to a shuttle - every shuttle only ever connects
out, on an interval, to POST /inventory/report (see routers/inventory.py).
An admin clicking Update on the Fleet page therefore cannot reach the
agent directly; the instruction is queued here as a ShuttleUpdateCommand
row and rides inside the RESPONSE to that shuttle's own next report
(pending_commands_for). The agent's later report carries the result back
(apply_update_results), which is what actually resolves the row.

Three states an admin cares about, derived rather than stored as a single
field, because they come from two different tables that update at
different times:
  * nothing queued            -> no ShuttleUpdateCommand row at all
  * queued but not yet sent   -> status=pending, sent_at=None
  * sent, waiting on the agent -> status=running, sent_at set
  * done                      -> status=succeeded/failed, completed_at set
"""

from __future__ import annotations

import logging
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Shuttle, ShuttleRepoStatus, ShuttleUpdateCommand, ShuttleUpdateStatus
from app.schemas import AgentCommandOut, AgentRepoStatus, AgentUpdateResult, ShuttleRepoStatusOut

logger = logging.getLogger("fpga_remote_lab")

# A command handed to an agent that never reports back (a crashed update,
# a shuttle that went offline mid-run) must not sit as "running" forever -
# past this age it is surfaced as failed so an admin can retry rather
# than staring at a spinner that will never resolve.
_STALE_RUNNING_MINUTES = 30

# Stands in for output on a command that was timed out rather than
# answered - there is no real output to show, and "failed" with an empty
# log would read as though the shuttle reported an empty failure.
_STALE_RUNNING_MESSAGE = (
    f"No result came back from the shuttle within {_STALE_RUNNING_MINUTES} minutes. "
    "The agent may have restarted, gone offline, or died mid-update; the pull itself "
    "may or may not have been applied. Check the repo status above before retrying."
)


def upsert_repo_statuses(db: Session, shuttle: Shuttle, repos: list[AgentRepoStatus]) -> None:
    """Overwrite this shuttle's cached status for each reported repo.

    A cache, not a log - see models.ShuttleRepoStatus - so this always
    replaces rather than appends. Does not commit; the caller (ingest())
    owns the transaction alongside the rest of the report.
    """
    if not repos:
        return

    existing = {
        row.name: row
        for row in db.scalars(
            select(ShuttleRepoStatus).where(ShuttleRepoStatus.shuttle_id == shuttle.id)
        ).all()
    }

    for reported in repos:
        row = existing.get(reported.name)
        if row is None:
            row = ShuttleRepoStatus(shuttle_id=shuttle.id, name=reported.name)
            db.add(row)
        row.current_commit = reported.current_commit
        row.remote_commit = reported.remote_commit
        row.commits_behind = reported.commits_behind
        row.error = reported.error
        # The agent's own check time, not "now" - a status carried
        # unchanged across several report cycles (see the
        # repo_check_interval_seconds gap on the agent side) should keep
        # showing when it was actually last verified, not silently
        # advance every few seconds along with the report itself.
        try:
            row.checked_at = datetime.fromisoformat(reported.checked_at)
        except ValueError:
            row.checked_at = datetime.utcnow()


def apply_update_results(db: Session, shuttle: Shuttle, results: list[AgentUpdateResult]) -> None:
    """Resolve whichever ShuttleUpdateCommand rows these results answer.

    Matched by id, not by (shuttle, repo_name): an agent could in
    principle report a result for a command this master no longer
    recognises (e.g. the row was deleted) - looked up defensively and
    simply skipped rather than raising, since a report must never fail
    outright over a command bookkeeping mismatch.
    """
    for result in results:
        command = db.get(ShuttleUpdateCommand, result.command_id)
        if command is None or command.shuttle_id != shuttle.id:
            logger.warning(
                "shuttle %d reported a result for unknown/foreign command %d - ignoring",
                shuttle.id, result.command_id,
            )
            continue
        command.status = (
            ShuttleUpdateStatus.succeeded if result.status == "succeeded" else ShuttleUpdateStatus.failed
        )
        command.completed_at = datetime.utcnow()
        command.output_tail = result.output_tail


def pending_commands_for(db: Session, shuttle: Shuttle) -> list[AgentCommandOut]:
    """Commands to hand this shuttle's agent in its report response.

    Flips each to 'running' the moment it is included here (not left
    'pending') - the agent's regular report interval can be sub-second,
    and offering the same still-pending row again on the very next tick
    before the agent has even started it would just invite the agent to
    (harmlessly, but pointlessly) de-duplicate on its own side instead of
    the master doing it once, here.
    """
    rows = db.scalars(
        select(ShuttleUpdateCommand).where(
            ShuttleUpdateCommand.shuttle_id == shuttle.id,
            ShuttleUpdateCommand.status == ShuttleUpdateStatus.pending,
        )
    ).all()
    if not rows:
        return []

    now = datetime.utcnow()
    commands = []
    for row in rows:
        row.status = ShuttleUpdateStatus.running
        row.sent_at = now
        commands.append(AgentCommandOut(id=row.id, repo=row.repo_name))
    return commands


def create_update_command(
    db: Session, shuttle: Shuttle, repo_name: str, admin_user_id: int
) -> ShuttleUpdateCommand:
    """Queue an update. Raises ValueError if one is already in flight for
    this repo - the Fleet page's Update button is disabled in that state
    too, but the check is enforced here since that's the guarantee that
    actually matters (a second admin, or a stale tab, must not be able to
    queue a concurrent rebuild of the same repo)."""
    existing = db.scalar(
        select(ShuttleUpdateCommand).where(
            ShuttleUpdateCommand.shuttle_id == shuttle.id,
            ShuttleUpdateCommand.repo_name == repo_name,
            ShuttleUpdateCommand.status.in_(
                [ShuttleUpdateStatus.pending, ShuttleUpdateStatus.running]
            ),
        )
    )
    if existing is not None and not _is_stale_running(existing):
        raise ValueError(f"An update for {repo_name!r} on this shuttle is already in progress")

    command = ShuttleUpdateCommand(
        shuttle_id=shuttle.id, repo_name=repo_name, created_by_user_id=admin_user_id
    )
    db.add(command)
    db.commit()
    db.refresh(command)
    return command


def _is_stale_running(command: ShuttleUpdateCommand) -> bool:
    if command.status != ShuttleUpdateStatus.running or command.sent_at is None:
        return False
    age_minutes = (datetime.utcnow() - command.sent_at).total_seconds() / 60
    return age_minutes > _STALE_RUNNING_MINUTES


def repo_statuses_for(db: Session, shuttle: Shuttle) -> list[ShuttleRepoStatusOut]:
    """What the Fleet page shows for one shuttle: the latest check per
    repo, annotated with whatever command (if any) is currently pending
    or running for it. A stale 'running' row (see _is_stale_running) is
    surfaced as failed rather than left spinning forever."""
    status_rows = db.scalars(
        select(ShuttleRepoStatus)
        .where(ShuttleRepoStatus.shuttle_id == shuttle.id)
        .order_by(ShuttleRepoStatus.name)
    ).all()

    # Every command, not just in-flight ones: the most recent one per repo
    # is shown regardless of whether it finished, so an admin refreshing
    # right after an update completes still sees "succeeded"/"failed"
    # rather than the status quietly reverting to blank the instant the
    # agent's result lands.
    command_rows = db.scalars(
        select(ShuttleUpdateCommand)
        .where(ShuttleUpdateCommand.shuttle_id == shuttle.id)
        .order_by(ShuttleUpdateCommand.created_at.desc())
    ).all()
    latest_command_by_repo = {}
    for row in command_rows:
        latest_command_by_repo.setdefault(row.repo_name, row)

    results = []
    for row in status_rows:
        command = latest_command_by_repo.get(row.name)
        update_status = None
        update_output = None
        update_finished_at = None
        if command is not None:
            stale = _is_stale_running(command)
            update_status = "failed" if stale else command.status.value
            update_output = (
                _STALE_RUNNING_MESSAGE if stale and not command.output_tail else command.output_tail
            )
            update_finished_at = command.completed_at
        results.append(
            ShuttleRepoStatusOut(
                name=row.name,
                current_commit=row.current_commit,
                remote_commit=row.remote_commit,
                commits_behind=row.commits_behind,
                error=row.error,
                checked_at=row.checked_at,
                update_status=update_status,
                update_output=update_output,
                update_finished_at=update_finished_at,
            )
        )
    return results
