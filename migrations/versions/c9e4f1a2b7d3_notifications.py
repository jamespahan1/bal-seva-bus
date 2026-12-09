"""notification centre (item 21): notifications, notification_reads, last push result per phone

Revision ID: c9e4f1a2b7d3
Revises: a1d7e3f9c2b5
Create Date: 2026-12-09 18:00:00

"""
from alembic import op
import sqlalchemy as sa


revision = 'c9e4f1a2b7d3'
down_revision = 'a1d7e3f9c2b5'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'notifications',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('category', sa.String(length=12), nullable=False),
        sa.Column('kind', sa.String(length=32), nullable=False),
        sa.Column('params', sa.Text(), nullable=False),
        sa.Column('link', sa.String(length=255), nullable=True),
        sa.Column('perm', sa.String(length=32), nullable=False),
        sa.Column('actor_user_id', sa.Integer(), nullable=True),
        sa.Column('bus_id', sa.Integer(), nullable=True),
        sa.Column('session_id', sa.Integer(), nullable=True),
        sa.Column('entity_type', sa.String(length=40), nullable=True),
        sa.Column('entity_id', sa.Integer(), nullable=True),
        sa.Column('waiting', sa.Boolean(), nullable=False),
        sa.Column('dedupe_key', sa.String(length=80), nullable=True),
        sa.ForeignKeyConstraint(['actor_user_id'], ['users.id'], name=op.f('fk_notifications_actor_user_id_users')),
        sa.ForeignKeyConstraint(['bus_id'], ['buses.id'], name=op.f('fk_notifications_bus_id_buses')),
        sa.ForeignKeyConstraint(['session_id'], ['academic_sessions.id'],
                                name=op.f('fk_notifications_session_id_academic_sessions')),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_notifications')),
        sa.UniqueConstraint('dedupe_key', name=op.f('uq_notifications_dedupe_key')),
    )
    with op.batch_alter_table('notifications', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_notifications_created_at'), ['created_at'], unique=False)
        batch_op.create_index(batch_op.f('ix_notifications_category'), ['category'], unique=False)
        batch_op.create_index(batch_op.f('ix_notifications_kind'), ['kind'], unique=False)
        batch_op.create_index(batch_op.f('ix_notifications_actor_user_id'), ['actor_user_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_notifications_bus_id'), ['bus_id'], unique=False)
    op.create_table(
        'notification_reads',
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('notification_id', sa.Integer(), nullable=False),
        sa.Column('read_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['notification_id'], ['notifications.id'],
                                name=op.f('fk_notification_reads_notification_id_notifications'), ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_notification_reads_user_id_users')),
        sa.PrimaryKeyConstraint('user_id', 'notification_id', name=op.f('pk_notification_reads')),
    )
    with op.batch_alter_table('push_subscriptions', schema=None) as batch_op:
        batch_op.add_column(sa.Column('last_push_at', sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column('last_push_status', sa.Integer(), nullable=True))


def downgrade():
    with op.batch_alter_table('push_subscriptions', schema=None) as batch_op:
        batch_op.drop_column('last_push_status')
        batch_op.drop_column('last_push_at')
    op.drop_table('notification_reads')
    with op.batch_alter_table('notifications', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_notifications_bus_id'))
        batch_op.drop_index(batch_op.f('ix_notifications_actor_user_id'))
        batch_op.drop_index(batch_op.f('ix_notifications_kind'))
        batch_op.drop_index(batch_op.f('ix_notifications_category'))
        batch_op.drop_index(batch_op.f('ix_notifications_created_at'))
    op.drop_table('notifications')
