"""Migration safety tests (run against the migrated test database)."""
import textwrap

from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory

from app import db
from app.migrate import alembic_config, current_revision, destructive_ops, head_revision


def test_database_is_at_head():
    with db.engine.connect() as conn:
        assert current_revision(conn) == head_revision()


def test_models_and_migrations_agree():
    """Fails if someone edits app/db.py without adding a migration (or vice versa)."""
    with db.engine.connect() as conn:
        ctx = MigrationContext.configure(conn, opts={
            "include_schemas": True, "compare_type": True,
            "include_name": lambda name, type_, parent: type_ != "schema" or name in {"ow", "app"}})
        diff = compare_metadata(ctx, db.metadata)
    assert diff == [], f"schema drift between app/db.py and migrations: {diff}"


def test_shipped_migrations_are_not_destructive():
    script = ScriptDirectory.from_config(alembic_config())
    for rev in script.walk_revisions():
        assert destructive_ops(rev.path) == [], f"{rev.revision} drops data in upgrade()"


def _migration(tmp_path, upgrade_body, downgrade_body="pass"):
    p = tmp_path / "x.py"
    p.write_text(textwrap.dedent(f'''
        from alembic import op
        def upgrade():
            {upgrade_body}
        def downgrade():
            {downgrade_body}
    '''))
    return str(p)


def test_guard_flags_drops_in_upgrade(tmp_path):
    assert destructive_ops(_migration(tmp_path, "op.drop_column('patient', 'x', schema='app')"))
    assert destructive_ops(_migration(tmp_path, "op.drop_table('patient', schema='app')"))
    assert destructive_ops(_migration(tmp_path, "op.execute('ALTER TABLE app.patient DROP COLUMN x')"))
    assert destructive_ops(_migration(tmp_path, "op.execute('TRUNCATE app.audit_log')"))


def test_guard_allows_additive_changes_and_drops_in_downgrade(tmp_path):
    p = _migration(tmp_path, "op.add_column('patient', None)", "op.drop_column('patient', 'x', schema='app')")
    assert destructive_ops(p) == []
