"""ai_audit token usage

Revision ID: f3a9c1d7e2b8
Revises: e5b2c8d4f7a1
Create Date: 2026-12-09 12:00:00

"""
from alembic import op
import sqlalchemy as sa


revision = 'f3a9c1d7e2b8'
down_revision = 'e5b2c8d4f7a1'
branch_labels = None
depends_on = None

COLS = ('api_calls', 'input_tokens', 'output_tokens', 'cache_read_tokens', 'cache_write_tokens')


def upgrade():
    with op.batch_alter_table('ai_audit') as batch_op:
        for c in COLS:
            batch_op.add_column(sa.Column(c, sa.Integer(), nullable=True))


def downgrade():
    with op.batch_alter_table('ai_audit') as batch_op:
        for c in reversed(COLS):
            batch_op.drop_column(c)
