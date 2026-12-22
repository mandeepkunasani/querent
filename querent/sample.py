"""Monsoon Market: a deterministic sample dataset of a retail chain in India.

The same rows load into SQLite or PostgreSQL, so the eval set scores both.
"""
from __future__ import annotations

import datetime as dt
import random
import sqlite3
from pathlib import Path

DDL = """
CREATE TABLE cities (id INTEGER PRIMARY KEY, name TEXT NOT NULL, state TEXT NOT NULL, region TEXT NOT NULL);
CREATE TABLE stores (id INTEGER PRIMARY KEY, name TEXT NOT NULL, city_id INTEGER NOT NULL REFERENCES cities(id), opened_on DATE NOT NULL, size_sqft INTEGER NOT NULL);
CREATE TABLE categories (id INTEGER PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE products (id INTEGER PRIMARY KEY, name TEXT NOT NULL, category_id INTEGER NOT NULL REFERENCES categories(id), unit_price NUMERIC(10,2) NOT NULL, is_organic BOOLEAN NOT NULL);
CREATE TABLE customers (id INTEGER PRIMARY KEY, full_name TEXT NOT NULL, city_id INTEGER NOT NULL REFERENCES cities(id), joined_on DATE NOT NULL, loyalty_tier TEXT NOT NULL);
CREATE TABLE orders (id INTEGER PRIMARY KEY, store_id INTEGER NOT NULL REFERENCES stores(id), customer_id INTEGER NOT NULL REFERENCES customers(id), ordered_on DATE NOT NULL, channel TEXT NOT NULL, status TEXT NOT NULL);
CREATE TABLE order_items (id INTEGER PRIMARY KEY, order_id INTEGER NOT NULL REFERENCES orders(id), product_id INTEGER NOT NULL REFERENCES products(id), quantity INTEGER NOT NULL, unit_price NUMERIC(10,2) NOT NULL, discount NUMERIC(4,2) NOT NULL);
CREATE TABLE payments (id INTEGER PRIMARY KEY, order_id INTEGER NOT NULL REFERENCES orders(id), method TEXT NOT NULL, amount NUMERIC(12,2) NOT NULL, paid_on DATE NOT NULL);
"""

CITIES = [("Chennai", "Tamil Nadu", "South"), ("Bengaluru", "Karnataka", "South"), ("Hyderabad", "Telangana", "South"),
          ("Vijayawada", "Andhra Pradesh", "South"), ("Mumbai", "Maharashtra", "West"), ("Pune", "Maharashtra", "West"),
          ("Delhi", "Delhi", "North"), ("Kolkata", "West Bengal", "East")]
CATALOG = {
    "Grains": ["Sona Masoori Rice 5kg", "Basmati Rice 1kg", "Whole Wheat Atta 5kg", "Ragi Flour 1kg", "Poha 500g", "Rava 1kg", "Foxtail Millet 1kg"],
    "Spices": ["Turmeric Powder 200g", "Red Chilli Powder 200g", "Garam Masala 100g", "Cumin Seeds 200g", "Sambar Powder 200g", "Black Pepper 100g", "Cardamom 50g"],
    "Dairy": ["Toned Milk 1L", "Curd 500g", "Paneer 200g", "Ghee 500ml", "Butter 100g", "Buttermilk 500ml"],
    "Snacks": ["Murukku 200g", "Banana Chips 200g", "Mixture 400g", "Masala Peanuts 200g", "Khakhra 200g", "Mathri 250g", "Ribbon Pakoda 200g"],
    "Beverages": ["Filter Coffee 500g", "Assam Tea 250g", "Masala Chai Mix 200g", "Rose Milk Syrup 750ml", "Coconut Water 1L", "Mango Lassi 200ml"],
    "Produce": ["Tomatoes 1kg", "Onions 1kg", "Bananas 12pc", "Alphonso Mangoes 1kg", "Curry Leaves Bunch", "Green Chillies 250g", "Drumsticks 500g"],
    "Personal Care": ["Neem Soap 100g", "Coconut Oil 500ml", "Herbal Shampoo 200ml", "Sandal Talc 100g", "Toothpaste 150g"],
    "Household": ["Dish Wash Bar", "Floor Cleaner 1L", "Agarbatti Pack", "Steel Scrubber", "Matchbox Pack"],
}
FIRST = ["Aarav", "Diya", "Karthik", "Meera", "Rohan", "Ananya", "Vikram", "Lakshmi", "Arjun", "Priya", "Sai", "Kavya",
         "Rahul", "Sneha", "Harsha", "Divya", "Naveen", "Pooja", "Ravi", "Keerthi", "Imran", "Fatima", "Joseph", "Anjali"]
LAST = ["Reddy", "Iyer", "Sharma", "Nair", "Rao", "Gupta", "Menon", "Patel", "Das", "Khan", "Kumar", "Singh", "Pillai", "Joshi"]
CHANNELS = [("in_store", 55), ("app", 30), ("web", 15)]
STATUS = [("delivered", 86), ("returned", 5), ("cancelled", 9)]
METHODS = [("UPI", 58), ("Card", 22), ("Cash", 14), ("Wallet", 6)]
TIERS = [("Bronze", 60), ("Silver", 28), ("Gold", 12)]


def _pick(rng: random.Random, weighted):
    return rng.choices([w[0] for w in weighted], [w[1] for w in weighted])[0]


def rows(seed: int = 7) -> dict[str, list[tuple]]:
    rng = random.Random(seed)
    data: dict[str, list[tuple]] = {k: [] for k in ["cities", "stores", "categories", "products", "customers", "orders", "order_items", "payments"]}
    for i, c in enumerate(CITIES, 1):
        data["cities"].append((i, *c))
    sid = 0
    for ci, (city, _, _) in enumerate(CITIES, 1):
        for label in (["Central", "Lakeside"] if ci <= 5 else ["Central"]) + (["Metro"] if city in ("Chennai", "Bengaluru", "Mumbai") else []):
            sid += 1
            opened = dt.date(2019, 1, 1) + dt.timedelta(days=rng.randrange(0, 2000))
            data["stores"].append((sid, f"Monsoon {city} {label}", ci, opened.isoformat(), rng.randrange(4, 22) * 500))
    pid = 0
    for ki, (cat, items) in enumerate(CATALOG.items(), 1):
        data["categories"].append((ki, cat))
        for name in items:
            pid += 1
            price = round(rng.uniform(25, 650) / 5) * 5
            data["products"].append((pid, name, ki, float(price), rng.random() < 0.3))
    for cid in range(1, 701):
        name = f"{rng.choice(FIRST)} {rng.choice(LAST)}"
        joined = dt.date(2022, 1, 1) + dt.timedelta(days=rng.randrange(0, 1400))
        data["customers"].append((cid, name, rng.randrange(1, len(CITIES) + 1), joined.isoformat(), _pick(rng, TIERS)))
    stores_by_city: dict[int, list[int]] = {}
    for s in data["stores"]:
        stores_by_city.setdefault(s[2], []).append(s[0])
    start = dt.date(2025, 1, 1)
    oid = iid = 0
    for _ in range(5000):
        oid += 1
        cust = data["customers"][rng.randrange(len(data["customers"]))]
        store = rng.choice(stores_by_city[cust[2]])
        day = start + dt.timedelta(days=min(rng.randrange(0, 720), rng.randrange(0, 720) + 200))
        status = _pick(rng, STATUS)
        data["orders"].append((oid, store, cust[0], day.isoformat(), _pick(rng, CHANNELS), status))
        total = 0.0
        for prod in rng.sample(data["products"], rng.randint(1, 4)):
            iid += 1
            qty = rng.choice([1, 1, 1, 2, 2, 3, 5])
            disc = rng.choice([0, 0, 0, 0.05, 0.1, 0.15])
            data["order_items"].append((iid, oid, prod[0], qty, prod[3], disc))
            total += qty * prod[3] * (1 - disc)
        if status != "cancelled":
            data["payments"].append((len(data["payments"]) + 1, oid, _pick(rng, METHODS), round(total, 2), day.isoformat()))
    return data


def build_sqlite(path: str | Path, seed: int = 7) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()
    conn = sqlite3.connect(path)
    conn.executescript(DDL.replace("BOOLEAN", "INTEGER"))
    for table, rs in rows(seed).items():
        if rs:
            conn.executemany(f"INSERT INTO {table} VALUES ({','.join('?' * len(rs[0]))})", rs)
    conn.commit()
    conn.close()
    return path


def build_postgres(url: str, seed: int = 7) -> None:
    import psycopg
    with psycopg.connect(url, autocommit=True) as conn:
        cur = conn.cursor()
        cur.execute("DROP TABLE IF EXISTS payments, order_items, orders, customers, products, categories, stores, cities CASCADE")
        cur.execute(DDL)
        for table, rs in rows(seed).items():
            with cur.copy(f"COPY {table} FROM STDIN") as cp:
                for r in rs:
                    cp.write_row(r)


GLOSSARY = {
    "revenue": {"sql": "SUM(order_items.quantity * order_items.unit_price * (1 - order_items.discount))",
                "table": "order_items", "filter": "orders.status <> 'cancelled'",
                "means": "money from order lines, after discount, excluding cancelled orders",
                "aliases": ["sales", "turnover", "gmv"]},
    "units sold": {"sql": "SUM(order_items.quantity)", "table": "order_items", "filter": "orders.status <> 'cancelled'",
                   "means": "quantity on order lines, excluding cancelled orders", "aliases": ["units", "quantity sold"]},
    "average order value": {"sql": "ROUND(SUM(payments.amount) / COUNT(DISTINCT payments.order_id), 2)", "table": "payments",
                            "means": "paid amount per paid order", "aliases": ["aov"]},
    "amount paid": {"sql": "SUM(payments.amount)", "table": "payments", "means": "total collected payments",
                    "aliases": ["collections", "payments total", "spent", "spend", "paid"]},
}
