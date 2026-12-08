"""user colour palette (School Bus / Monsoon / Clear Glass)

Revision ID: d9a3f7c2b1e4
Revises: c4d8e2f1a9b6
Create Date: 2026-12-08 12:00:00

"""
from alembic import op
import sqlalchemy as sa


revision = 'd9a3f7c2b1e4'
down_revision = 'c4d8e2f1a9b6'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('users', schema=None) as batch_op:
        batch_op.add_column(sa.Column('palette', sa.String(length=8), nullable=True))


def downgrade():
    with op.batch_alter_table('users', schema=None) as batch_op:
        batch_op.drop_column('palette')
