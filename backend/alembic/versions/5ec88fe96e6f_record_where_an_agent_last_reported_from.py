"""Record where an agent last reported from

Revision ID: 5ec88fe96e6f
Revises: f4a7c2e91d38
Create Date: 2026-08-03 08:50:33.151557

Autogenerate also proposed three unrelated NOT NULL alterations on
lab_objectives and reservation_events. They are pre-existing drift
between those models and the live schema, nothing to do with this
column, and tightening a constraint is not a change to make as a side
effect of an unrelated migration - so they were removed by hand and left
for whoever owns those tables.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = '5ec88fe96e6f'
down_revision: Union[str, None] = 'f4a7c2e91d38'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Nullable, and stays nullable: a shuttle that has been enrolled but
    # has never reported has no source address, and inventing one would
    # make services/diagnostics.py probe a machine that does not exist.
    # 45 characters so an IPv6 address, or an IPv4-mapped one, still fits.
    op.add_column('shuttles', sa.Column('last_report_ip', sa.String(length=45), nullable=True))


def downgrade() -> None:
    op.drop_column('shuttles', 'last_report_ip')
