"""talk2sql — ask your database questions in plain English, powered by Gemini."""

from .agent import Answer, NL2SQLAgent, SqlPlan, gemini_generator
from .db import QueryResult, UnsafeQueryError, introspect, run_query

__all__ = ["Answer", "NL2SQLAgent", "SqlPlan", "gemini_generator",
           "QueryResult", "UnsafeQueryError", "introspect", "run_query"]
__version__ = "0.1.0"
