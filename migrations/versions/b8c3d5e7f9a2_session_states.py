"""Session-wise data: upcoming sessions, owner "allow changes" on a closed session, class per enrolment

Revision ID: b8c3d5e7f9a2
Revises: a7d4e9c2b5f1
Create Date: 2026-12-09 18:00:00

"""
from alembic import op
import sqlalchemy as sa


revision = 'b8c3d5e7f9a2'
down_revision = 'a7d4e9c2b5f1'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('academic_sessions') as batch_op:
        batch_op.add_column(sa.Column('is_upcoming', sa.Boolean(), nullable=False, server_default=sa.false()))
        batch_op.add_column(sa.Column('allow_changes', sa.Boolean(), nullable=False, server_default=sa.false()))
        batch_op.add_column(sa.Column('started_at', sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column('closed_at', sa.DateTime(), nullable=True))
    with op.batch_alter_table('student_enrolments') as batch_op:
        batch_op.add_column(sa.Column('class_name', sa.String(length=20), nullable=True))


def downgrade():
    with op.batch_alter_table('student_enrolments') as batch_op:
        batch_op.drop_column('class_name')
    with op.batch_alter_table('academic_sessions') as batch_op:
        batch_op.drop_column('closed_at')
        batch_op.drop_column('started_at')
        batch_op.drop_column('allow_changes')
        batch_op.drop_column('is_upcoming')
