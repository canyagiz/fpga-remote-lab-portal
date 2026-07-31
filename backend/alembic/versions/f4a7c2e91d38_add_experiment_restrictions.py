"""add experiment restrictions

Revision ID: f4a7c2e91d38
Revises: e2b6d90c4f81
Create Date: 2026-07-31 00:00:00.000000

Creates an empty table and nothing else. Restrictions subtract from what
is available (see services/experiments.py), so with no rows every
experiment stays open to everyone - applying this changes nothing anyone
can observe, and the first row is written by an admin unticking a box.

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'f4a7c2e91d38'
down_revision: Union[str, None] = 'e2b6d90c4f81'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'experiment_restrictions',
        sa.Column('id', sa.Integer(), nullable=False),
        # Not a foreign key: the experiment catalogue lives in code, since
        # each entry is bound to hardware actions and to button ids in the
        # pages CT300 serves. See services/experiments.py.
        sa.Column('experiment_key', sa.String(length=50), nullable=False),
        sa.Column('group_id', sa.Integer(), nullable=True),
        sa.Column('user_id', sa.Integer(), nullable=True),
        sa.Column('reason', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('created_by_user_id', sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(['group_id'], ['groups.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['created_by_user_id'], ['users.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
        # NULLs do not collide in a unique index, so each of these only
        # polices its own kind of row - group restrictions in the first,
        # per-user ones in the second.
        sa.UniqueConstraint('experiment_key', 'group_id', name='uq_experiment_restriction_group'),
        sa.UniqueConstraint('experiment_key', 'user_id', name='uq_experiment_restriction_user'),
        sa.CheckConstraint(
            '(group_id IS NOT NULL AND user_id IS NULL) '
            'OR (group_id IS NULL AND user_id IS NOT NULL)',
            name='ck_experiment_restriction_one_subject',
        ),
    )
    op.create_index(
        'ix_experiment_restrictions_experiment_key', 'experiment_restrictions', ['experiment_key']
    )
    op.create_index('ix_experiment_restrictions_group_id', 'experiment_restrictions', ['group_id'])
    op.create_index('ix_experiment_restrictions_user_id', 'experiment_restrictions', ['user_id'])


def downgrade() -> None:
    op.drop_index('ix_experiment_restrictions_user_id', table_name='experiment_restrictions')
    op.drop_index('ix_experiment_restrictions_group_id', table_name='experiment_restrictions')
    op.drop_index(
        'ix_experiment_restrictions_experiment_key', table_name='experiment_restrictions'
    )
    op.drop_table('experiment_restrictions')
