"""clinician-created groups and patients

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-15 10:00:00+00:00

- program_group: created_by_clinician_id; group names are unique per clinician (checked by the
  app), so the global UNIQUE(name) is replaced.
- patient: device_provider, connection_status, open_wearables_user_id, created_at,
  created_by_clinician_id; study codes are unique within a group, so the global UNIQUE(label)
  becomes UNIQUE(group_id, label).
Existing (fake-data) patients are backfilled from their ow.data_source / ow.user rows.
No table or column is dropped; only two unique constraints are replaced by narrower ones.

Reminder: migrations run automatically at app start. A migration whose upgrade() drops a
table/column/schema or truncates data is REFUSED at start-up unless explicitly allowed
(see README, "Database migrations").
"""
from alembic import op
import sqlalchemy as sa


revision = '0003'
down_revision = '0002'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # --- groups
    op.add_column('program_group', sa.Column('created_by_clinician_id', sa.Integer(), nullable=True), schema='app')
    op.create_foreign_key('program_group_created_by_clinician_id_fkey', 'program_group', 'account',
                          ['created_by_clinician_id'], ['id'], source_schema='app', referent_schema='app', ondelete='SET NULL')
    op.drop_constraint('program_group_name_key', 'program_group', schema='app', type_='unique')

    # --- patients: add nullable, backfill, then tighten
    op.add_column('patient', sa.Column('device_provider', sa.String(length=32), nullable=True), schema='app')
    op.add_column('patient', sa.Column('connection_status', sa.String(length=16),
                                       server_default=sa.text("'not_connected'"), nullable=False), schema='app')
    op.add_column('patient', sa.Column('open_wearables_user_id', sa.String(length=64), nullable=True), schema='app')
    op.add_column('patient', sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False), schema='app')
    op.add_column('patient', sa.Column('created_by_clinician_id', sa.Integer(), nullable=True), schema='app')

    op.execute("""
        UPDATE app.patient p SET
            device_provider = ds.provider,
            connection_status = CASE WHEN uc.id IS NOT NULL THEN 'connected' ELSE 'not_connected' END,
            created_at = COALESCE(u.created_at, p.created_at)
        FROM ow."user" u
        LEFT JOIN ow.data_source ds ON ds.user_id = u.id
        LEFT JOIN ow.user_connection uc ON uc.id = ds.user_connection_id
        WHERE u.id = p.id
    """)
    op.execute("UPDATE app.patient SET device_provider = 'file_import' WHERE device_provider IS NULL")  # safety net
    op.alter_column('patient', 'device_provider', nullable=False, schema='app')

    op.create_check_constraint('ck_patient_device_provider', 'patient',
                               "device_provider IN ('whoop', 'polar', 'garmin', 'oura', 'file_import')", schema='app')
    op.create_check_constraint('ck_patient_connection_status', 'patient',
                               "connection_status IN ('not_connected', 'pending', 'connected', 'error')", schema='app')
    op.create_unique_constraint('patient_open_wearables_user_id_key', 'patient', ['open_wearables_user_id'], schema='app')
    op.create_foreign_key('patient_created_by_clinician_id_fkey', 'patient', 'account',
                          ['created_by_clinician_id'], ['id'], source_schema='app', referent_schema='app', ondelete='SET NULL')
    op.drop_constraint('patient_label_key', 'patient', schema='app', type_='unique')
    op.create_unique_constraint('uq_patient_group_label', 'patient', ['group_id', 'label'], schema='app')


def downgrade() -> None:
    # Manual use only. Fails if study codes or group names are no longer globally unique.
    op.drop_constraint('uq_patient_group_label', 'patient', schema='app', type_='unique')
    op.create_unique_constraint('patient_label_key', 'patient', ['label'], schema='app')
    op.drop_constraint('patient_created_by_clinician_id_fkey', 'patient', schema='app', type_='foreignkey')
    op.drop_constraint('patient_open_wearables_user_id_key', 'patient', schema='app', type_='unique')
    op.drop_constraint('ck_patient_connection_status', 'patient', schema='app', type_='check')
    op.drop_constraint('ck_patient_device_provider', 'patient', schema='app', type_='check')
    for col in ('created_by_clinician_id', 'created_at', 'open_wearables_user_id', 'connection_status', 'device_provider'):
        op.drop_column('patient', col, schema='app')
    op.create_unique_constraint('program_group_name_key', 'program_group', ['name'], schema='app')
    op.drop_constraint('program_group_created_by_clinician_id_fkey', 'program_group', schema='app', type_='foreignkey')
    op.drop_column('program_group', 'created_by_clinician_id', schema='app')
