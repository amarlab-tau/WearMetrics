"""sleep stage timeline (hypnogram)

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-20 10:00:00+00:00

Additive only: ow.sleep_stage_interval, one row per continuous sleep stage interval of a night,
as Open Wearables returns them (SleepSession.sleep_stage_intervals).

Reminder: migrations run automatically at app start. A migration whose upgrade() drops a
table/column/schema or truncates data is REFUSED at start-up unless explicitly allowed
(see README, "Database migrations").
"""
from alembic import op
import sqlalchemy as sa

revision = '0007'
down_revision = '0006'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('sleep_stage_interval',
        sa.Column('record_id', sa.UUID(), nullable=False),
        sa.Column('start_time', sa.DateTime(timezone=True), nullable=False),
        sa.Column('end_time', sa.DateTime(timezone=True), nullable=False),
        sa.Column('stage', sa.String(length=16), nullable=False),
        sa.ForeignKeyConstraint(['record_id'], ['ow.event_record.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('record_id', 'start_time'),
        schema='ow')


def downgrade() -> None:
    # Manual use only.
    op.drop_table('sleep_stage_interval', schema='ow')
