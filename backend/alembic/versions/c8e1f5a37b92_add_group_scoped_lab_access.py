"""add group-scoped lab access

Revision ID: c8e1f5a37b92
Revises: 7d93275edf55
Create Date: 2026-07-30 00:00:00.000000

Both columns are added with a server default that reproduces the previous
behaviour exactly - every existing lab stays open to everyone, every
existing quota row stays in force - so applying this migration on its own
changes nothing anyone can observe. Restricting a board is a deliberate
act performed afterwards from the admin UI.

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c8e1f5a37b92'
down_revision: Union[str, None] = '7d93275edf55'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


# Created explicitly rather than letting the column definition emit it:
# Postgres would otherwise try to CREATE TYPE again on the downgrade path,
# and naming it here is also what lets downgrade() drop it cleanly.
lab_access_policy = sa.Enum('open', 'groups', name='labaccesspolicy')


def upgrade() -> None:
    bind = op.get_bind()
    lab_access_policy.create(bind, checkfirst=True)
    op.add_column(
        'labs',
        sa.Column(
            'access_policy',
            lab_access_policy,
            nullable=False,
            server_default='open',
        ),
    )
    op.add_column(
        'group_lab_permissions',
        sa.Column('enabled', sa.Boolean(), nullable=False, server_default=sa.true()),
    )


def downgrade() -> None:
    op.drop_column('group_lab_permissions', 'enabled')
    op.drop_column('labs', 'access_policy')
    lab_access_policy.drop(op.get_bind(), checkfirst=True)
