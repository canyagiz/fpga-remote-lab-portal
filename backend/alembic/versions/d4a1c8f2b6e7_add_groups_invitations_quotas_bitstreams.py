"""groups, invitations, quotas, bitstream archive, session origin

Brings the portal up to what the old WebLab admin panel could express:
cohorts (groups) with an instructor role and invitation links, per-group
time/priority quotas on a lab, an archive of the bitstreams users
actually programmed, and the origin of each session.

Revision ID: d4a1c8f2b6e7
Revises: c7a2f4d9e1b3
Create Date: 2026-07-27 13:10:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'd4a1c8f2b6e7'
down_revision: Union[str, None] = 'c7a2f4d9e1b3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()

    # ---- instructor role -------------------------------------------
    # Postgres enums are types, not check constraints, so a new member has
    # to be added to the type itself. Allowed inside a transaction since
    # PG 12 as long as the new value is not *used* in the same
    # transaction - nothing here writes it. SQLite (the test database)
    # stores enums as plain VARCHAR and needs no equivalent.
    if bind.dialect.name == "postgresql":
        op.execute("ALTER TYPE userrole ADD VALUE IF NOT EXISTS 'instructor'")

    # ---- session origin --------------------------------------------
    # Nullable with no backfill: every reservation that already exists was
    # made before this was recorded, and inventing a value for them would
    # be worse than an honest blank in the usage log.
    op.add_column("reservations", sa.Column("origin_ip", sa.String(length=45), nullable=True))
    op.add_column("reservations", sa.Column("user_agent", sa.String(length=500), nullable=True))

    # ---- groups -----------------------------------------------------
    op.create_table(
        "groups",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=150), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("parent_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["parent_id"], ["groups.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_groups_name_lower", "groups", [sa.text("lower(name)")], unique=True
    )

    op.create_table(
        "user_groups",
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("group_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["group_id"], ["groups.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("user_id", "group_id"),
    )

    op.create_table(
        "group_instructors",
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("group_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["group_id"], ["groups.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("user_id", "group_id"),
    )

    # ---- invitations ------------------------------------------------
    op.create_table(
        "invitations",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("token", sa.String(length=64), nullable=False),
        sa.Column("group_id", sa.Integer(), nullable=False),
        sa.Column("created_by_user_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=True),
        sa.Column("max_uses", sa.Integer(), nullable=True),
        sa.Column("uses_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("allow_register", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.ForeignKeyConstraint(["created_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["group_id"], ["groups.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_invitations_token", "invitations", ["token"], unique=True)

    op.create_table(
        "invitation_redemptions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("invitation_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("redeemed_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["invitation_id"], ["invitations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("invitation_id", "user_id", name="uq_invitation_redemption"),
    )
    op.create_index(
        "ix_invitation_redemptions_invitation_id",
        "invitation_redemptions",
        ["invitation_id"],
    )

    # ---- bitstream archive ------------------------------------------
    op.create_table(
        "uploaded_bitstreams",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("reservation_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("lab_id", sa.Integer(), nullable=False),
        sa.Column("filename", sa.String(length=255), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("stored_path", sa.String(length=500), nullable=True),
        sa.Column("programmed_ok", sa.Boolean(), nullable=True),
        sa.Column("uploaded_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["lab_id"], ["labs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["reservation_id"], ["reservations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_uploaded_bitstreams_reservation_id", "uploaded_bitstreams", ["reservation_id"])
    op.create_index("ix_uploaded_bitstreams_user_id", "uploaded_bitstreams", ["user_id"])
    # The copy report groups on this column and nothing else, so it is the
    # one index that decides whether that page is instant or a table scan.
    op.create_index("ix_uploaded_bitstreams_sha256", "uploaded_bitstreams", ["sha256"])

    # ---- quotas ------------------------------------------------------
    op.create_table(
        "group_lab_permissions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("group_id", sa.Integer(), nullable=False),
        sa.Column("lab_id", sa.Integer(), nullable=False),
        sa.Column("time_allowed_seconds", sa.Integer(), nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False, server_default="5"),
        sa.Column(
            "initialization_in_accounting",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
        sa.ForeignKeyConstraint(["group_id"], ["groups.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["lab_id"], ["labs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("group_id", "lab_id", name="uq_group_lab_permission"),
    )
    op.create_index("ix_group_lab_permissions_group_id", "group_lab_permissions", ["group_id"])
    op.create_index("ix_group_lab_permissions_lab_id", "group_lab_permissions", ["lab_id"])


def downgrade() -> None:
    op.drop_table("group_lab_permissions")
    op.drop_table("uploaded_bitstreams")
    op.drop_table("invitation_redemptions")
    op.drop_table("invitations")
    op.drop_table("group_instructors")
    op.drop_table("user_groups")
    op.drop_index("ix_groups_name_lower", table_name="groups")
    op.drop_table("groups")
    op.drop_column("reservations", "user_agent")
    op.drop_column("reservations", "origin_ip")
    # The 'instructor' enum member is deliberately left in place. Removing
    # a value from a Postgres enum means recreating the type and rewriting
    # every column that uses it, and any account already holding the role
    # would become unreadable partway through. Leaving an unused member is
    # harmless; dropping it is not.
