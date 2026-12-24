"""care team contacts and clinician feedback

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-21 10:00:00+00:00

Additive only: app.care_team_member, app.clinician_feedback, app.clinician_feedback_revision.

Reminder: migrations run automatically at app start. A migration whose upgrade() drops a
table/column/schema or truncates data is REFUSED at start-up unless explicitly allowed
(see README, "Database migrations").
"""
from alembic import op
import sqlalchemy as sa

revision = '0008'
down_revision = '0007'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('care_team_member',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('patient_id', sa.UUID(), nullable=False),
        sa.Column('profession', sa.String(length=32), nullable=False),
        sa.Column('profession_other', sa.String(length=80), nullable=True),
        sa.Column('name', sa.String(length=120), nullable=False),
        sa.Column('contact', sa.String(length=200), nullable=True),
        sa.Column('added_by', sa.Integer(), nullable=True),
        sa.Column('added_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('removed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('removed_by', sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(['patient_id'], ['app.patient.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['added_by'], ['app.account.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['removed_by'], ['app.account.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
        schema='app')
    op.create_index('ix_app_care_team_member_patient_id', 'care_team_member', ['patient_id'], schema='app')
    op.create_table('clinician_feedback',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('patient_id', sa.UUID(), nullable=False),
        sa.Column('author_id', sa.Integer(), nullable=True),
        sa.Column('member_id', sa.Integer(), nullable=True),
        sa.Column('body', sa.Text(), nullable=False),
        sa.Column('about_from', sa.Date(), nullable=True),
        sa.Column('about_to', sa.Date(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('deleted_by', sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(['patient_id'], ['app.patient.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['author_id'], ['app.account.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['member_id'], ['app.care_team_member.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['deleted_by'], ['app.account.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
        schema='app')
    op.create_index('ix_app_clinician_feedback_patient_id', 'clinician_feedback', ['patient_id'], schema='app')
    op.create_table('clinician_feedback_revision',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('feedback_id', sa.Integer(), nullable=False),
        sa.Column('body', sa.Text(), nullable=False),
        sa.Column('member_id', sa.Integer(), nullable=True),
        sa.Column('about_from', sa.Date(), nullable=True),
        sa.Column('about_to', sa.Date(), nullable=True),
        sa.Column('replaced_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('replaced_by', sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(['feedback_id'], ['app.clinician_feedback.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['replaced_by'], ['app.account.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
        schema='app')
    op.create_index('ix_app_clinician_feedback_revision_feedback_id', 'clinician_feedback_revision', ['feedback_id'], schema='app')


def downgrade() -> None:
    # Manual use only.
    op.drop_table('clinician_feedback_revision', schema='app')
    op.drop_table('clinician_feedback', schema='app')
    op.drop_table('care_team_member', schema='app')
