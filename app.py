import os
import sys
import threading
import webbrowser
from flask import Flask, render_template, request, jsonify
import tempfile
from database import get_db, init_db, backup_db, import_drugs_from_csv

if getattr(sys, 'frozen', False):
    template_folder = os.path.join(sys._MEIPASS, 'templates')
    static_folder = os.path.join(sys._MEIPASS, 'static')
    app = Flask(__name__, template_folder=template_folder, static_folder=static_folder)
else:
    app = Flask(__name__)

@app.context_processor
def inject_settings():
    try:
        conn = get_db()
        s_rows = conn.execute("SELECT key, value FROM settings").fetchall()
        conn.close()
        return {"settings": {r["key"]: r["value"] for r in s_rows}}
    except Exception:
        return {"settings": {}}

# ---- الصفحات الرئيسية ----
@app.route("/")
def index():
    return render_template("index.html", active_page="index")

@app.route("/sales")
def sales_page():
    conn = get_db()
    customers = conn.execute("SELECT id, name FROM customers ORDER BY id ASC").fetchall()
    conn.close()
    return render_template("sales.html", customers=customers, active_page="sales")

@app.route("/purchases")
def purchases_page():
    conn = get_db()
    suppliers = conn.execute("SELECT id, name FROM suppliers ORDER BY id ASC").fetchall()
    conn.close()
    return render_template("purchases.html", suppliers=suppliers, active_page="purchases")

@app.route("/items")
def items_page():
    return render_template("items.html", active_page="items")

@app.route("/shortages")
def shortages_page():
    return render_template("shortages.html", active_page="shortages")

@app.route("/customers")
def customers_page():
    return render_template("customers.html", active_page="customers")

@app.route("/suppliers")
def suppliers_page():
    return render_template("suppliers.html", active_page="suppliers")

@app.route("/closing")
def closing_page():
    return render_template("closing.html", active_page="closing")

@app.route("/settings")
def settings_page():
    return render_template("settings.html", active_page="settings")

# ---- API: الأصناف والتشغيلات ----
@app.route("/api/items/stats")
def items_stats():
    conn = get_db()
    total = conn.execute("SELECT COUNT(*) FROM items").fetchone()[0]
    stocked = conn.execute("SELECT COUNT(DISTINCT item_id) FROM batches WHERE packs > 0 OR parts > 0").fetchone()[0]
    conn.close()
    return jsonify({"total_items": total, "stocked_items": stocked})

@app.route("/api/items/search")
def search_items():
    q = request.args.get("q", "").strip()
    conn = get_db()
    if q == "":
        rows = conn.execute("""
            SELECT i.*,
                   COALESCE((SELECT SUM(packs) FROM batches WHERE item_id = i.id), 0) AS total_packs,
                   COALESCE((SELECT SUM(parts) FROM batches WHERE item_id = i.id), 0) AS total_parts,
                   COALESCE((SELECT MIN(expiry_date) FROM batches WHERE item_id = i.id), '-') AS nearest_expiry
            FROM items i
            ORDER BY total_packs DESC, i.id ASC LIMIT 80
        """).fetchall()
    else:
        like_q = f"%{q}%"
        start_q = f"{q}%"
        rows = conn.execute("""
            SELECT i.*,
                   COALESCE((SELECT SUM(packs) FROM batches WHERE item_id = i.id), 0) AS total_packs,
                   COALESCE((SELECT SUM(parts) FROM batches WHERE item_id = i.id), 0) AS total_parts,
                   COALESCE((SELECT MIN(expiry_date) FROM batches WHERE item_id = i.id), '-') AS nearest_expiry
            FROM items i
            WHERE i.barcode = ? OR i.short_code = ?
               OR i.name LIKE ? OR i.name_ar LIKE ? OR i.generic_name LIKE ?
            ORDER BY
              CASE
                WHEN i.barcode = ? OR i.short_code = ? THEN 0
                WHEN i.name LIKE ? OR i.name_ar LIKE ? THEN 1
                ELSE 2
              END,
              total_packs DESC,
              LENGTH(i.name) ASC
            LIMIT 40
        """, (q, q, like_q, like_q, like_q, q, q, start_q, start_q)).fetchall()
    conn.close()
    return jsonify([dict(r) for r in rows])

@app.route("/api/items", methods=["POST"])
def create_item():
    d = request.get_json()
    conn = get_db()
    c = conn.cursor()
    try:
        pub = float(d.get("public_price", 0) or 0)
        disc = float(d.get("last_purchase_discount", 0) or 0)
        real_cost = pub * (1 - disc / 100)
        c.execute("""
            INSERT INTO items (barcode, short_code, name, name_ar, generic_name, company, shelf, units_per_pack, public_price, last_purchase_discount, last_real_cost, min_stock)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            d.get("barcode") or None, d.get("short_code", ""), d["name"].strip(),
            d.get("name_ar", "").strip(), d.get("generic_name", ""), d.get("company", ""), d.get("shelf", ""),
            int(d.get("units_per_pack", 1) or 1), pub, disc, real_cost,
            int(d.get("min_stock", 2) or 2)
        ))
        item_id = c.lastrowid
        init_packs = int(d.get("init_packs", 0) or 0)
        init_expiry = d.get("init_expiry", "12-2027")
        if init_packs > 0:
            c.execute("INSERT INTO batches (item_id, packs, parts, expiry_date, real_unit_cost) VALUES (?, ?, 0, ?, ?)",
                      (item_id, init_packs, init_expiry, real_cost))
        conn.commit()
        return jsonify({"ok": True, "item_id": item_id})
    except Exception as e:
        return jsonify({"error": str(e)}), 400
    finally:
        conn.close()


@app.route("/api/items/<int:item_id>", methods=["PUT"])
def update_item(item_id):
    d = request.get_json()
    conn = get_db()
    try:
        bc = (d.get("barcode") or "").strip() or None
        conn.execute("""
            UPDATE items
            SET barcode = ?, short_code = ?, name_ar = ?, shelf = ?,
                units_per_pack = ?, public_price = ?, min_stock = ?
            WHERE id = ?
        """, (
            bc, (d.get("short_code") or "").strip(), (d.get("name_ar") or "").strip(),
            (d.get("shelf") or "").strip(), int(d.get("units_per_pack", 1) or 1),
            float(d.get("public_price", 0) or 0), int(d.get("min_stock", 0) or 0), item_id
        ))
        conn.commit()
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"error": str(e)}), 400
    finally:
        conn.close()

@app.route("/api/items/import_csv", methods=["POST"])
def upload_drugs_csv():
    f = request.files.get("file")
    if not f:
        return jsonify({"error": "اختر ملف CSV أولاً"}), 400
    update_prices = request.form.get("update_prices", "1") == "1"
    with tempfile.NamedTemporaryFile(delete=False, suffix=".csv") as tmp:
        f.save(tmp.name)
        tmp_path = tmp.name
    try:
        added, updated, skipped = import_drugs_from_csv(tmp_path, update_prices=update_prices)
        return jsonify({"ok": True, "added": added, "updated": updated, "skipped": skipped})
    except Exception as e:
        return jsonify({"error": str(e)}), 400
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)

@app.route("/api/items/<int:item_id>/batches", methods=["GET", "POST"])
def item_batches(item_id):
    conn = get_db()
    c = conn.cursor()
    if request.method == "POST":
        d = request.get_json()
        c.execute("INSERT INTO batches (item_id, packs, parts, expiry_date) VALUES (?, ?, ?, ?)",
                  (item_id, int(d.get("packs", 0) or 0), int(d.get("parts", 0) or 0), d.get("expiry_date", "12-2027")))
        conn.commit()
        conn.close()
        return jsonify({"ok": True})
    rows = c.execute("SELECT * FROM batches WHERE item_id = ? ORDER BY expiry_date ASC", (item_id,)).fetchall()
    conn.close()
    return jsonify([dict(r) for r in rows])

@app.route("/api/batches/<int:batch_id>", methods=["PUT", "DELETE"])
def modify_batch(batch_id):
    conn = get_db()
    c = conn.cursor()
    if request.method == "DELETE":
        c.execute("DELETE FROM batches WHERE id = ?", (batch_id,))
    else:
        d = request.get_json()
        c.execute("UPDATE batches SET packs=?, parts=?, expiry_date=? WHERE id=?",
                  (int(d.get("packs", 0) or 0), int(d.get("parts", 0) or 0), d.get("expiry_date", ""), batch_id))
    conn.commit()
    conn.close()
    return jsonify({"ok": True})

# ---- API: النواقص ----
@app.route("/api/shortages")
def get_shortages():
    conn = get_db()
    rows = conn.execute("""
        SELECT i.id, i.name, i.company, i.shelf, i.min_stock, i.public_price,
               COALESCE((SELECT SUM(packs) FROM batches WHERE item_id = i.id), 0) AS total_packs
        FROM items i
        WHERE i.min_stock > 0 AND COALESCE((SELECT SUM(packs) FROM batches WHERE item_id = i.id), 0) <= i.min_stock
        ORDER BY total_packs ASC
    """).fetchall()
    conn.close()
    return jsonify([dict(r) for r in rows])

# ---- API: المبيعات ----
@app.route("/api/sales", methods=["POST"])
def save_sale():
    data = request.get_json()
    items = data.get("items", [])
    if not items:
        return jsonify({"error": "الفاتورة فارغة"}), 400

    conn = get_db()
    c = conn.cursor()
    total_before = sum(float(x["line_total"]) for x in items)
    discount = float(data.get("discount", 0) or 0)
    vat = float(data.get("vat", 0) or 0)
    total_after = total_before - discount + vat
    paid = float(data.get("paid", total_after) or 0)
    remaining = total_after - paid
    customer_id = int(data.get("customer_id", 1))

    c.execute("""
        INSERT INTO sales (customer_id, total_before, discount, vat, total_after, paid, remaining, notes)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    """, (customer_id, total_before, discount, vat, total_after, paid, remaining, data.get("notes", "")))
    sale_id = c.lastrowid

    for x in items:
        item_id = int(x["item_id"])
        packs = int(x.get("packs", 0) or 0)
        parts = int(x.get("parts", 0) or 0)
        it_row = c.execute("SELECT last_real_cost FROM items WHERE id = ?", (item_id,)).fetchone()
        unit_cost = it_row["last_real_cost"] if it_row else 0
        c.execute("""
            INSERT INTO sale_items (sale_id, item_id, packs, parts, unit_price, unit_cost, discount, line_total)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (sale_id, item_id, packs, parts, float(x["unit_price"]), unit_cost, float(x.get("discount", 0) or 0), float(x["line_total"])))

        batch = c.execute("SELECT id, packs, parts FROM batches WHERE item_id = ? ORDER BY expiry_date ASC LIMIT 1", (item_id,)).fetchone()
        if batch:
            c.execute("UPDATE batches SET packs = MAX(0, packs - ?), parts = MAX(0, parts - ?) WHERE id = ?",
                      (packs, parts, batch["id"]))

    if remaining > 0 and customer_id != 1:
        c.execute("UPDATE customers SET debt = debt + ?, last_visit = datetime('now','localtime') WHERE id = ?", (remaining, customer_id))
    elif customer_id != 1:
        c.execute("UPDATE customers SET last_visit = datetime('now','localtime') WHERE id = ?", (customer_id,))

    conn.commit()
    conn.close()
    return jsonify({"ok": True, "sale_id": sale_id, "total_after": total_after})

# ---- API: المشتريات (مع حساب التكلفة الحقيقية بعد البونص) ----
@app.route("/api/purchases", methods=["POST"])
def save_purchase():
    data = request.get_json()
    items = data.get("items", [])
    if not items:
        return jsonify({"error": "فاتورة الشراء فارغة"}), 400

    conn = get_db()
    c = conn.cursor()
    total_public = sum(float(x["public_price"]) * int(x["packs"]) for x in items)
    total_net = sum(float(x["net_total"]) for x in items)
    cash_discount = float(data.get("cash_discount", 0) or 0)
    paid = float(data.get("paid", 0) or 0)
    remaining = (total_net - cash_discount) - paid
    supplier_id = int(data.get("supplier_id", 1))

    c.execute("""
        INSERT INTO purchases (supplier_id, invoice_ref, total_public, total_net, cash_discount, paid, remaining, claim_month, notes)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (supplier_id, data.get("invoice_ref", ""), total_public, total_net, cash_discount, paid, remaining, data.get("claim_month", ""), data.get("notes", "")))
    purchase_id = c.lastrowid

    for x in items:
        item_id = int(x["item_id"])
        packs = int(x["packs"])
        bonus = int(x.get("bonus", 0) or 0)
        total_qty = packs + bonus
        pub = float(x["public_price"])
        disc = float(x.get("discount_pct", 0) or 0)
        extra_disc = float(x.get("extra_discount_pct", 0) or 0)
        net = float(x["net_total"])
        real_unit_cost = (net / total_qty) if total_qty > 0 else 0
        exp = x.get("expiry_date", "12-2027")

        # حساب متوسط التكلفة والخصم التراكمي المرجّح بالنسبة للعدد
        item_info = c.execute("SELECT units_per_pack, last_real_cost FROM items WHERE id = ?", (item_id,)).fetchone()
        upp = (item_info["units_per_pack"] or 1) if item_info else 1
        old_avg_cost = (item_info["last_real_cost"] or 0.0) if item_info else 0.0

        stock_row = c.execute("""
            SELECT COALESCE(SUM(packs), 0) AS sp, COALESCE(SUM(parts), 0) AS spt
            FROM batches WHERE item_id = ?
        """, (item_id,)).fetchone()
        old_qty = float(stock_row["sp"]) + (float(stock_row["spt"]) / upp)

        combined_qty = old_qty + total_qty
        if old_qty > 0 and old_avg_cost > 0 and combined_qty > 0:
            weighted_avg_cost = ((old_qty * old_avg_cost) + net) / combined_qty
        else:
            weighted_avg_cost = real_unit_cost

        weighted_avg_discount = round((1.0 - (weighted_avg_cost / pub)) * 100.0, 2) if pub > 0 else disc

        c.execute("""
            INSERT INTO purchase_items (purchase_id, item_id, packs, bonus, public_price, discount_pct, extra_discount_pct, net_price, real_unit_cost, expiry_date)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (purchase_id, item_id, packs, bonus, pub, disc, extra_disc, net, real_unit_cost, exp))

        c.execute("UPDATE items SET public_price = ?, last_purchase_discount = ?, last_real_cost = ? WHERE id = ?",
                  (pub, weighted_avg_discount, round(weighted_avg_cost, 4), item_id))
        c.execute("INSERT INTO batches (item_id, packs, parts, expiry_date, real_unit_cost) VALUES (?, ?, 0, ?, ?)",
                  (item_id, total_qty, exp, real_unit_cost))

    if remaining > 0:
        c.execute("UPDATE suppliers SET balance = balance + ? WHERE id = ?", (remaining, supplier_id))

    conn.commit()
    conn.close()
    return jsonify({"ok": True, "purchase_id": purchase_id})

# ---- API: العملاء ----
@app.route("/api/customers", methods=["GET", "POST"])
def customers_api():
    conn = get_db()
    c = conn.cursor()
    if request.method == "POST":
        d = request.get_json()
        c.execute("""
            INSERT INTO customers (name, phone, address, debt, credit_limit, discount_local, discount_imported, cash_only)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (d["name"], d.get("phone",""), d.get("address",""), float(d.get("debt",0) or 0),
              float(d.get("credit_limit",0) or 0), float(d.get("discount_local",0) or 0),
              float(d.get("discount_imported",0) or 0), int(d.get("cash_only",0) or 0)))
        conn.commit()
        conn.close()
        return jsonify({"ok": True})
    rows = c.execute("SELECT * FROM customers ORDER BY id ASC").fetchall()
    conn.close()
    return jsonify([dict(r) for r in rows])

# ---- API: الموردين ----
@app.route("/api/suppliers", methods=["GET", "POST"])
def suppliers_api():
    conn = get_db()
    c = conn.cursor()
    if request.method == "POST":
        d = request.get_json()
        c.execute("INSERT INTO suppliers (name, phone, balance, notes) VALUES (?, ?, ?, ?)",
                  (d["name"], d.get("phone",""), float(d.get("balance",0) or 0), d.get("notes","")))
        conn.commit()
        conn.close()
        return jsonify({"ok": True})
    rows = c.execute("SELECT * FROM suppliers ORDER BY id ASC").fetchall()
    conn.close()
    return jsonify([dict(r) for r in rows])

# ---- API: تقفيل اليوم والشيفت + المصروفات ----
@app.route("/api/closing/summary")
def closing_summary():
    conn = get_db()
    sales = conn.execute("SELECT COALESCE(SUM(paid),0) AS s FROM sales WHERE date(created_at)=date('now','localtime')").fetchone()["s"]
    purch = conn.execute("SELECT COALESCE(SUM(paid),0) AS p FROM purchases WHERE date(created_at)=date('now','localtime')").fetchone()["p"]
    exp = conn.execute("SELECT COALESCE(SUM(amount),0) AS e FROM expenses WHERE kind='expense' AND date(created_at)=date('now','localtime')").fetchone()["e"]
    inc = conn.execute("SELECT COALESCE(SUM(amount),0) AS i FROM expenses WHERE kind='income' AND date(created_at)=date('now','localtime')").fetchone()["i"]
    profit_row = conn.execute("""
        SELECT COALESCE(SUM(si.line_total - (si.unit_cost * (si.packs + (CAST(si.parts AS REAL) / MAX(1, i.units_per_pack))))), 0) AS prof
        FROM sale_items si
        JOIN sales s ON s.id = si.sale_id
        JOIN items i ON i.id = si.item_id
        WHERE date(s.created_at) = date('now','localtime')
    """).fetchone()
    est_profit = profit_row["prof"] if profit_row else 0.0
    history = conn.execute("SELECT * FROM daily_closings ORDER BY id DESC LIMIT 20").fetchall()
    conn.close()
    return jsonify({
        "sales_paid": sales, "purchases_paid": purch, "expenses": exp, "incomes": inc,
        "net_cash": sales + inc - purch - exp,
        "est_profit": est_profit,
        "history": [dict(r) for r in history]
    })

@app.route("/api/closing/do", methods=["POST"])
def do_closing():
    d = request.get_json() or {}
    conn = get_db()
    c = conn.cursor()
    sales = c.execute("SELECT COALESCE(SUM(paid),0) AS s FROM sales WHERE date(created_at)=date('now','localtime')").fetchone()["s"]
    purch = c.execute("SELECT COALESCE(SUM(paid),0) AS p FROM purchases WHERE date(created_at)=date('now','localtime')").fetchone()["p"]
    exp = c.execute("SELECT COALESCE(SUM(amount),0) AS e FROM expenses WHERE kind='expense' AND date(created_at)=date('now','localtime')").fetchone()["e"]
    inc = c.execute("SELECT COALESCE(SUM(amount),0) AS i FROM expenses WHERE kind='income' AND date(created_at)=date('now','localtime')").fetchone()["i"]
    net_cash = sales + inc - purch - exp
    bkp = backup_db("closing")
    c.execute("""
        INSERT INTO daily_closings (closing_type, employee_name, total_sales, total_purchases, total_expenses, net_cash, backup_file, notes)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    """, (d.get("closing_type","day"), d.get("employee_name","مدير الصيدلية"), sales, purch, exp, net_cash, bkp or "", d.get("notes","")))
    conn.commit()
    conn.close()
    return jsonify({"ok": True, "backup_file": bkp, "net_cash": net_cash})

@app.route("/api/expenses", methods=["POST"])
def add_expense():
    d = request.get_json()
    conn = get_db()
    conn.execute("INSERT INTO expenses (kind, title, amount, notes) VALUES (?, ?, ?, ?)",
                 (d.get("kind","expense"), d["title"], float(d["amount"]), d.get("notes","")))
    conn.commit()
    conn.close()
    return jsonify({"ok": True})

# ---- API: الإعدادات والنسخ الاحتياطي ----
@app.route("/api/settings", methods=["POST"])
def save_settings():
    d = request.get_json()
    conn = get_db()
    for k, v in d.items():
        conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (k, str(v)))
    conn.commit()
    conn.close()
    return jsonify({"ok": True})

@app.route("/api/backup", methods=["POST"])
def manual_backup():
    path = backup_db("manual")
    return jsonify({"ok": True, "backup_file": path})


@app.route("/invoices")
def invoices_page():
    return render_template("invoices.html", active_page="invoices")

@app.route("/api/invoices")
def invoices_api():
    conn = get_db()
    sales = conn.execute("""
        SELECT s.*, COALESCE(c.name, 'عميل نقدي') AS customer_name
        FROM sales s
        LEFT JOIN customers c ON c.id = s.customer_id
        ORDER BY s.id DESC LIMIT 100
    """).fetchall()
    purchases = conn.execute("""
        SELECT p.*, COALESCE(sup.name, 'مورد') AS supplier_name
        FROM purchases p
        LEFT JOIN suppliers sup ON sup.id = p.supplier_id
        ORDER BY p.id DESC LIMIT 100
    """).fetchall()
    conn.close()
    return jsonify({
        "sales": [dict(r) for r in sales],
        "purchases": [dict(r) for r in purchases]
    })

@app.route("/print/sale/<int:sale_id>")
def print_sale(sale_id):
    conn = get_db()
    sale = conn.execute("""
        SELECT s.*, COALESCE(c.name, 'عميل نقدي') AS customer_name, c.phone AS customer_phone
        FROM sales s
        LEFT JOIN customers c ON c.id = s.customer_id
        WHERE s.id = ?
    """, (sale_id,)).fetchone()
    if not sale:
        conn.close()
        return "الفاتورة غير موجودة", 404
    items = conn.execute("""
        SELECT si.*, i.name AS item_name, i.units_per_pack
        FROM sale_items si
        JOIN items i ON i.id = si.item_id
        WHERE si.sale_id = ?
    """, (sale_id,)).fetchall()
    conn.close()
    return render_template("print_sale.html", sale=sale, items=items)

@app.route("/print/purchase/<int:purchase_id>")
def print_purchase(purchase_id):
    conn = get_db()
    purchase = conn.execute("""
        SELECT p.*, COALESCE(sup.name, 'مورد') AS supplier_name, sup.phone AS supplier_phone
        FROM purchases p
        LEFT JOIN suppliers sup ON sup.id = p.supplier_id
        WHERE p.id = ?
    """, (purchase_id,)).fetchone()
    if not purchase:
        conn.close()
        return "فاتورة الشراء غير موجودة", 404
    items = conn.execute("""
        SELECT pi.*, i.name AS item_name
        FROM purchase_items pi
        JOIN items i ON i.id = pi.item_id
        WHERE pi.purchase_id = ?
    """, (purchase_id,)).fetchall()
    conn.close()
    return render_template("print_purchase.html", purchase=purchase, items=items)

if __name__ == "__main__":
    init_db()
    threading.Timer(1.0, lambda: webbrowser.open("http://127.0.0.1:5050")).start()
    app.run(debug=False, port=5050)
