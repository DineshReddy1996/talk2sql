"""Database connectors: SQLite (file), SQL Server, Azure SQL, PostgreSQL and Oracle."""

from .base import ConnectionFailed, Database, SQLiteDatabase, as_database, normalize_value
from .config import ENGINES, FIELDS, AuthMethod, ConnectionConfig, Engine, Field
from .connstr import parse_connection_string


def connect(cfg: ConnectionConfig) -> Database:
    """Create a connector and verify it by connecting once (raises ConnectionFailed)."""
    db = create(cfg)
    try:
        db.server_info()
    except ConnectionFailed:
        db.close()
        raise
    except Exception as e:  # noqa: BLE001
        db.close()
        raise ConnectionFailed(str(e).strip() or type(e).__name__) from e
    return db


def create(cfg: ConnectionConfig) -> Database:
    if cfg.engine not in ENGINES:
        raise ConnectionFailed(f"Unknown database type: {cfg.engine}")
    ENGINES[cfg.engine].auth(cfg.auth)                      # validates the auth method
    if cfg.engine in ("sqlserver", "azuresql"):
        from .sqlserver import SqlServerDatabase
        return SqlServerDatabase(cfg)
    if cfg.engine == "postgres":
        from .postgres import PostgresDatabase
        return PostgresDatabase(cfg)
    from .oracle import OracleDatabase
    return OracleDatabase(cfg)


__all__ = ["AuthMethod", "ConnectionConfig", "ConnectionFailed", "Database", "ENGINES", "Engine",
           "FIELDS", "Field", "SQLiteDatabase", "as_database", "connect", "create", "normalize_value",
           "parse_connection_string"]
