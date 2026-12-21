"""The NL -> SQL agent: ask Gemini for SQL, run it safely, self-correct on errors."""

from __future__ import annotations

import json
import os
import random
import re
import time
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Callable

StepCallback = Callable[[str], None]

from pydantic import BaseModel, Field

from .connectors.base import ConnectionFailed, Database, as_database
from .db import QueryResult, UnsafeQueryError, schema_prompt

DEFAULT_MODEL = "gemini-3.5-flash-lite"
CHART_TYPES = {"bar", "line", "none"}


class SqlPlan(BaseModel):
    """Structured output we ask Gemini to return."""

    answerable: bool = Field(description="False if the schema cannot answer the question.")
    sql: str = Field(description="One read-only SELECT statement in the database's dialect, or empty.")
    explanation: str = Field(description="One or two plain-English sentences on what the query does.")
    chart_type: str = Field(description="One of: bar, line, none.")
    chart_x: str = Field(description="Result column for the x axis, or empty.")
    chart_y: str = Field(description="Numeric result column for the y axis, or empty.")
    follow_ups: list[str] = Field(
        description="Up to 3 short, natural follow-up questions a business user might ask next.")


DIALECT_RULES = {
    "sqlite": "SQLite dialect: strftime('%Y-%m', col) for months, date('now') style functions, "
              "|| for concat, LIMIT n for top-N.",
    "sqlserver": "Microsoft SQL Server T-SQL: SELECT TOP (n) for top-N (no LIMIT), "
                 "CONVERT(char(7), col, 126) for 'YYYY-MM' months (never FORMAT(): it is very slow), "
                 "DATEFROMPARTS(YEAR(col), MONTH(col), 1) for month start dates, "
                 "GETDATE(), DATEADD/DATEDIFF, CONCAT() or + for strings. Use schema-qualified "
                 "names like dbo.table. ORDER BY in a CTE/subquery needs TOP. Bracket-quote names "
                 "with spaces or reserved words ([Order]). Cast to DECIMAL(18,2) before ROUND on "
                 "averages of integers (integer division truncates).",
    "postgres": "PostgreSQL: LIMIT n for top-N, to_char(col, 'YYYY-MM') or date_trunc('month', col) "
                "for months, CURRENT_DATE, interval arithmetic, || for concat, ILIKE for "
                "case-insensitive search. Use schema-qualified names (public.table). Double-quote "
                "mixed-case identifiers. ROUND(x::numeric, 2) for floats; cast to numeric before "
                "dividing integers.",
    "oracle": "Oracle SQL: FETCH FIRST n ROWS ONLY for top-N (no LIMIT, no TOP), "
              "TO_CHAR(col, 'YYYY-MM') or TRUNC(col, 'MM') for months, SYSDATE, ADD_MONTHS, "
              "|| for concat, NVL. Use schema-qualified names (OWNER.TABLE). Unquoted identifiers "
              "are upper case; double-quote only names that are not. Column aliases without AS "
              "for tables; no trailing semicolon. Dates: DATE 'YYYY-MM-DD' literals.",
}
DIALECT_RULES["azuresql"] = DIALECT_RULES["sqlserver"]
DIALECT_NAMES = {"sqlite": "SQLite", "sqlserver": "SQL Server (T-SQL)", "azuresql": "Azure SQL (T-SQL)",
                 "postgres": "PostgreSQL", "oracle": "Oracle"}


def system_prompt(engine: str = "sqlite") -> str:
    return SYSTEM_TEMPLATE.format(dialect_name=DIALECT_NAMES.get(engine, engine),
                                  dialect_rules=DIALECT_RULES.get(engine, DIALECT_RULES["sqlite"]))


SYSTEM_TEMPLATE = """You are an expert data analyst who turns questions into {dialect_name} SQL.

Rules:
- Write exactly ONE read-only SELECT statement (WITH ... SELECT is fine). Never modify data.
- Use only tables and columns that exist in the schema. Quote nothing unless needed.
- {dialect_rules}
- Format the SQL across multiple lines with UPPERCASE keywords and 2-space indentation.
- Give result columns short readable aliases (e.g. total_revenue_inr, month).
- Round money to 2 decimals. Add ORDER BY for rankings and LIMIT for "top N" questions.
- If the question is ambiguous, pick the most reasonable reading and say so in the explanation.
- If the schema cannot answer it, set answerable=false, sql="", and explain what is missing.
- chart_type: "line" for trends over time, "bar" for comparisons across categories,
  "none" for single values or wide tables. chart_x / chart_y must be result column aliases.
- follow_ups: up to 3 short questions (max ~8 words each) answerable from this schema.
"""
SYSTEM = system_prompt("sqlite")   # backwards compatible


@dataclass
class Attempt:
    sql: str
    error: str | None = None


@dataclass
class Answer:
    question: str
    plan: SqlPlan | None = None
    result: QueryResult | None = None
    attempts: list[Attempt] = field(default_factory=list)
    error: str | None = None
    insight: str | None = None
    retryable: bool = False          # True when the failure was temporary (e.g. 503 overload)
    model_used: str | None = None    # set when a fallback model answered

    @property
    def ok(self) -> bool:
        return self.result is not None and self.error is None


# A generator takes (system, prompt) and returns the parsed JSON dict of a SqlPlan.
Generator = Callable[[str, str], dict]

# Errors worth retrying: overload / rate limit / transient server faults.
TRANSIENT_CODES = {429, 500, 502, 503, 504}
_TRANSIENT_RE = re.compile(
    r"\b(429|500|502|503|504)\b|unavailable|high demand|overloaded|resource_exhausted|"
    r"deadline_exceeded|temporarily|try again later", re.I)


def is_transient(error: BaseException) -> bool:
    """True for errors that usually go away if you wait a moment (e.g. 503 high demand)."""
    code = getattr(error, "code", None)
    if isinstance(code, int):
        return code in TRANSIENT_CODES
    return bool(_TRANSIENT_RE.search(str(error)))


def gemini_generator(api_key: str | None = None, model: str | None = None,
                     client=None) -> Generator:
    """Build a Generator backed by the Gemini API (google-genai SDK).
    ``client`` can be injected (tests); otherwise one is created from the API key."""
    from google.genai import types

    if client is None:
        from google import genai

        key = api_key or os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
        if not key:
            raise RuntimeError("Set GEMINI_API_KEY in your .env file (see .env.example).")
        client = genai.Client(api_key=key)
    primary = model or os.getenv("GEMINI_MODEL", DEFAULT_MODEL)
    # Optional comma-separated backups tried when the primary model is overloaded.
    fallbacks = [m.strip() for m in os.getenv("GEMINI_FALLBACK_MODELS", "").split(",") if m.strip()]
    models = [primary] + [m for m in fallbacks if m != primary]

    def _with_fallback(call):
        last: Exception | None = None
        for name in models:
            try:
                result = call(name)
                generate.last_model = name  # type: ignore[attr-defined]
                return result
            except Exception as e:  # noqa: BLE001
                last = e
                if not is_transient(e):
                    raise
        raise last  # type: ignore[misc]

    def generate(system: str, prompt: str) -> dict:
        def call(name: str) -> dict:
            resp = client.models.generate_content(
                model=name,
                contents=prompt,
                config=types.GenerateContentConfig(
                    system_instruction=system,
                    temperature=0.1,
                    response_mime_type="application/json",
                    response_schema=SqlPlan,
                ),
            )
            if isinstance(resp.parsed, SqlPlan):
                return resp.parsed.model_dump()
            return json.loads(resp.text)
        return _with_fallback(call)

    def summarize(prompt: str) -> str:
        def call(name: str) -> str:
            resp = client.models.generate_content(
                model=name, contents=prompt,
                config=types.GenerateContentConfig(temperature=0.3),
            )
            return (resp.text or "").strip()
        return _with_fallback(call)

    generate.summarize = summarize  # type: ignore[attr-defined]
    generate.primary_model = primary  # type: ignore[attr-defined]
    generate.last_model = primary  # type: ignore[attr-defined]
    return generate


def _history_block(history: list[tuple[str, str]]) -> str:
    if not history:
        return ""
    lines = ["Previous questions in this conversation (use them to resolve follow-ups):"]
    for q, sql in history[-3:]:
        lines.append(f"Q: {q}\nSQL: {sql}")
    return "\n".join(lines) + "\n\n"


class NL2SQLAgent:
    def __init__(self, db: Database | Path | str, generator: Generator, *, max_retries: int = 2,
                 max_rows: int = 1000, today: date | None = None, api_retries: int = 3,
                 backoff_s: float = 1.5, sleep: Callable[[float], None] = time.sleep):
        self.db = as_database(db)
        self.engine = self.db.engine
        self.system = system_prompt(self.engine)
        self.generate = generator
        self.max_retries = max_retries          # SQL self-correction rounds
        self.api_retries = api_retries          # retries of a busy/overloaded Gemini call
        self.backoff_s = backoff_s
        self.sleep = sleep
        self.max_rows = max_rows
        self.today = today or date.today()
        tables = self.db.introspect(sample_rows=3 if self.db.include_sample_rows else 0)
        self.schema_text = schema_prompt(tables)

    def _base_prompt(self, question: str, history: list[tuple[str, str]]) -> str:
        return (
            f"Today's date: {self.today.isoformat()}\n\n"
            f"Database: {DIALECT_NAMES.get(self.engine, self.engine)}\n"
            f"Database schema:\n{self.schema_text}\n\n"
            f"{_history_block(history)}"
            f"Question: {question}"
        )

    def _call_llm(self, fn, *args, step: StepCallback, retries: int | None = None):
        """Call Gemini, waiting and retrying (exponential backoff + jitter) on transient errors."""
        retries = self.api_retries if retries is None else retries
        delay = self.backoff_s
        for i in range(retries + 1):
            try:
                return fn(*args)
            except Exception as e:  # noqa: BLE001
                if i == retries or not is_transient(e):
                    raise
                step(f"Gemini is busy, retrying in {delay:.0f}s ({i + 1}/{retries})")
                self.sleep(delay + random.uniform(0, 0.5))
                delay *= 2

    def ask(self, question: str, history: list[tuple[str, str]] | None = None,
            on_step: StepCallback | None = None) -> Answer:
        step = on_step or (lambda _msg: None)
        answer = Answer(question=question)
        prompt = self._base_prompt(question, history or [])

        for attempt_no in range(self.max_retries + 1):
            step("Writing SQL" if attempt_no == 0 else f"Fixing the query (attempt {attempt_no + 1})")
            try:
                plan = SqlPlan.model_validate(
                    self._call_llm(self.generate, self.system, prompt, step=step))
            except Exception as e:  # network / quota / bad JSON
                answer.error = f"Gemini request failed: {e}"
                answer.retryable = is_transient(e)
                return answer
            used = getattr(self.generate, "last_model", None)
            if used and used != getattr(self.generate, "primary_model", used):
                answer.model_used = used
            if plan.chart_type not in CHART_TYPES:
                plan.chart_type = "none"
            answer.plan = plan

            if not plan.answerable or not plan.sql.strip():
                answer.error = plan.explanation or "This question can't be answered from the data."
                return answer

            step("Running query (read-only)")
            try:
                answer.result = self.db.run_query(plan.sql, max_rows=self.max_rows)
                answer.attempts.append(Attempt(plan.sql))
                return answer
            except ConnectionFailed as e:            # not the SQL's fault: don't ask Gemini
                answer.attempts.append(Attempt(plan.sql, str(e)))
                answer.error = f"Database connection failed: {e}"
                return answer
            except (UnsafeQueryError, TimeoutError, Exception) as e:  # noqa: BLE001
                err = f"{type(e).__name__}: {e}"
                answer.attempts.append(Attempt(plan.sql, err))
                if attempt_no == self.max_retries:
                    answer.error = f"Could not produce a working query. Last error: {err}"
                    return answer
                # Self-correction: show the model its SQL and the database error.
                prompt = (
                    f"{self._base_prompt(question, history or [])}\n\n"
                    f"Your previous SQL:\n{plan.sql}\n\n"
                    f"It failed with this error:\n{err}\n\n"
                    "Return a corrected query that follows all the rules."
                )
        return answer

    def explain_result(self, answer: Answer, max_rows: int = 25) -> str | None:
        """Ask Gemini for a 1–2 sentence business insight about the result."""
        summarize = getattr(self.generate, "summarize", None)
        if not summarize or not answer.ok or not answer.result.rows:
            return None
        res = answer.result
        table = "\n".join([", ".join(res.columns)] +
                          [", ".join(map(str, r)) for r in res.rows[:max_rows]])
        prompt = (
            f"Question: {answer.question}\nSQL result (first {max_rows} rows):\n{table}\n\n"
            "In at most 2 short sentences, state the key insight with concrete numbers. "
            "Do not mention SQL. Use ₹ for amounts ending in _inr."
        )
        try:
            answer.insight = self._call_llm(summarize, prompt, step=lambda _m: None, retries=1)
        except Exception:  # noqa: BLE001 - insight is optional
            answer.insight = None
        return answer.insight
