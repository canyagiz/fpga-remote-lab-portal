"""add session completion objectives

Revision ID: e5b7c1d3a9f2
Revises: a22514ad14da
Create Date: 2026-07-27 17:00:00.000000

Until now a reservation only recorded that it closed cleanly, so a
one-second session and a full walkthrough both read as "completed". This
adds the three pieces needed to tell them apart: the criteria themselves
(lab_objectives, editable by an admin), the raw record of what the user
did with the board (reservation_events), and the derived tally carried on
the reservation itself.

Existing reservations are backfilled with an empty tally and a null
completion stamp - honest, since nothing was ever measured for them, and
the usage log renders that as "no criteria" rather than as a failure.

The Arty Z7 demo criteria are seeded here so the feature is live on the
board it was designed against; every other lab starts with no criteria at
all and therefore behaves exactly as it did before.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = 'e5b7c1d3a9f2'
down_revision: Union[str, None] = 'a22514ad14da'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


METRICS = (
    "inference_completed",
    "inference_custom_drawing",
    "drawing_created",
    "bitstream_programmed_ok",
    "experiment_programmed",
    "images_visited",
)

# (key, label, metric, target, order_index, is_required)
ARTY_DEMO_OBJECTIVES = (
    (
        "inferences",
        "Run at least 5 inferences on the FPGA",
        "inference_completed",
        5,
        1,
        True,
    ),
    (
        "own_digits",
        "At least 2 of them on a digit you drew yourself",
        "inference_custom_drawing",
        2,
        2,
        True,
    ),
    (
        "drawing",
        "Draw at least one digit of your own",
        "drawing_created",
        1,
        3,
        False,
    ),
)


def upgrade() -> None:
    bind = op.get_bind()

    # Created explicitly rather than left to create_table: on Postgres the
    # type must exist before a column can reference it, and doing it here
    # (checkfirst) keeps a re-run idempotent. reservationaccesstype is NOT
    # created - it already exists from c7a2f4d9e1b3 - so the column below
    # borrows it by name.
    if bind.dialect.name == "postgresql":
        # Both types are created (or not) explicitly here, and both column
        # definitions below then say create_type=False. Without that flag
        # create_table emits its own CREATE TYPE per enum column, which
        # fails on the type we just made and on reservationaccesstype,
        # which has existed since c7a2f4d9e1b3.
        sa.Enum(*METRICS, name="objectivemetric").create(bind, checkfirst=True)
        metric = postgresql.ENUM(*METRICS, name="objectivemetric", create_type=False)
        access_type = postgresql.ENUM(
            "demo", "lab", name="reservationaccesstype", create_type=False
        )
    else:
        metric = sa.Enum(*METRICS, name="objectivemetric")
        access_type = sa.Enum("demo", "lab", name="reservationaccesstype")

    op.create_table(
        "lab_objectives",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("lab_id", sa.Integer(), nullable=False),
        sa.Column("access_type", access_type, nullable=False, server_default="demo"),
        sa.Column("key", sa.String(length=50), nullable=False),
        sa.Column("label", sa.String(length=200), nullable=False),
        sa.Column("metric", metric, nullable=False),
        sa.Column("target", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("order_index", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("is_required", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["lab_id"], ["labs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("lab_id", "access_type", "key", name="uq_lab_objective_key"),
    )
    op.create_index(op.f("ix_lab_objectives_lab_id"), "lab_objectives", ["lab_id"])

    op.create_table(
        "reservation_events",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("reservation_id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=50), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["reservation_id"], ["reservations.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_reservation_events_reservation_id"), "reservation_events", ["reservation_id"]
    )
    # The timeline view reads a session's events in order, and the only
    # other access pattern is by reservation - so these two indexes are
    # the whole story for this table.
    op.create_index(op.f("ix_reservation_events_created_at"), "reservation_events", ["created_at"])

    op.add_column(
        "reservations",
        sa.Column("objectives_state", sa.JSON(), nullable=False, server_default="{}"),
    )
    op.add_column(
        "reservations",
        sa.Column("objectives_completed_at", sa.DateTime(), nullable=True),
    )

    # Seeded by lab *name* rather than id: ids are assigned by whichever
    # order labs.yaml was first seeded in and are not guaranteed to match
    # across deployments. A deployment without this lab simply gets no
    # rows, which is the correct outcome.
    lab_id = bind.execute(
        sa.text("SELECT id FROM labs WHERE name = :name"), {"name": "Arty Z7 Lab"}
    ).scalar()
    if lab_id is not None:
        for key, label, metric_value, target, order_index, is_required in ARTY_DEMO_OBJECTIVES:
            bind.execute(
                sa.text(
                    "INSERT INTO lab_objectives "
                    "(lab_id, access_type, key, label, metric, target, order_index, "
                    " is_required, enabled, created_at) "
                    "VALUES (:lab_id, 'demo', :key, :label, :metric, :target, :order_index, "
                    " :is_required, true, now())"
                ),
                {
                    "lab_id": lab_id,
                    "key": key,
                    "label": label,
                    "metric": metric_value,
                    "target": target,
                    "order_index": order_index,
                    "is_required": is_required,
                },
            )


def downgrade() -> None:
    op.drop_column("reservations", "objectives_completed_at")
    op.drop_column("reservations", "objectives_state")
    op.drop_index(op.f("ix_reservation_events_created_at"), table_name="reservation_events")
    op.drop_index(
        op.f("ix_reservation_events_reservation_id"), table_name="reservation_events"
    )
    op.drop_table("reservation_events")
    op.drop_index(op.f("ix_lab_objectives_lab_id"), table_name="lab_objectives")
    op.drop_table("lab_objectives")
    # objectivemetric is ours alone, so it goes with the tables that used
    # it. reservationaccesstype is left in place - reservations still use
    # it and it was never this migration's to create.
    sa.Enum(name="objectivemetric").drop(op.get_bind(), checkfirst=True)
