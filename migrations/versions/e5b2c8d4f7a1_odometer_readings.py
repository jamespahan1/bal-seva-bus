"""odometer readings

Revision ID: e5b2c8d4f7a1
Revises: d9a3f7c2b1e4
Create Date: 2026-12-09 09:26:41.768574

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'e5b2c8d4f7a1'
down_revision = 'd9a3f7c2b1e4'
branch_labels = None
depends_on = None


def upgrade():

    op.create_table('odometer_readings',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('bus_id', sa.Integer(), nullable=False),
    sa.Column('day', sa.Date(), nullable=False),
    sa.Column('kind', sa.String(length=5), nullable=False),
    sa.Column('km', sa.Numeric(precision=12, scale=3), nullable=False),
    sa.Column('photo_file_id', sa.Integer(), nullable=True),
    sa.Column('driver_id', sa.Integer(), nullable=True),
    sa.Column('submitted_by_id', sa.Integer(), nullable=True),
    sa.Column('corrected_by_id', sa.Integer(), nullable=True),
    sa.Column('correction_reason', sa.String(length=255), nullable=True),
    sa.Column('client_key', sa.String(length=64), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), nullable=False),
    sa.CheckConstraint("kind IN ('start','end')", name=op.f('ck_odometer_readings_kind_valid')),
    sa.CheckConstraint('km >= 0', name=op.f('ck_odometer_readings_km_nonneg')),
    sa.ForeignKeyConstraint(['bus_id'], ['buses.id'], name=op.f('fk_odometer_readings_bus_id_buses')),
    sa.ForeignKeyConstraint(['corrected_by_id'], ['users.id'], name=op.f('fk_odometer_readings_corrected_by_id_users')),
    sa.ForeignKeyConstraint(['driver_id'], ['drivers.id'], name=op.f('fk_odometer_readings_driver_id_drivers')),
    sa.ForeignKeyConstraint(['photo_file_id'], ['stored_files.id'], name=op.f('fk_odometer_readings_photo_file_id_stored_files')),
    sa.ForeignKeyConstraint(['submitted_by_id'], ['users.id'], name=op.f('fk_odometer_readings_submitted_by_id_users')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_odometer_readings')),
    sa.UniqueConstraint('bus_id', 'day', 'kind', name='uq_odometer_bus_day_kind'),
    sa.UniqueConstraint('client_key', name=op.f('uq_odometer_readings_client_key'))
    )
    with op.batch_alter_table('odometer_readings', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_odometer_readings_bus_id'), ['bus_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_odometer_readings_day'), ['day'], unique=False)




def downgrade():

    with op.batch_alter_table('odometer_readings', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_odometer_readings_day'))
        batch_op.drop_index(batch_op.f('ix_odometer_readings_bus_id'))

    op.drop_table('odometer_readings')

