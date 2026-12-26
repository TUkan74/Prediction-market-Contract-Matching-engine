"""Use the caller's connection for isolated tests and installed applications."""

from alembic import context
from sqlalchemy import Connection

from storage.database import database


def migrate(connection: Connection) -> None:
    context.configure(connection=connection)
    with context.begin_transaction():
        context.run_migrations()


if context.is_offline_mode():
    context.configure(dialect_name="postgresql", literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
elif "connection" in context.config.attributes:
    migrate(context.config.attributes["connection"])
else:
    engine = database()
    try:
        with engine.connect() as connection:
            migrate(connection)
    finally:
        engine.dispose()
