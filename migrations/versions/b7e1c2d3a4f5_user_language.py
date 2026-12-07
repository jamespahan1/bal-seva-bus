"""user language preference (en / hi / bn)

Revision ID: b7e1c2d3a4f5
Revises: 3ee2260fe54a
Create Date: 2026-12-07 18:30:00

"""
from alembic import op
import sqlalchemy as sa


revision = 'b7e1c2d3a4f5'
down_revision = '3ee2260fe54a'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('users', schema=None) as batch_op:
        batch_op.add_column(sa.Column('language', sa.String(length=5), nullable=True))


def downgrade():
    with op.batch_alter_table('users', schema=None) as batch_op:
        batch_op.drop_column('language')
