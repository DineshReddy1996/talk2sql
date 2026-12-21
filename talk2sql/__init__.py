"""talk2sql — ask your database questions in plain English, powered by Gemini."""

from .agent import Answer, NL2SQLAgent, SqlPlan, gemini_generator
from .connectors import ConnectionConfig, ConnectionFailed, Database, SQLiteDatabase, connect
from .db import QueryResult, UnsafeQueryError, introspect, run_query

__all__ = ["Answer", "NL2SQLAgent", "SqlPlan", "gemini_generator", "ConnectionConfig",
           "ConnectionFailed", "Database", "SQLiteDatabase", "connect",
           "QueryResult", "UnsafeQueryError", "introspect", "run_query"]
__version__ = "0.2.0"
