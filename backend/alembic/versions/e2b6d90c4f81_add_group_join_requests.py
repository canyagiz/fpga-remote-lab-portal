"""add group join requests

Revision ID: e2b6d90c4f81
Revises: c8e1f5a37b92
Create Date: 2026-07-30 00:00:00.000000

Every existing group comes out of this with is_open_for_requests false,
so nothing becomes browsable or requestable until an admin says so - the
same "inert until asked for" rule the access-policy migration follows.

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'e2b6d90c4f81'
down_revision: Union[str, None] = 'c8e1f5a37b92'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        'groups',
        sa.Column('is_open_for_requests', sa.Boolean(), nullable=False, server_default=sa.false()),
    )

    # The enum type is left to create_table to emit: on Postgres the
    # column definition creates it as part of building the table, so
    # calling .create() first only guarantees the second attempt fails
    # with "type already exists" (which is exactly what it did).
    op.create_table(
        'group_join_requests',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('group_id', sa.Integer(), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column(
            'status',
            sa.Enum('pending', 'approved', 'rejected', name='joinrequeststatus'),
            nullable=False,
        ),
        sa.Column('message', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('decided_at', sa.DateTime(), nullable=True),
        sa.Column('decided_by_user_id', sa.Integer(), nullable=True),
        sa.Column('decision_note', sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(['group_id'], ['groups.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['decided_by_user_id'], ['users.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
        # One row per (group, person) for the lifetime of the pairing: a
        # refusal is answered by reopening this row, never by stacking a
        # second application on top of it.
        sa.UniqueConstraint('group_id', 'user_id', name='uq_group_join_request'),
    )
    op.create_index('ix_group_join_requests_group_id', 'group_join_requests', ['group_id'])
    op.create_index('ix_group_join_requests_user_id', 'group_join_requests', ['user_id'])
    op.create_index('ix_group_join_requests_status', 'group_join_requests', ['status'])


def downgrade() -> None:
    op.drop_index('ix_group_join_requests_status', table_name='group_join_requests')
    op.drop_index('ix_group_join_requests_user_id', table_name='group_join_requests')
    op.drop_index('ix_group_join_requests_group_id', table_name='group_join_requests')
    op.drop_table('group_join_requests')
    # Dropping the table does not take the type with it, so this one does
    # have to be explicit - the asymmetry is Postgres's, not ours.
    sa.Enum(name='joinrequeststatus').drop(op.get_bind(), checkfirst=True)
    op.drop_column('groups', 'is_open_for_requests')
