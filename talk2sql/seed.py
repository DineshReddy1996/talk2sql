"""Create a realistic sample e-commerce SQLite database to play with.

Run:  python -m talk2sql.seed            (writes data/shop.db)
      python -m talk2sql.seed my.db      (custom path)
"""

from __future__ import annotations

import random
import sqlite3
import sys
from datetime import date, timedelta
from pathlib import Path

DEFAULT_DB = Path("data") / "shop.db"

SCHEMA = """
CREATE TABLE customers (
    id          INTEGER PRIMARY KEY,
    name        TEXT NOT NULL,
    email       TEXT NOT NULL UNIQUE,
    city        TEXT NOT NULL,
    state       TEXT NOT NULL,
    segment     TEXT NOT NULL CHECK (segment IN ('Consumer', 'Corporate', 'Small Business')),
    signup_date DATE NOT NULL
);

CREATE TABLE products (
    id        INTEGER PRIMARY KEY,
    name      TEXT NOT NULL,
    category  TEXT NOT NULL,
    price_inr REAL NOT NULL
);

CREATE TABLE orders (
    id          INTEGER PRIMARY KEY,
    customer_id INTEGER NOT NULL REFERENCES customers(id),
    order_date  DATE NOT NULL,
    status      TEXT NOT NULL CHECK (status IN ('Delivered', 'Shipped', 'Cancelled', 'Returned')),
    channel     TEXT NOT NULL CHECK (channel IN ('Web', 'Mobile App', 'Store'))
);

CREATE TABLE order_items (
    id             INTEGER PRIMARY KEY,
    order_id       INTEGER NOT NULL REFERENCES orders(id),
    product_id     INTEGER NOT NULL REFERENCES products(id),
    quantity       INTEGER NOT NULL,
    unit_price_inr REAL NOT NULL
);

CREATE INDEX idx_orders_customer ON orders(customer_id);
CREATE INDEX idx_orders_date ON orders(order_date);
CREATE INDEX idx_items_order ON order_items(order_id);
"""

CITIES = [
    ("Hyderabad", "Telangana"), ("Bengaluru", "Karnataka"), ("Chennai", "Tamil Nadu"),
    ("Mumbai", "Maharashtra"), ("Pune", "Maharashtra"), ("Delhi", "Delhi"),
    ("Kolkata", "West Bengal"), ("Ahmedabad", "Gujarat"), ("Vijayawada", "Andhra Pradesh"),
    ("Visakhapatnam", "Andhra Pradesh"), ("Jaipur", "Rajasthan"), ("Kochi", "Kerala"),
]
FIRST = ["Aarav", "Diya", "Rahul", "Sneha", "Vikram", "Ananya", "Karthik", "Priya", "Arjun",
         "Meera", "Rohan", "Lakshmi", "Sai", "Kavya", "Aditya", "Nisha", "Ravi", "Pooja"]
LAST = ["Reddy", "Sharma", "Iyer", "Patel", "Rao", "Gupta", "Nair", "Singh", "Das", "Naidu",
        "Kumar", "Mehta", "Joshi", "Varma"]
PRODUCTS = {
    "Electronics": [("Wireless Earbuds", 2499), ("Smartwatch", 5999), ("Power Bank 20000mAh", 1799),
                    ("Bluetooth Speaker", 3499), ("Laptop Stand", 1299), ("Mechanical Keyboard", 4599)],
    "Home & Kitchen": [("Pressure Cooker 5L", 2199), ("Mixer Grinder", 3899), ("Non-stick Tawa", 899),
                       ("Water Purifier", 11999), ("Steel Water Bottle", 499)],
    "Fashion": [("Cotton Kurta", 1199), ("Running Shoes", 3299), ("Denim Jeans", 1899),
                ("Silk Saree", 6499), ("Leather Wallet", 799)],
    "Books": [("Python Crash Course", 699), ("Atomic Habits", 499), ("System Design Interview", 1499),
              ("Wings of Fire", 299)],
    "Grocery": [("Basmati Rice 5kg", 749), ("Filter Coffee 500g", 399), ("Cold-pressed Oil 1L", 459),
                ("Dry Fruits Mix 1kg", 1299)],
}


def build(db_path: Path | str = DEFAULT_DB, *, seed: int = 42, n_customers: int = 400,
          n_orders: int = 3000) -> Path:
    """(Re)create the sample database at db_path. Deterministic for a given seed."""
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if db_path.exists():
        db_path.unlink()

    rng = random.Random(seed)
    start, end = date(2025, 1, 1), date(2026, 12, 15)
    span = (end - start).days

    con = sqlite3.connect(db_path)
    try:
        con.executescript(SCHEMA)

        customers = []
        for cid in range(1, n_customers + 1):
            first, last = rng.choice(FIRST), rng.choice(LAST)
            city, state = rng.choice(CITIES)
            customers.append((
                cid, f"{first} {last}", f"{first.lower()}.{last.lower()}{cid}@example.com",
                city, state, rng.choices(["Consumer", "Corporate", "Small Business"], [6, 2, 2])[0],
                (start + timedelta(days=rng.randint(0, span - 30))).isoformat(),
            ))
        con.executemany("INSERT INTO customers VALUES (?,?,?,?,?,?,?)", customers)

        products, pid = [], 0
        for category, items in PRODUCTS.items():
            for name, price in items:
                pid += 1
                products.append((pid, name, category, float(price)))
        con.executemany("INSERT INTO products VALUES (?,?,?,?)", products)

        orders, items, item_id = [], [], 0
        for oid in range(1, n_orders + 1):
            cust = rng.choice(customers)
            signup = date.fromisoformat(cust[6])
            # More orders in Oct-Nov (festive season) to make trends interesting.
            od = signup + timedelta(days=rng.randint(0, max(1, (end - signup).days)))
            if rng.random() < 0.15:
                od = date(rng.choice([2025, 2026]), rng.choice([10, 11]), rng.randint(1, 28))
                od = min(max(od, signup), end)
            status = rng.choices(["Delivered", "Shipped", "Cancelled", "Returned"], [80, 8, 7, 5])[0]
            channel = rng.choices(["Web", "Mobile App", "Store"], [4, 5, 1])[0]
            orders.append((oid, cust[0], od.isoformat(), status, channel))
            for prod in rng.sample(products, rng.choices([1, 2, 3, 4], [5, 3, 2, 1])[0]):
                item_id += 1
                # Occasional discount on the list price.
                unit = round(prod[3] * rng.choice([1, 1, 1, 0.9, 0.85]), 2)
                items.append((item_id, oid, prod[0], rng.choices([1, 2, 3], [7, 2, 1])[0], unit))
        con.executemany("INSERT INTO orders VALUES (?,?,?,?,?)", orders)
        con.executemany("INSERT INTO order_items VALUES (?,?,?,?,?)", items)
        con.commit()
    finally:
        con.close()
    return db_path


if __name__ == "__main__":
    out = build(sys.argv[1] if len(sys.argv) > 1 else DEFAULT_DB)
    print(f"Sample database written to {out}")
