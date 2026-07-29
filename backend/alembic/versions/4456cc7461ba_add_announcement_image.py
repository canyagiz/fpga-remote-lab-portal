"""add announcement image

Revision ID: 4456cc7461ba
Revises: c3f7a1e9b2d4
Create Date: 2026-07-29 10:29:51.062626

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = '4456cc7461ba'
down_revision: Union[str, None] = 'c3f7a1e9b2d4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('announcements', sa.Column('image_filename', sa.String(length=20), nullable=True))
    # Autogenerate also picked up unrelated NOT NULL tightenings on
    # lab_objectives.created_at and reservation_events.payload/created_at
    # (pre-existing model/DB drift from the objectives feature) - left
    # out on purpose, same as aab02e310ec9's migration; not this one's
    # concern.


def downgrade() -> None:
    op.drop_column('announcements', 'image_filename')
