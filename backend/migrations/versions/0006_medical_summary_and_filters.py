"""medical summary, weight history, change log, saved filters

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-16 18:00:00+00:00

Additive schema changes. One data change, for privacy: existing full dates of birth
(ow.personal_record.birth_date, demo patients) become app.patient.birth_year and are then set
to NULL, because the app keeps the birth year only. Sex is copied to app.patient.sex.

Reminder: migrations run automatically at app start. A migration whose upgrade() drops a
table/column/schema or truncates data is REFUSED at start-up unless explicitly allowed
(see README, "Database migrations").
"""
from alembic import op
import sqlalchemy as sa

revision = '0006'
down_revision = '0005'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('patient', sa.Column('birth_year', sa.Integer(), nullable=True), schema='app')
    op.add_column('patient', sa.Column('sex', sa.String(length=8), nullable=True), schema='app')
    op.add_column('patient', sa.Column('height_cm', sa.Numeric(precision=5, scale=1), nullable=True), schema='app')
    op.add_column('patient', sa.Column('surgery_type', sa.String(length=120), nullable=True), schema='app')
    op.add_column('patient', sa.Column('surgery_date', sa.Date(), nullable=True), schema='app')
    op.add_column('patient', sa.Column('clinical_notes', sa.Text(), nullable=True), schema='app')
    op.create_check_constraint('ck_patient_sex', 'patient', "sex IN ('female', 'male', 'other', 'unknown')", schema='app')

    op.execute("""
        UPDATE app.patient p SET
            birth_year = EXTRACT(YEAR FROM pr.birth_date)::int,
            sex = CASE WHEN pr.sex IS TRUE THEN 'male' WHEN pr.sex IS FALSE THEN 'female' END
        FROM ow.personal_record pr WHERE pr.user_id = p.id
    """)
    op.execute("UPDATE ow.personal_record SET birth_date = NULL WHERE birth_date IS NOT NULL")

    op.create_table('patient_weight',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('patient_id', sa.UUID(), nullable=False),
        sa.Column('weight_kg', sa.Numeric(precision=5, scale=1), nullable=False),
        sa.Column('measured_on', sa.Date(), nullable=False),
        sa.Column('recorded_by', sa.Integer(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['patient_id'], ['app.patient.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['recorded_by'], ['app.account.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'), schema='app')
    op.create_index(op.f('ix_app_patient_weight_patient_id'), 'patient_weight', ['patient_id'], unique=False, schema='app')
    op.create_table('patient_change',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('patient_id', sa.UUID(), nullable=False),
        sa.Column('account_id', sa.Integer(), nullable=True),
        sa.Column('changed_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('field', sa.String(length=40), nullable=False),
        sa.Column('old_value', sa.Text(), nullable=True),
        sa.Column('new_value', sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(['account_id'], ['app.account.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['patient_id'], ['app.patient.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'), schema='app')
    op.create_index(op.f('ix_app_patient_change_patient_id'), 'patient_change', ['patient_id'], unique=False, schema='app')
    op.create_table('saved_filter',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('account_id', sa.Integer(), nullable=False),
        sa.Column('name', sa.String(length=80), nullable=False),
        sa.Column('query', sa.Text(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['account_id'], ['app.account.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('account_id', 'name', name='uq_saved_filter_name'), schema='app')


def downgrade() -> None:
    # Manual use only. Full dates of birth are not restored (only the year was kept).
    op.drop_table('saved_filter', schema='app')
    op.drop_index(op.f('ix_app_patient_change_patient_id'), table_name='patient_change', schema='app')
    op.drop_table('patient_change', schema='app')
    op.drop_index(op.f('ix_app_patient_weight_patient_id'), table_name='patient_weight', schema='app')
    op.drop_table('patient_weight', schema='app')
    op.drop_constraint('ck_patient_sex', 'patient', schema='app', type_='check')
    for c in ('clinical_notes', 'surgery_date', 'surgery_type', 'height_cm', 'sex', 'birth_year'):
        op.drop_column('patient', c, schema='app')
