"""PostgreSQL connections and packaged migrations."""

from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine
from sqlalchemy.engine import make_url

from .config import required


def database(url: str | None = None) -> Engine:
    parsed = make_url(url or required("STORAGE_DATABASE_URL"))
    if parsed.drivername not in {"postgresql", "postgresql+psycopg"}:
        raise ValueError("Expected a PostgreSQL connection URL")
    return create_engine(
        parsed.set(drivername="postgresql+psycopg"),
        connect_args={"options": "-c timezone=UTC"},
        hide_parameters=True,
    )


def upgrade(engine: Engine) -> None:
    config = Config()
    config.set_main_option("script_location", "migrations:")
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "head")
