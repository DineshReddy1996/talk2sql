"""Command-line use:  python -m talk2sql "top 5 products by revenue" [--db path.db]"""

from __future__ import annotations

import argparse
import sys

from dotenv import load_dotenv

from .agent import NL2SQLAgent, gemini_generator
from .seed import DEFAULT_DB, build


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    p = argparse.ArgumentParser(prog="talk2sql", description="Ask a SQLite database in English.")
    p.add_argument("question")
    p.add_argument("--db", default=str(DEFAULT_DB), help="SQLite file (default: sample shop DB)")
    p.add_argument("--rows", type=int, default=20, help="rows to print")
    args = p.parse_args(argv)

    if args.db == str(DEFAULT_DB) and not DEFAULT_DB.exists():
        build(DEFAULT_DB)

    agent = NL2SQLAgent(args.db, gemini_generator())
    ans = agent.ask(args.question)
    for i, a in enumerate(ans.attempts, 1):
        print(f"-- attempt {i}{' FAILED: ' + a.error if a.error else ''}\n{a.sql}\n")
    if not ans.ok:
        print(f"Error: {ans.error}", file=sys.stderr)
        return 1
    print(ans.plan.explanation, "\n")
    res = ans.result
    widths = [max(len(str(c)), *(len(str(r[i])) for r in res.rows[:args.rows])) if res.rows
              else len(str(c)) for i, c in enumerate(res.columns)]
    print(" | ".join(str(c).ljust(w) for c, w in zip(res.columns, widths)))
    print("-+-".join("-" * w for w in widths))
    for r in res.rows[:args.rows]:
        print(" | ".join(str(v).ljust(w) for v, w in zip(r, widths)))
    print(f"\n{len(res.rows)} row(s){' (truncated)' if res.truncated else ''}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
