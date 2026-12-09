"""deleted logins (item 19): deleted_at, deleted_by_id, deleted_username on users

Revision ID: a1d7e3f9c2b5
Revises: b3c6d2e8f4a9
Create Date: 2026-12-09 12:00:00

"""
from alembic import op
import sqlalchemy as sa


revision = 'a1d7e3f9c2b5'
down_revision = 'b3c6d2e8f4a9'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('users', schema=None) as batch_op:
        batch_op.add_column(sa.Column('deleted_at', sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column('deleted_by_id', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('deleted_username', sa.String(length=64), nullable=True))
        batch_op.create_foreign_key(batch_op.f('fk_users_deleted_by_id_users'), 'users', ['deleted_by_id'], ['id'])


def downgrade():
    with op.batch_alter_table('users', schema=None) as batch_op:
        batch_op.drop_constraint(batch_op.f('fk_users_deleted_by_id_users'), type_='foreignkey')
        batch_op.drop_column('deleted_username')
        batch_op.drop_column('deleted_by_id')
        batch_op.drop_column('deleted_at')
