"""add access_type to reservations

Revision ID: c7a2f4d9e1b3
Revises: b3e5ef075105
Create Date: 2026-07-24 11:20:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c7a2f4d9e1b3'
down_revision: Union[str, None] = 'b3e5ef075105'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Create the enum type explicitly (add_column would not create it on
    # Postgres), then add the column NOT NULL with a server_default so
    # every existing reservation is backfilled as a plain "demo" - which
    # is exactly what they all were before Lab mode existed.
    access_type = sa.Enum("demo", "lab", name="reservationaccesstype")
    access_type.create(op.get_bind(), checkfirst=True)
    op.add_column(
        "reservations",
        sa.Column(
            "access_type",
            access_type,
            nullable=False,
            server_default="demo",
        ),
    )


def downgrade() -> None:
    op.drop_column("reservations", "access_type")
    sa.Enum(name="reservationaccesstype").drop(op.get_bind(), checkfirst=True)
