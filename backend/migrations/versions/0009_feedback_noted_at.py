"""feedback: one editable date and time per note

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-21 13:00:00+00:00

Additive only: clinician_feedback.noted_at (backfilled from created_at) and
clinician_feedback_revision.noted_at. The about_from/about_to columns stay but are no longer used.

Reminder: migrations run automatically at app start. A migration whose upgrade() drops a
table/column/schema or truncates data is REFUSED at start-up unless explicitly allowed
(see README, "Database migrations").
"""
from alembic import op
import sqlalchemy as sa

revision = '0009'
down_revision = '0008'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('clinician_feedback', sa.Column('noted_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=True), schema='app')
    op.execute("UPDATE app.clinician_feedback SET noted_at = created_at")
    op.alter_column('clinician_feedback', 'noted_at', nullable=False, schema='app')
    op.add_column('clinician_feedback_revision', sa.Column('noted_at', sa.DateTime(timezone=True), nullable=True), schema='app')


def downgrade() -> None:
    # Manual use only.
    op.drop_column('clinician_feedback_revision', 'noted_at', schema='app')
    op.drop_column('clinician_feedback', 'noted_at', schema='app')
