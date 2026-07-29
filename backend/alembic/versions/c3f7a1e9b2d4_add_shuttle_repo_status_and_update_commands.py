"""add shuttle repo status and update commands

Backs the Fleet page's remote-update feature: a cache of how far each
shuttle's managed git repos are behind GitHub, and a queue of update
commands an admin has asked a shuttle's agent to run.

Revision ID: c3f7a1e9b2d4
Revises: aab02e310ec9
Create Date: 2026-07-29 12:30:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c3f7a1e9b2d4'
down_revision: Union[str, None] = 'aab02e310ec9'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "shuttle_repo_statuses",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("shuttle_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("current_commit", sa.String(length=64), nullable=True),
        sa.Column("remote_commit", sa.String(length=64), nullable=True),
        sa.Column("commits_behind", sa.Integer(), nullable=True),
        sa.Column("error", sa.String(length=500), nullable=True),
        sa.Column("checked_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["shuttle_id"], ["shuttles.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("shuttle_id", "name", name="uq_shuttle_repo_status"),
    )

    # No separate update_status.create() call: op.create_table() below
    # already creates an Enum-typed column's PostgreSQL type as part of
    # creating the table (SQLAlchemy fires this from the table's own
    # before_create event). A prior version of this migration also called
    # .create(checkfirst=True) explicitly first - checkfirst doesn't save
    # it, because the type doesn't yet exist to check for at that point;
    # it then reliably collided with create_table's own creation moments
    # later ("type already exists"), on every single run.
    update_status = sa.Enum("pending", "running", "succeeded", "failed", name="shuttleupdatestatus")
    op.create_table(
        "shuttle_update_commands",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("shuttle_id", sa.Integer(), nullable=False),
        sa.Column("repo_name", sa.String(length=64), nullable=False),
        sa.Column("status", update_status, nullable=False, server_default="pending"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("created_by_user_id", sa.Integer(), nullable=True),
        sa.Column("sent_at", sa.DateTime(), nullable=True),
        sa.Column("completed_at", sa.DateTime(), nullable=True),
        sa.Column("output_tail", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["created_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["shuttle_id"], ["shuttles.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_shuttle_update_commands_shuttle_id", "shuttle_update_commands", ["shuttle_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_shuttle_update_commands_shuttle_id", table_name="shuttle_update_commands")
    op.drop_table("shuttle_update_commands")
    sa.Enum(name="shuttleupdatestatus").drop(op.get_bind(), checkfirst=True)
    op.drop_table("shuttle_repo_statuses")
