import sqlite3
import os
import sys
import csv
import shutil
from datetime import datetime

DB_NAME = "pharmacy.db"

def get_resource_path(rel_path):
    if getattr(sys, 'frozen', False):
        base = sys._MEIPASS
    else:
        base = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(base, rel_path)

def get_db():
    conn = sqlite3.connect(DB_NAME)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn

def backup_db(label="manual"):
    if not os.path.exists(DB_NAME):
        return None
    os.makedirs("backups", exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    dest = os.path.join("backups", f"pharmacy_{label}_{ts}.db")
    shutil.copy2(DB_NAME, dest)
    return dest

def import_drugs_from_csv(csv_path, conn=None, update_prices=False):
    close_after = False
    if conn is None:
        conn = get_db()
        close_after = True

    c = conn.cursor()
    existing = {r[0].strip().lower(): r[1] for r in c.execute("SELECT name, id FROM items").fetchall() if r[0]}

    to_insert = []
    to_update = []
    skipped = 0

    with open(csv_path, "r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            name_en = (row.get("commercial_name_en") or row.get("name") or "").strip()
            if not name_en:
                skipped += 1
                continue
            name_ar = (row.get("commercial_name_ar") or row.get("name_ar") or "").strip()
            generic = (row.get("scientific_name") or row.get("generic_name") or "").strip()
            company = (row.get("manufacturer") or row.get("company") or "").strip()
            drug_class = (row.get("drug_class") or "").strip()
            route = (row.get("route") or "").strip()
            barcode = (row.get("barcode") or "").strip() or None
            try:
                price = float(row.get("price_egp") or row.get("public_price") or 0)
            except (ValueError, TypeError):
                price = 0.0

            key = name_en.lower()
            if key in existing:
                if update_prices and price > 0:
                    to_update.append((price, name_ar, generic, company, drug_class, route, existing[key]))
                else:
                    skipped += 1
                continue

            existing[key] = -1
            # min_stock = 0 للأصناف المستوردة حتى لا تمتلئ شاشة النواقص بـ 25 ألف صنف
            to_insert.append((
                barcode, "", name_en, name_ar, generic, company, drug_class, route, "",
                1, price, 0.0, 0.0, 0, 0
            ))

    if to_insert:
        c.executemany("""
            INSERT INTO items (
                barcode, short_code, name, name_ar, generic_name, company,
                drug_class, route, shelf, units_per_pack, public_price,
                last_purchase_discount, last_real_cost, min_stock, is_imported
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, to_insert)

    if to_update:
        c.executemany("""
            UPDATE items
            SET public_price = ?,
                name_ar = CASE WHEN name_ar = '' THEN ? ELSE name_ar END,
                generic_name = CASE WHEN generic_name = '' THEN ? ELSE generic_name END,
                company = CASE WHEN company = '' THEN ? ELSE company END,
                drug_class = CASE WHEN drug_class = '' THEN ? ELSE drug_class END,
                route = CASE WHEN route = '' THEN ? ELSE route END
            WHERE id = ?
        """, to_update)

    conn.commit()
    if close_after:
        conn.close()
    return len(to_insert), len(to_update), skipped

def init_db():
    conn = get_db()
    c = conn.cursor()

    # 1. إعدادات الصيدلية والنظام
    c.execute("""
    CREATE TABLE IF NOT EXISTS settings (
        key TEXT PRIMARY KEY,
        value TEXT
    )
    """)

    # 2. الأصناف / الأدوية
    c.execute("""
    CREATE TABLE IF NOT EXISTS items (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        barcode TEXT UNIQUE,
        short_code TEXT,
        name TEXT NOT NULL,
        name_ar TEXT DEFAULT '',
        generic_name TEXT DEFAULT '',
        company TEXT DEFAULT '',
        drug_class TEXT DEFAULT '',
        route TEXT DEFAULT '',
        shelf TEXT DEFAULT '',
        units_per_pack INTEGER DEFAULT 1,
        public_price REAL NOT NULL DEFAULT 0,
        last_purchase_discount REAL DEFAULT 0,
        last_real_cost REAL DEFAULT 0,
        min_stock INTEGER DEFAULT 0,
        is_imported INTEGER DEFAULT 0
    )
    """)

    # 3. التشغيلات وتواريخ الصلاحية (Batch / Expiry)
    c.execute("""
    CREATE TABLE IF NOT EXISTS batches (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        item_id INTEGER NOT NULL,
        packs INTEGER DEFAULT 0,
        parts INTEGER DEFAULT 0,
        expiry_date TEXT NOT NULL,
        real_unit_cost REAL DEFAULT 0,
        FOREIGN KEY (item_id) REFERENCES items(id) ON DELETE CASCADE
    )
    """)

    # 4. العملاء والآجل والنقاط
    c.execute("""
    CREATE TABLE IF NOT EXISTS customers (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        phone TEXT,
        address TEXT,
        debt REAL DEFAULT 0,
        credit_limit REAL DEFAULT 0,
        discount_local REAL DEFAULT 0,
        discount_imported REAL DEFAULT 0,
        cash_only INTEGER DEFAULT 0,
        points INTEGER DEFAULT 0,
        last_visit TEXT
    )
    """)

    # 5. الموردين / المخازن
    c.execute("""
    CREATE TABLE IF NOT EXISTS suppliers (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        phone TEXT,
        balance REAL DEFAULT 0,
        notes TEXT
    )
    """)

    # 6. الموظفين / العاملين
    c.execute("""
    CREATE TABLE IF NOT EXISTS employees (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        username TEXT UNIQUE NOT NULL,
        password TEXT NOT NULL,
        role TEXT DEFAULT 'cashier'
    )
    """)

    # 7. فواتير المبيعات
    c.execute("""
    CREATE TABLE IF NOT EXISTS sales (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        customer_id INTEGER DEFAULT 1,
        employee_name TEXT DEFAULT 'مدير الصيدلية',
        total_before REAL NOT NULL,
        discount REAL DEFAULT 0,
        vat REAL DEFAULT 0,
        total_after REAL NOT NULL,
        paid REAL NOT NULL,
        remaining REAL DEFAULT 0,
        notes TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (customer_id) REFERENCES customers(id)
    )
    """)

    # 8. تفاصيل فاتورة البيع
    c.execute("""
    CREATE TABLE IF NOT EXISTS sale_items (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        sale_id INTEGER NOT NULL,
        item_id INTEGER NOT NULL,
        packs INTEGER DEFAULT 0,
        parts INTEGER DEFAULT 0,
        unit_price REAL NOT NULL,
        unit_cost REAL DEFAULT 0,
        discount REAL DEFAULT 0,
        line_total REAL NOT NULL,
        FOREIGN KEY (sale_id) REFERENCES sales(id) ON DELETE CASCADE,
        FOREIGN KEY (item_id) REFERENCES items(id)
    )
    """)

    # 9. فواتير المشتريات
    c.execute("""
    CREATE TABLE IF NOT EXISTS purchases (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        supplier_id INTEGER,
        invoice_ref TEXT,
        total_public REAL NOT NULL,
        total_net REAL NOT NULL,
        cash_discount REAL DEFAULT 0,
        paid REAL DEFAULT 0,
        remaining REAL DEFAULT 0,
        claim_month TEXT,
        notes TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (supplier_id) REFERENCES suppliers(id)
    )
    """)

    # 10. تفاصيل فاتورة الشراء
    c.execute("""
    CREATE TABLE IF NOT EXISTS purchase_items (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        purchase_id INTEGER NOT NULL,
        item_id INTEGER NOT NULL,
        packs INTEGER DEFAULT 0,
        bonus INTEGER DEFAULT 0,
        public_price REAL NOT NULL,
        discount_pct REAL DEFAULT 0,
        extra_discount_pct REAL DEFAULT 0,
        net_price REAL NOT NULL,
        real_unit_cost REAL DEFAULT 0,
        expiry_date TEXT,
        FOREIGN KEY (purchase_id) REFERENCES purchases(id) ON DELETE CASCADE,
        FOREIGN KEY (item_id) REFERENCES items(id)
    )
    """)

    # 11. المصروفات والواردات اليومية
    c.execute("""
    CREATE TABLE IF NOT EXISTS expenses (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        kind TEXT NOT NULL,
        title TEXT NOT NULL,
        amount REAL NOT NULL,
        notes TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """)

    # 12. تقفيل اليوم والشيفت
    c.execute("""
    CREATE TABLE IF NOT EXISTS daily_closings (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        closing_type TEXT DEFAULT 'day',
        employee_name TEXT,
        total_sales REAL DEFAULT 0,
        total_purchases REAL DEFAULT 0,
        total_expenses REAL DEFAULT 0,
        net_cash REAL DEFAULT 0,
        backup_file TEXT,
        notes TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """)

    # ترقية تلقائية لقواعد البيانات القديمة بدون مسح أي بيانات
    migrations = [
        ("items", "name_ar", "TEXT DEFAULT ''"),
        ("items", "drug_class", "TEXT DEFAULT ''"),
        ("items", "route", "TEXT DEFAULT ''"),
        ("items", "last_real_cost", "REAL DEFAULT 0"),
        ("batches", "real_unit_cost", "REAL DEFAULT 0"),
        ("customers", "last_visit", "TEXT"),
        ("suppliers", "notes", "TEXT"),
        ("sales", "employee_name", "TEXT DEFAULT 'مدير الصيدلية'"),
        ("sale_items", "unit_cost", "REAL DEFAULT 0"),
        ("purchase_items", "real_unit_cost", "REAL DEFAULT 0"),
    ]
    for tbl, col, col_def in migrations:
        existing_cols = [r[1] for r in c.execute(f"PRAGMA table_info({tbl})").fetchall()]
        if col not in existing_cols:
            c.execute(f"ALTER TABLE {tbl} ADD COLUMN {col} {col_def}")

    # فهارس لتسريع البحث وسط 25,000+ دواء
    c.execute("CREATE INDEX IF NOT EXISTS idx_items_name ON items(name)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_items_name_ar ON items(name_ar)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_items_generic ON items(generic_name)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_items_barcode ON items(barcode)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_items_short_code ON items(short_code)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_batches_item_id ON batches(item_id)")

    # الإعدادات الافتراضية
    default_settings = {
        "pharmacy_name_ar": "صيدلية تجريبية",
        "pharmacy_name_en": "Demo Pharmacy",
        "phone": "",
        "address": "دسوق - كفر الشيخ",
        "tax_number": "",
        "commercial_reg": "",
        "prevent_negative_stock": "0",
        "allow_duplicate_item": "0",
        "remove_shortage_on_purchase": "1",
        "auto_backup_on_close": "1",
        "egyptian_drugs_seeded": "0",
    }
    for k, v in default_settings.items():
        c.execute("INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)", (k, v))

    if c.execute("SELECT COUNT(*) FROM customers").fetchone()[0] == 0:
        c.execute("INSERT INTO customers (name, cash_only) VALUES ('عميل نقدي', 1)")

    if c.execute("SELECT COUNT(*) FROM suppliers").fetchone()[0] == 0:
        c.execute("INSERT INTO suppliers (name) VALUES ('مخزن جولدن التجريبي')")

    if c.execute("SELECT COUNT(*) FROM employees").fetchone()[0] == 0:
        c.execute("INSERT INTO employees (name, username, password, role) VALUES ('مدير الصيدلية', 'admin', '1234', 'admin')")

    # استيراد قاعدة بيانات الأدوية المصرية تلقائياً أول مرة
    seeded_row = c.execute("SELECT value FROM settings WHERE key = 'egyptian_drugs_seeded'").fetchone()
    items_count = c.execute("SELECT COUNT(*) FROM items").fetchone()[0]
    csv_path = get_resource_path(os.path.join("data", "egyptian-drugs.csv"))
    if (not seeded_row or seeded_row[0] != "1") and items_count < 1000 and os.path.exists(csv_path):
        added, _, _ = import_drugs_from_csv(csv_path, conn=conn, update_prices=False)
        c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('egyptian_drugs_seeded', '1')")
        print(f"Loaded {added} Egyptian drugs from database.")

    conn.commit()
    conn.close()

if __name__ == "__main__":
    init_db()
    print("Database initialized successfully.")
