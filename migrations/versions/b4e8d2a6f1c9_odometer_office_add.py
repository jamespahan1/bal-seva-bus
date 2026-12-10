"""odometer readings added by the office (item 22): who added it and why

Revision ID: b4e8d2a6f1c9
Revises: c9e4f1a2b7d3
Create Date: 2026-12-10 10:00:00

"""
from alembic import op
import sqlalchemy as sa


revision = 'b4e8d2a6f1c9'
down_revision = 'c9e4f1a2b7d3'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('odometer_readings', schema=None) as batch_op:
        batch_op.add_column(sa.Column('added_by_id', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('added_reason', sa.String(length=255), nullable=True))
        batch_op.create_foreign_key('fk_odometer_readings_added_by_id_users', 'users', ['added_by_id'], ['id'])


def downgrade():
    with op.batch_alter_table('odometer_readings', schema=None) as batch_op:
        batch_op.drop_constraint('fk_odometer_readings_added_by_id_users', type_='foreignkey')
        batch_op.drop_column('added_reason')
        batch_op.drop_column('added_by_id')
