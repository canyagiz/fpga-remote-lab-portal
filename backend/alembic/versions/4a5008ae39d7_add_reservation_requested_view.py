"""Add reservations.requested_view for the Arty video experiment

Revision ID: 4a5008ae39d7
Revises: 5ec88fe96e6f
Create Date: 2026-08-03 00:00:00.000000

The Access Video Experiment button books/queues/quotas exactly like a
plain "lab" reservation (access_type stays "lab") - this column only
records which overlay page CT300 should render once the session opens,
so a reservation made from that button still opens the video page later
however it ends up being opened, not just on the immediate access-now
call that created it.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = '4a5008ae39d7'
down_revision: Union[str, None] = '5ec88fe96e6f'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('reservations', sa.Column('requested_view', sa.String(length=20), nullable=True))


def downgrade() -> None:
    op.drop_column('reservations', 'requested_view')
