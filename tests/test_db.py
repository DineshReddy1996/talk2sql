import pytest

from talk2sql.db import UnsafeQueryError, clean_sql, introspect, run_query, schema_prompt
from talk2sql.seed import build


@pytest.fixture(scope="module")
def db(tmp_path_factory):
    return build(tmp_path_factory.mktemp("d") / "shop.db", n_customers=50, n_orders=200)


def test_select_works(db):
    res = run_query(db, "SELECT COUNT(*) AS n FROM customers")
    assert res.columns == ["n"] and res.rows == [(50,)]


def test_cte_and_join_work(db):
    res = run_query(db, """
        WITH rev AS (
          SELECT o.customer_id, SUM(i.quantity * i.unit_price_inr) AS r
          FROM orders o JOIN order_items i ON i.order_id = o.id GROUP BY 1)
        SELECT customer_id, r FROM rev ORDER BY r DESC LIMIT 3""")
    assert len(res.rows) == 3


@pytest.mark.parametrize("sql", [
    "DELETE FROM customers",
    "UPDATE products SET price_inr = 0",
    "INSERT INTO products VALUES (999, 'x', 'y', 1)",
    "DROP TABLE orders",
    "CREATE TABLE evil (x)",
    "ATTACH DATABASE 'other.db' AS other",
    "PRAGMA writable_schema = ON",
    "SELECT load_extension('evil')",
])
def test_writes_and_dangerous_ops_blocked(db, sql):
    with pytest.raises(UnsafeQueryError):
        run_query(db, sql)
    # Data is untouched.
    assert run_query(db, "SELECT COUNT(*) FROM customers").rows == [(50,)]


def test_multiple_statements_blocked(db):
    with pytest.raises(UnsafeQueryError):
        run_query(db, "SELECT 1; DROP TABLE customers")


def test_row_cap_truncates(db):
    res = run_query(db, "SELECT * FROM orders", max_rows=10)
    assert len(res.rows) == 10 and res.truncated


def test_runaway_query_times_out(db):
    slow = ("WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM c) "
            "SELECT MAX(x) FROM c")
    with pytest.raises(TimeoutError):
        run_query(db, slow, timeout_s=0.3)


def test_clean_sql_strips_fences_and_semicolons():
    assert clean_sql("```sql\nSELECT 1;\n```") == "SELECT 1"
    assert clean_sql("  SELECT 2 ;  ") == "SELECT 2"


def test_introspect_and_prompt(db):
    tables = {t.name: t for t in introspect(db)}
    assert set(tables) == {"customers", "products", "orders", "order_items"}
    assert ("customer_id", "customers", "id") in tables["orders"].foreign_keys
    text = schema_prompt(list(tables.values()))
    assert "TABLE orders" in text and "-> customers.id" in text
