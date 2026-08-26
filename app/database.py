"""
Database setup — SQLAlchemy with MySQL.
Provides Base, engine, SessionLocal, and FastAPI dependency `get_db`.
"""
import logging
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker, declarative_base
from app.config import settings

logger = logging.getLogger(__name__)

engine = create_engine(
    settings.database_url,
    pool_pre_ping=True,
    pool_recycle=3600,
    pool_size=10,
    max_overflow=20,
    echo=settings.DEBUG,
)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

Base = declarative_base()


def get_db():
    """FastAPI dependency that yields a database session."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db():
    """Create all tables. Call once at startup."""
    # Import models so they register with Base.metadata
    from app.models import (  # noqa: F401
        recommendation,
        action_history,
        telemetry,
        chat_history,
        cloud_account,
        user,
    )
    Base.metadata.create_all(bind=engine)
    _ensure_columns()


# ------------------------------------------------------------------
# Lightweight "migration" for columns added after a table already
# exists in a deployed MySQL database. Base.metadata.create_all only
# creates missing TABLES, it never ALTERs existing ones, so new
# columns need to be added explicitly here. Each entry is idempotent
# (checked against information_schema before altering).
# ------------------------------------------------------------------
_NEW_COLUMNS = {
    "recommendations": [
        ("resource_group_name", "VARCHAR(255) NULL"),
        ("resource_group_id", "VARCHAR(600) NULL"),
        ("databricks_info", "JSON NULL"),
    ],
    "cloud_accounts": [
        ("azure_databricks_token_enc", "TEXT NULL"),
    ],
}


def _ensure_columns():
    try:
        with engine.connect() as conn:
            db_name = conn.execute(text("SELECT DATABASE()")).scalar()
            if not db_name:
                return
            for table, columns in _NEW_COLUMNS.items():
                existing = {
                    row[0]
                    for row in conn.execute(
                        text(
                            "SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS "
                            "WHERE TABLE_SCHEMA = :db AND TABLE_NAME = :tbl"
                        ),
                        {"db": db_name, "tbl": table},
                    )
                }
                for col_name, col_def in columns:
                    if col_name in existing:
                        continue
                    try:
                        conn.execute(
                            text(f"ALTER TABLE `{table}` ADD COLUMN `{col_name}` {col_def}")
                        )
                        conn.commit()
                        logger.info(f"Added column {table}.{col_name}")
                    except Exception as e:
                        logger.warning(f"Could not add column {table}.{col_name}: {e}")
    except Exception as e:
        logger.warning(f"Column migration check skipped: {e}")
