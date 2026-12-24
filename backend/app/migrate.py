"""Apply pending Alembic migrations, then idempotent reference data (series types, first admin).

    python -m app.migrate            # what the container runs before starting the web server

Safety:
  * A Postgres advisory lock serialises concurrent starts (only one container migrates at a time).
  * Never destructive by default: if a pending migration's upgrade() contains DROP TABLE /
    DROP COLUMN / DROP SCHEMA / TRUNCATE (via op.* or raw SQL), start-up is refused. To apply such
    a migration deliberately, take a backup and run it once with
    ALLOW_DESTRUCTIVE_MIGRATION=<that revision id>.
"""
import ast
import logging
import os
import re
import sys
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import text

from . import db

log = logging.getLogger("wcs.migrate")
BACKEND_DIR = Path(__file__).resolve().parent.parent
LOCK_KEY = 727_001  # arbitrary, constant advisory-lock id for migrations

DESTRUCTIVE = re.compile(
    r"op\.drop_table|op\.drop_column|batch_op\.drop_column|\bdrop\s+table\b|\bdrop\s+column\b|"
    r"\bdrop\s+schema\b|\btruncate\b|op\.drop_constraint\(\s*['\"]\w*pkey",
    re.IGNORECASE,
)


def alembic_config() -> Config:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    cfg.attributes["skip_logging_config"] = True
    return cfg


def upgrade_source(path: str) -> str:
    """Source code of the upgrade() function of a migration file."""
    src = Path(path).read_text()
    for node in ast.parse(src).body:
        if isinstance(node, ast.FunctionDef) and node.name == "upgrade":
            return ast.get_source_segment(src, node) or ""
    return ""


def destructive_ops(path: str) -> list:
    return sorted({m.group(0).lower() for m in DESTRUCTIVE.finditer(upgrade_source(path))})


def current_revision(conn):
    return MigrationContext.configure(conn).get_current_revision()


def head_revision() -> str:
    return ScriptDirectory.from_config(alembic_config()).get_current_head()


def pending(conn):
    script = ScriptDirectory.from_config(alembic_config())
    cur = current_revision(conn)
    return list(reversed(list(script.iterate_revisions(script.get_current_head(), cur))))


def run() -> None:
    cfg = alembic_config()
    with db.engine.connect() as conn:
        conn.execute(text("SELECT pg_advisory_lock(:k)"), {"k": LOCK_KEY})
        conn.commit()
        try:
            todo = pending(conn)
            if not todo:
                log.info("Database schema is up to date (revision %s).", current_revision(conn))
            allowed = os.environ.get("ALLOW_DESTRUCTIVE_MIGRATION", "")
            for rev in todo:
                ops = destructive_ops(rev.path)
                if ops and allowed != rev.revision:
                    raise SystemExit(
                        f"REFUSED: migration {rev.revision} ({Path(rev.path).name}) would run {', '.join(ops)}.\n"
                        f"Automatic start-up never drops tables or columns. Take a backup, then apply it once with\n"
                        f"ALLOW_DESTRUCTIVE_MIGRATION={rev.revision} python -m app.migrate")
            if todo:
                log.info("Applying %d migration(s): %s", len(todo), ", ".join(r.revision for r in todo))
                cfg.attributes["connection"] = conn
                command.upgrade(cfg, "head")
                conn.commit()
                log.info("Database schema now at %s.", current_revision(conn))
        finally:
            conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": LOCK_KEY})
            conn.commit()
    from .seed import bootstrap_reference  # reference rows + first admin (no fake data)
    bootstrap_reference()


def assert_at_head() -> None:
    """Used by the web app at start-up: refuse to serve on an un-migrated database."""
    with db.engine.connect() as conn:
        cur = current_revision(conn)
    head = head_revision()
    if cur != head:
        raise RuntimeError(f"Database schema is at {cur!r}, code expects {head!r}. Run: python -m app.migrate")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    try:
        run()
    except SystemExit as e:
        if e.code and not isinstance(e.code, int):
            log.error("%s", e.code)
            sys.exit(1)
        raise
