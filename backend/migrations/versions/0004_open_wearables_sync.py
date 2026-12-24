"""Open Wearables connection and sync jobs

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-15 14:00:00+00:00

Additive only: app.ow_sync_job, ow.workout_details, and patient.connection_checked_at / connection_message.

Reminder: migrations run automatically at app start. A migration whose upgrade() drops a
table/column/schema or truncates data is REFUSED at start-up unless explicitly allowed
(see README, "Database migrations").
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '0004'
down_revision = '0003'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('patient', sa.Column('connection_checked_at', sa.DateTime(timezone=True), nullable=True), schema='app')
    op.add_column('patient', sa.Column('connection_message', sa.Text(), nullable=True), schema='app')
    op.create_table('ow_sync_job',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('patient_id', sa.UUID(), nullable=False),
        sa.Column('trigger', sa.String(length=16), nullable=False),
        sa.Column('status', sa.String(length=16), server_default=sa.text("'queued'"), nullable=False),
        sa.Column('requested_by', sa.Integer(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('window_start', sa.DateTime(timezone=True), nullable=True),
        sa.Column('window_end', sa.DateTime(timezone=True), nullable=True),
        sa.Column('stage', sa.String(length=64), nullable=True),
        sa.Column('counts', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('error', sa.Text(), nullable=True),
        sa.CheckConstraint("status IN ('queued', 'running', 'done', 'error')", name='ck_ow_sync_job_status'),
        sa.ForeignKeyConstraint(['patient_id'], ['app.patient.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['requested_by'], ['app.account.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
        schema='app')
    op.create_index(op.f('ix_app_ow_sync_job_patient_id'), 'ow_sync_job', ['patient_id'], unique=False, schema='app')
    op.create_table('workout_details',
        sa.Column('record_id', sa.UUID(), nullable=False),
        sa.Column('heart_rate_avg', sa.Numeric(precision=5, scale=1), nullable=True),
        sa.Column('heart_rate_max', sa.Numeric(precision=5, scale=1), nullable=True),
        sa.Column('energy_burned', sa.Numeric(precision=8, scale=1), nullable=True),
        sa.Column('distance', sa.Numeric(precision=10, scale=1), nullable=True),
        sa.Column('steps_count', sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(['record_id'], ['ow.event_record.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('record_id'),
        schema='ow')


def downgrade() -> None:
    # Manual use only.
    op.drop_table('workout_details', schema='ow')
    op.drop_index(op.f('ix_app_ow_sync_job_patient_id'), table_name='ow_sync_job', schema='app')
    op.drop_table('ow_sync_job', schema='app')
    op.drop_column('patient', 'connection_message', schema='app')
    op.drop_column('patient', 'connection_checked_at', schema='app')
