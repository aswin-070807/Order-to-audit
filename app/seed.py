"""
Seed script for Section 5 Benchmark Master Data + Demo Accounts.
Run directly (`python3 -m app.seed`) or via `seed_database()`.
"""
from app.auth import hash_password
from app.database import db_session, init_db
from app.utils import to_paisa


def seed_database(db_path: str | None = None, reset: bool = False):
    init_db(db_path)
    with db_session(db_path) as conn:
        if reset:
            for tbl in [
                "audit_logs", "stock_ledger", "payments", "credit_notes",
                "invoice_lines", "invoices", "sales_order_lines", "sales_orders",
                "production_consumptions", "production_runs", "purchase_lines", "purchases",
                "bom_lines", "boms", "items", "suppliers", "customers", "users",
            ]:
                conn.execute(f"DELETE FROM {tbl}")

        existing_users = conn.execute("SELECT COUNT(*) AS c FROM users").fetchone()["c"]
        if existing_users > 0:
            return False

        # 1. Users (5 roles + Salesman A & B from Section 5)
        users = [
            ("salesman_a", "pass123", "Arjun (Salesman A)", "salesman", "+91 98421 10001"),
            ("salesman_b", "pass123", "Karthik (Salesman B)", "salesman", "+91 98421 10002"),
            ("admin", "pass123", "Meena (Factory Admin)", "admin", "+91 98421 20001"),
            ("production", "pass123", "Senthil (Production Supervisor)", "production", "+91 98421 30001"),
            ("auditor", "pass123", "Raghavan (External Auditor)", "auditor", "+91 98421 40001"),
            ("owner", "pass123", "Lakshmi (Factory Owner)", "owner", "+91 98421 50001"),
        ]
        for uname, pwd, fname, role, phone in users:
            conn.execute(
                "INSERT INTO users (username, password_hash, full_name, role, phone) VALUES (?, ?, ?, ?, ?)",
                (uname, hash_password(pwd), fname, role, phone),
            )

        admin_id = conn.execute("SELECT id FROM users WHERE username = 'admin'").fetchone()["id"]

        # 2. Customers (Retailer A in Tamil Nadu, Distributor B in Karnataka)
        customers = [
            ("CUST-01", "Retailer A (Sri Murugan Stores)", "retailer", "33AAACS1111A1Z1", "Tamil Nadu", "33", "12 Big Bazaar St, Tiruchirappalli, TN", "+91 94431 11111"),
            ("CUST-02", "Distributor B (Kaveri Traders)", "distributor", "29AAACK2222B1Z2", "Karnataka", "29", "45 KR Market Road, Bengaluru, KA", "+91 98450 22222"),
            ("CUST-03", "Madurai Annapoorna Mart", "retailer", "33AAACM3333C1Z3", "Tamil Nadu", "33", "88 West Masi St, Madurai, TN", "+91 94421 33333"),
        ]
        for c in customers:
            conn.execute(
                """
                INSERT INTO customers (code, name, customer_type, gstin, state, state_code, address, phone)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                c,
            )

        # 3. Suppliers
        suppliers = [
            ("SUP-01", "Trichy Agro Mills", "33AAACT4444D1Z4", "Tamil Nadu", "+91 94430 44444", "Ariyamangalam, Trichy"),
            ("SUP-02", "Kovai Oil & Spices", "33AAACK5555E1Z5", "Tamil Nadu", "+91 94420 55555", "Pollachi Road, Coimbatore"),
            ("SUP-03", "Sivakasi PackPrint", "33AAACS6666F1Z6", "Tamil Nadu", "+91 94435 66666", "Sivakasi, TN"),
        ]
        for s in suppliers:
            conn.execute(
                "INSERT INTO suppliers (code, name, gstin, state, phone, address) VALUES (?, ?, ?, ?, ?, ?)",
                s,
            )

        # 4. Items (Section 5 Master Data + Opening Stock)
        # (sku, name, category, base_unit, pack_size_g, packets_per_carton, hsn_code, gst_rate_bps, selling_price_paisa, reorder_level)
        items = [
            ("RM-FLOUR", "Rice & Besan Flour", "raw_material", "kg", 0, 1, "1102", 500, 0, 50.0),
            ("RM-OIL", "Cooking Oil", "raw_material", "litre", 0, 1, "1512", 500, 0, 15.0),
            ("RM-SPICE", "Salt and Spice Mix", "raw_material", "kg", 0, 1, "0910", 500, 0, 2.0),
            ("PKG-POUCH-200", "200 g Printed Pouch", "packaging", "piece", 0, 1, "3923", 1800, 0, 200.0),
            ("PKG-CARTON", "Master Carton (20 pkts)", "packaging", "piece", 0, 20, "4819", 1800, 0, 15.0),
            ("FG-MURUKKU-200", "Murukku 200 g", "finished_good", "packet", 200, 20, "21069099", 500, to_paisa(50), 40.0),
            ("FG-MIXTURE-200", "Madras Mixture 200 g", "finished_good", "packet", 200, 20, "21069099", 500, to_paisa(55), 30.0),
        ]
        for it in items:
            conn.execute(
                """
                INSERT INTO items (sku, name, category, base_unit, pack_size_g, packets_per_carton, hsn_code, gst_rate_bps, selling_price_paisa, reorder_level)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                it,
            )

        def item_id(sku: str) -> int:
            return conn.execute("SELECT id FROM items WHERE sku = ?", (sku,)).fetchone()["id"]

        # 5. Opening Stock Ledger Entries (Section 5 exact values)
        opening_date = "2026-11-01"
        openings = [
            ("RM-FLOUR", 100.0, "kg", to_paisa(42)),
            ("RM-OIL", 30.0, "litre", to_paisa(140)),
            ("RM-SPICE", 5.0, "kg", to_paisa(200)),
            ("PKG-POUCH-200", 500.0, "piece", to_paisa(2.50)),
            ("PKG-CARTON", 30.0, "piece", to_paisa(15)),
            ("FG-MURUKKU-200", 50.0, "packet", to_paisa(30)),  # Opening FG valuation
            ("FG-MIXTURE-200", 25.0, "packet", to_paisa(33)),
        ]
        for sku, qty, unit, cost_p in openings:
            iid = item_id(sku)
            total_p = int(round(qty * cost_p))
            conn.execute(
                """
                INSERT INTO stock_ledger
                (item_id, movement_date, movement_type, qty_delta, unit, unit_cost_paisa, total_cost_paisa,
                 batch_no, expiry_date, reference_type, reference_id, reference_no, notes, created_by)
                VALUES (?, ?, 'OPENING', ?, ?, ?, ?, 'OPEN-2026-11', '2027-05-01', 'opening', 0, 'OPEN-001', 'Section 5 Opening Balance', ?)
                """,
                (iid, opening_date, qty, unit, cost_p, total_p, admin_id),
            )

        # 6. BOM for Murukku 200 g (1 batch = 200 packets expected)
        cur = conn.execute(
            """
            INSERT INTO boms (finished_item_id, name, expected_yield_packets, batch_weight_kg)
            VALUES (?, 'Murukku 200g Standard Batch', 200, 40.0)
            """,
            (item_id("FG-MURUKKU-200"),),
        )
        bom_id = cur.lastrowid
        bom_lines = [
            (bom_id, item_id("RM-FLOUR"), 40.0, "kg", "raw_material"),
            (bom_id, item_id("RM-OIL"), 10.0, "litre", "raw_material"),
            (bom_id, item_id("RM-SPICE"), 1.2, "kg", "raw_material"),
            (bom_id, item_id("PKG-POUCH-200"), 200.0, "piece", "packaging"),
            (bom_id, item_id("PKG-CARTON"), 10.0, "piece", "packaging"),
        ]
        conn.executemany(
            "INSERT INTO bom_lines (bom_id, item_id, standard_qty, unit, line_type) VALUES (?, ?, ?, ?, ?)",
            bom_lines,
        )

        # Secondary BOM for Madras Mixture 200 g
        cur2 = conn.execute(
            """
            INSERT INTO boms (finished_item_id, name, expected_yield_packets, batch_weight_kg)
            VALUES (?, 'Madras Mixture 200g Standard Batch', 150, 30.0)
            """,
            (item_id("FG-MIXTURE-200"),),
        )
        bom2_id = cur2.lastrowid
        conn.executemany(
            "INSERT INTO bom_lines (bom_id, item_id, standard_qty, unit, line_type) VALUES (?, ?, ?, ?, ?)",
            [
                (bom2_id, item_id("RM-FLOUR"), 25.0, "kg", "raw_material"),
                (bom2_id, item_id("RM-OIL"), 8.0, "litre", "raw_material"),
                (bom2_id, item_id("RM-SPICE"), 1.5, "kg", "raw_material"),
                (bom2_id, item_id("PKG-POUCH-200"), 150.0, "piece", "packaging"),
                (bom2_id, item_id("PKG-CARTON"), 8.0, "piece", "packaging"),
            ],
        )

        return True


if __name__ == "__main__":
    created = seed_database(reset=True)
    print("Seeded database successfully." if created else "Database already seeded.")
