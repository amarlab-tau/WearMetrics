"""Alembic environment. Schema source of truth: app/db.py (SQLAlchemy Core metadata)."""
from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine

from app import config as app_config
from app.db import metadata

config = context.config
if config.config_file_name and not config.attributes.get("skip_logging_config"):
    fileConfig(config.config_file_name, disable_existing_loggers=False)

MANAGED_SCHEMAS = {"ow", "app"}


def include_name(name, type_, parent_names):
    # Only compare our own schemas; never propose changes to public or other schemas.
    if type_ == "schema":
        return name in MANAGED_SCHEMAS
    return True


def _configure(connection):
    context.configure(
        connection=connection,
        target_metadata=metadata,
        include_schemas=True,
        include_name=include_name,
        compare_type=True,
        compare_server_default=True,
    )


def run_migrations_offline():
    context.configure(url=app_config.DATABASE_URL, target_metadata=metadata, literal_binds=True,
                      include_schemas=True, include_name=include_name)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online():
    connection = config.attributes.get("connection")
    if connection is not None:  # supplied by app.migrate (holds the advisory lock)
        _configure(connection)
        with context.begin_transaction():
            context.run_migrations()
        return
    engine = create_engine(app_config.DATABASE_URL)
    with engine.connect() as connection:
        _configure(connection)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
