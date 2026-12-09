"""odometer_readings.driver_edited_at: the driver fixed the reading the same day

Revision ID: a7d4e9c2b5f1
Revises: f3a9c1d7e2b8
Create Date: 2026-12-09 15:00:00

"""
from alembic import op
import sqlalchemy as sa


revision = 'a7d4e9c2b5f1'
down_revision = 'f3a9c1d7e2b8'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('odometer_readings') as batch_op:
        batch_op.add_column(sa.Column('driver_edited_at', sa.DateTime(), nullable=True))


def downgrade():
    with op.batch_alter_table('odometer_readings') as batch_op:
        batch_op.drop_column('driver_edited_at')
