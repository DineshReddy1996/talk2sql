"""Static read-only check for SQL written by the model, for every dialect.

This is one of several layers. Server connectors also run each query in a read-only
transaction that is always rolled back, with a timeout and a row cap.
"""

from __future__ import annotations

import re

import sqlglot
from sqlglot import exp

from .db import UnsafeQueryError

_BLOCKED_NODE_NAMES = ("Insert", "Update", "Delete", "Merge", "Into", "Lock", "Create", "Drop",
                       "Alter", "Command", "Copy", "TruncateTable", "Grant", "Revoke", "Set",
                       "Use", "Transaction", "Commit", "Rollback", "Execute", "Call", "Pragma",
                       "Attach", "Detach", "LoadData", "Kill")
_BLOCKED_NODES = tuple(getattr(exp, n) for n in _BLOCKED_NODE_NAMES if hasattr(exp, n))
_ALLOWED_ROOTS = tuple(getattr(exp, n) for n in ("Select", "SetOperation", "Union", "Subquery")
                       if hasattr(exp, n))

# Functions/procedures that read files, reach other servers, sleep or change settings.
_BLOCKED_CALLS = re.compile(
    r"\b(openrowset|openquery|opendatasource|openxml|pg_sleep\w*|pg_read_file|"
    r"pg_read_binary_file|pg_ls_dir|pg_stat_file|lo_import|lo_export|dblink\w*|set_config|"
    r"pg_terminate_backend|pg_cancel_backend|pg_reload_conf|pg_advisory\w*|load_extension|"
    r"readfile|writefile)\s*\(", re.I)
_BLOCKED_PREFIX = re.compile(r"\b(xp_|sp_|dbms_|utl_|owa_|htp\.)\w*", re.I)
_STRINGS = re.compile(r"'(?:[^']|'')*'")

DIALECTS = {"sqlite": "sqlite", "sqlserver": "tsql", "azuresql": "tsql", "postgres": "postgres",
            "oracle": "oracle"}


def guard_sql(sql: str, engine: str) -> None:
    """Raise UnsafeQueryError unless `sql` is exactly one read-only SELECT."""
    dialect = DIALECTS.get(engine, engine)
    code = _STRINGS.sub("''", sql)                      # ignore text inside string literals
    if _BLOCKED_CALLS.search(code) or _BLOCKED_PREFIX.search(code):
        raise UnsafeQueryError("Blocked: the query calls a system function or procedure.")
    if re.search(r"\bwaitfor\b", code, re.I):
        raise UnsafeQueryError("Blocked: WAITFOR is not allowed.")
    try:
        trees = [t for t in sqlglot.parse(sql, read=dialect) if t is not None]
    except sqlglot.errors.ParseError as e:
        raise UnsafeQueryError(f"Blocked: could not verify the SQL is read-only ({str(e)[:120]}).") from e
    if len(trees) != 1:
        raise UnsafeQueryError("Blocked: only a single SQL statement is allowed.")
    root = trees[0]
    if not isinstance(root, _ALLOWED_ROOTS):
        raise UnsafeQueryError(f"Blocked: only SELECT queries are allowed (got {root.key.upper()}).")
    for node in root.walk():
        if isinstance(node, _BLOCKED_NODES):
            what = "SELECT … INTO" if isinstance(node, exp.Into) else (
                "row locking (FOR UPDATE)" if isinstance(node, exp.Lock) else node.key.upper())
            raise UnsafeQueryError(f"Blocked: {what} is not allowed — read-only queries only.")
