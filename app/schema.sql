-- Order-to-Audit System Database Schema (SQLite / PostgreSQL-compatible design)
-- Money is stored as INTEGER PAISA (1 INR = 100 paisa) to prevent floating-point drift.
-- Stock balances are NEVER stored as mutable numbers; they are derived from SUM(qty_delta) in stock_ledger.

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    full_name TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('salesman', 'admin', 'production', 'auditor', 'owner')),
    phone TEXT,
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS customers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    customer_type TEXT NOT NULL CHECK (customer_type IN ('retailer', 'distributor')),
    gstin TEXT,
    state TEXT NOT NULL,
    state_code TEXT NOT NULL,
    address TEXT,
    phone TEXT,
    credit_limit_paisa INTEGER NOT NULL DEFAULT 5000000,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS suppliers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    gstin TEXT,
    state TEXT NOT NULL,
    phone TEXT,
    address TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sku TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    category TEXT NOT NULL CHECK (category IN ('raw_material', 'packaging', 'finished_good')),
    base_unit TEXT NOT NULL, -- 'kg', 'litre', 'piece', 'packet'
    pack_size_g INTEGER DEFAULT 0, -- e.g. 200 for Murukku 200g
    packets_per_carton INTEGER DEFAULT 20,
    hsn_code TEXT,
    gst_rate_bps INTEGER NOT NULL DEFAULT 500, -- 500 = 5.00%
    selling_price_paisa INTEGER NOT NULL DEFAULT 0,
    reorder_level REAL NOT NULL DEFAULT 0,
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS boms (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    finished_item_id INTEGER NOT NULL REFERENCES items(id),
    name TEXT NOT NULL,
    expected_yield_packets INTEGER NOT NULL,
    batch_weight_kg REAL NOT NULL DEFAULT 0,
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS bom_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    bom_id INTEGER NOT NULL REFERENCES boms(id) ON DELETE CASCADE,
    item_id INTEGER NOT NULL REFERENCES items(id),
    standard_qty REAL NOT NULL,
    unit TEXT NOT NULL,
    line_type TEXT NOT NULL CHECK (line_type IN ('raw_material', 'packaging'))
);

CREATE TABLE IF NOT EXISTS purchases (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    purchase_no TEXT UNIQUE NOT NULL,
    supplier_id INTEGER NOT NULL REFERENCES suppliers(id),
    purchase_date TEXT NOT NULL,
    invoice_ref TEXT,
    total_amount_paisa INTEGER NOT NULL DEFAULT 0,
    notes TEXT,
    created_by INTEGER NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS purchase_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    purchase_id INTEGER NOT NULL REFERENCES purchases(id) ON DELETE CASCADE,
    item_id INTEGER NOT NULL REFERENCES items(id),
    qty REAL NOT NULL,
    unit TEXT NOT NULL,
    rate_paisa INTEGER NOT NULL,
    line_total_paisa INTEGER NOT NULL,
    batch_no TEXT,
    expiry_date TEXT
);

CREATE TABLE IF NOT EXISTS production_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_no TEXT UNIQUE NOT NULL,
    bom_id INTEGER NOT NULL REFERENCES boms(id),
    finished_item_id INTEGER NOT NULL REFERENCES items(id),
    run_date TEXT NOT NULL,
    batches REAL NOT NULL DEFAULT 1.0,
    expected_output_packets INTEGER NOT NULL,
    actual_good_packets INTEGER NOT NULL,
    damaged_pouches INTEGER NOT NULL DEFAULT 0,
    cartons_used INTEGER NOT NULL DEFAULT 0,
    yield_variance_pct REAL NOT NULL DEFAULT 0,
    yield_flagged INTEGER NOT NULL DEFAULT 0,
    labour_cost_paisa INTEGER NOT NULL DEFAULT 0,
    overhead_cost_paisa INTEGER NOT NULL DEFAULT 0,
    material_cost_paisa INTEGER NOT NULL DEFAULT 0,
    total_cost_paisa INTEGER NOT NULL DEFAULT 0,
    cost_per_packet_paisa INTEGER NOT NULL DEFAULT 0,
    batch_no TEXT,
    expiry_date TEXT,
    notes TEXT,
    created_by INTEGER NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS production_consumptions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL REFERENCES production_runs(id) ON DELETE CASCADE,
    item_id INTEGER NOT NULL REFERENCES items(id),
    planned_qty REAL NOT NULL,
    actual_qty REAL NOT NULL,
    unit TEXT NOT NULL,
    variance_pct REAL NOT NULL,
    is_flagged INTEGER NOT NULL DEFAULT 0,
    unit_cost_paisa INTEGER NOT NULL DEFAULT 0,
    total_cost_paisa INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS sales_orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_no TEXT UNIQUE NOT NULL,
    client_offline_id TEXT UNIQUE, -- Idempotency key for offline mobile sync
    customer_id INTEGER NOT NULL REFERENCES customers(id),
    salesman_id INTEGER NOT NULL REFERENCES users(id),
    order_date TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('submitted', 'approved', 'rejected', 'invoiced', 'dispatched', 'cancelled')),
    total_taxable_paisa INTEGER NOT NULL DEFAULT 0,
    notes TEXT,
    approved_by INTEGER REFERENCES users(id),
    approved_at TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS sales_order_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id INTEGER NOT NULL REFERENCES sales_orders(id) ON DELETE CASCADE,
    item_id INTEGER NOT NULL REFERENCES items(id),
    qty_packets INTEGER NOT NULL,
    unit_price_paisa INTEGER NOT NULL,
    line_total_paisa INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS invoices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    invoice_no TEXT UNIQUE NOT NULL,
    financial_year TEXT NOT NULL,
    order_id INTEGER NOT NULL REFERENCES sales_orders(id),
    customer_id INTEGER NOT NULL REFERENCES customers(id),
    invoice_date TEXT NOT NULL,
    place_of_supply TEXT NOT NULL,
    is_interstate INTEGER NOT NULL DEFAULT 0,
    taxable_value_paisa INTEGER NOT NULL,
    cgst_paisa INTEGER NOT NULL DEFAULT 0,
    sgst_paisa INTEGER NOT NULL DEFAULT 0,
    igst_paisa INTEGER NOT NULL DEFAULT 0,
    total_amount_paisa INTEGER NOT NULL,
    paid_amount_paisa INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL CHECK (status IN ('posted', 'dispatched', 'cancelled')),
    dispatched_at TEXT,
    dispatched_by INTEGER REFERENCES users(id),
    created_by INTEGER NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS invoice_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    invoice_id INTEGER NOT NULL REFERENCES invoices(id) ON DELETE CASCADE,
    item_id INTEGER NOT NULL REFERENCES items(id),
    hsn_code TEXT NOT NULL,
    qty_packets INTEGER NOT NULL,
    unit_price_paisa INTEGER NOT NULL,
    taxable_value_paisa INTEGER NOT NULL,
    gst_rate_bps INTEGER NOT NULL,
    cgst_paisa INTEGER NOT NULL DEFAULT 0,
    sgst_paisa INTEGER NOT NULL DEFAULT 0,
    igst_paisa INTEGER NOT NULL DEFAULT 0,
    line_total_paisa INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS credit_notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    credit_note_no TEXT UNIQUE NOT NULL,
    invoice_id INTEGER NOT NULL REFERENCES invoices(id),
    reason TEXT NOT NULL,
    amount_paisa INTEGER NOT NULL,
    created_by INTEGER NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS payments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    receipt_no TEXT UNIQUE NOT NULL,
    invoice_id INTEGER NOT NULL REFERENCES invoices(id),
    customer_id INTEGER NOT NULL REFERENCES customers(id),
    payment_date TEXT NOT NULL,
    amount_paisa INTEGER NOT NULL,
    payment_mode TEXT NOT NULL CHECK (payment_mode IN ('cash', 'upi', 'neft', 'cheque')),
    reference_no TEXT,
    recorded_by INTEGER NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Core Inventory Source of Truth: Every movement links back to its source document
CREATE TABLE IF NOT EXISTS stock_ledger (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id INTEGER NOT NULL REFERENCES items(id),
    movement_date TEXT NOT NULL,
    movement_type TEXT NOT NULL CHECK (
        movement_type IN ('OPENING', 'PURCHASE', 'PRODUCTION_ISSUE', 'PRODUCTION_OUTPUT', 'DISPATCH', 'ADJUSTMENT', 'CREDIT_NOTE_RETURN')
    ),
    qty_delta REAL NOT NULL,
    unit TEXT NOT NULL,
    unit_cost_paisa INTEGER NOT NULL DEFAULT 0,
    total_cost_paisa INTEGER NOT NULL DEFAULT 0,
    batch_no TEXT,
    expiry_date TEXT,
    reference_type TEXT NOT NULL, -- 'opening', 'purchase', 'production_run', 'invoice', 'credit_note'
    reference_id INTEGER NOT NULL,
    reference_no TEXT NOT NULL,
    notes TEXT,
    created_by INTEGER NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS audit_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER REFERENCES users(id),
    username TEXT NOT NULL,
    action TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    entity_id INTEGER,
    details TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_stock_ledger_item ON stock_ledger(item_id);
CREATE INDEX IF NOT EXISTS idx_stock_ledger_date ON stock_ledger(movement_date);
CREATE INDEX IF NOT EXISTS idx_sales_orders_salesman ON sales_orders(salesman_id);
CREATE INDEX IF NOT EXISTS idx_invoices_customer ON invoices(customer_id);
