import sqlite3
import os
import shutil
from datetime import datetime

DB_NAME = "pharmacy.db"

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
        generic_name TEXT,
        company TEXT,
        shelf TEXT,
        units_per_pack INTEGER DEFAULT 1,
        public_price REAL NOT NULL DEFAULT 0,
        last_purchase_discount REAL DEFAULT 0,
        last_real_cost REAL DEFAULT 0,
        min_stock INTEGER DEFAULT 2,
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
        kind TEXT NOT NULL, -- 'expense' أو 'income'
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
        closing_type TEXT DEFAULT 'day', -- 'shift' أو 'day'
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
    }
    for k, v in default_settings.items():
        c.execute("INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)", (k, v))

    # بيانات أولية افتراضية لأول تشغيل فقط
    if c.execute("SELECT COUNT(*) FROM customers").fetchone()[0] == 0:
        c.execute("INSERT INTO customers (name, cash_only) VALUES ('عميل نقدي', 1)")

    if c.execute("SELECT COUNT(*) FROM suppliers").fetchone()[0] == 0:
        c.execute("INSERT INTO suppliers (name) VALUES ('مخزن جولدن التجريبي')")

    if c.execute("SELECT COUNT(*) FROM employees").fetchone()[0] == 0:
        c.execute("INSERT INTO employees (name, username, password, role) VALUES ('مدير الصيدلية', 'admin', '1234', 'admin')")

    if c.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 0:
        sample_items = [
            ("62210001", "101", "DAFLON 500MG F.C. TAB.", "Diosmin + Hesperidin", "Servier", "A1", 2, 64.5, 20, 51.6, 5),
            ("62210002", "102", "BIOVIT 12 DEPOT 2 AMP.", "Hydroxocobalamin", "Amoun", "B2", 2, 10.5, 25, 7.88, 10),
            ("62210003", "103", "DURICEF 500MG /5ML SUSP.", "Cefadroxil", "BMS", "C1", 1, 27.0, 25, 20.25, 5),
        ]
        c.executemany("""
            INSERT INTO items (barcode, short_code, name, generic_name, company, shelf, units_per_pack, public_price, last_purchase_discount, last_real_cost, min_stock)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, sample_items)
        c.execute("INSERT INTO batches (item_id, packs, parts, expiry_date, real_unit_cost) VALUES (1, 5, 0, '11-2027', 51.6)")
        c.execute("INSERT INTO batches (item_id, packs, parts, expiry_date, real_unit_cost) VALUES (2, 18, 1, '05-2028', 7.88)")
        c.execute("INSERT INTO batches (item_id, packs, parts, expiry_date, real_unit_cost) VALUES (3, 4, 0, '09-2027', 20.25)")

    conn.commit()
    conn.close()

if __name__ == "__main__":
    init_db()
    print("Database initialized successfully.")
