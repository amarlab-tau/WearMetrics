"""patient connection invites

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-15 18:00:00+00:00

Additive only: app.connection_invite.

Reminder: migrations run automatically at app start. A migration whose upgrade() drops a
table/column/schema or truncates data is REFUSED at start-up unless explicitly allowed
(see README, "Database migrations").
"""
from alembic import op
import sqlalchemy as sa

revision = '0005'
down_revision = '0004'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('connection_invite',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('patient_id', sa.UUID(), nullable=False),
        sa.Column('provider', sa.String(length=32), nullable=False),
        sa.Column('token_hash', sa.String(length=64), nullable=False),
        sa.Column('ow_connect_token', sa.Text(), nullable=False),
        sa.Column('created_by', sa.Integer(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('opened_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('connected_at', sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(['created_by'], ['app.account.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['patient_id'], ['app.patient.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('token_hash'),
        schema='app')
    op.create_index(op.f('ix_app_connection_invite_patient_id'), 'connection_invite', ['patient_id'], unique=False, schema='app')


def downgrade() -> None:
    # Manual use only.
    op.drop_index(op.f('ix_app_connection_invite_patient_id'), table_name='connection_invite', schema='app')
    op.drop_table('connection_invite', schema='app')
