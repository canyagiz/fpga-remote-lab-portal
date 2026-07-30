"""add email settings

Revision ID: a66f15c490ed
Revises: 4456cc7461ba
Create Date: 2026-07-30 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = 'a66f15c490ed'
down_revision: Union[str, None] = '4456cc7461ba'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'email_settings',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('email_enabled', sa.Boolean(), nullable=False),
        sa.Column('smtp_host', sa.String(length=255), nullable=True),
        sa.Column('smtp_port', sa.Integer(), nullable=True),
        sa.Column('smtp_mode', sa.String(length=20), nullable=True),
        sa.Column('smtp_username', sa.String(length=255), nullable=True),
        sa.Column('smtp_password', sa.String(length=255), nullable=True),
        sa.Column('mail_from_email', sa.String(length=255), nullable=True),
        sa.Column('mail_from_name', sa.String(length=150), nullable=True),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.Column('updated_by_user_id', sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(['updated_by_user_id'], ['users.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
    )
    # No row seeded here on purpose - services/email_settings.py falls back
    # to the .env-derived defaults until an admin saves the first row, so a
    # missing table row after this migration behaves identically to before
    # this feature existed at all.


def downgrade() -> None:
    op.drop_table('email_settings')
