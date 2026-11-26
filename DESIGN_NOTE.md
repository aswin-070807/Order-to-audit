# Design Note: Order-to-Audit System

## 1. Architecture & Data Model

The system links the **Sales Loop** and **Production Loop** through an immutable **Stock Ledger** (`stock_ledger`), ensuring every unit of raw material, packaging, and finished goods is traceable to a source document.

```
[suppliers] ──< [purchases] ──< [purchase_lines] ──┐
                                                   ├──> [stock_ledger] <──┐
[boms] ──< [bom_lines] ──> [production_runs] ──────┘                      │
                                 │                                        │
                                 └──< [production_consumptions]           │
                                                                          │
[users] ──< [sales_orders] ──< [sales_order_lines]                        │
                 │                                                        │
                 └──> [invoices] ──< [invoice_lines] ─────────────────────┘
                           │
                           ├──< [payments]
                           └──< [credit_notes]
```

### Core Integrity Guarantees
1. **Ledger-Derived Stock:** `items` does not store a mutable `stock_qty` column. Every balance is computed as `SUM(qty_delta)` from `stock_ledger` (`OPENING`, `PURCHASE`, `PRODUCTION_ISSUE`, `PRODUCTION_OUTPUT`, `DISPATCH`, `CREDIT_NOTE_RETURN`, `ADJUSTMENT`).
2. **Integer-Paisa Arithmetic:** All monetary columns (`*_paisa`) are stored as 64-bit integers (`1 INR = 100 paisa`), eliminating IEEE-754 floating-point rounding drift in GST and ledger totals.
3. **Immutable Audit Trail:** Posted invoices cannot be deleted; cancellations create a `credit_notes` record and reverse dispatched stock via `CREDIT_NOTE_RETURN`. All state changes are logged in `audit_logs`.

## 2. Stock & BOM Consumption Computation

1. **Unit Conversion (`app/utils.py`):** Inputs in `g`/`kg`, `ml`/`litre`, or `carton`/`packet` are normalized to the item's `base_unit` using `Decimal` arithmetic before ledger insertion.
2. **BOM Explosion & Variance:** When a production run is saved for `B` batches:
   - `planned_qty = standard_qty * B`
   - `variance_pct = ((actual_qty - planned_qty) / planned_qty) * 100`
   - `yield_variance_pct = ((actual_good_packets - expected_yield * B) / (expected_yield * B)) * 100`
   - Any variance exceeding `±3.0%` (`VARIANCE_TOLERANCE_PCT`) sets `is_flagged = 1` / `yield_flagged = 1`.
3. **Packaging Consumption:** Pouches deducted = `actual_good_packets + damaged_pouches`; cartons deducted = `cartons_used`.

## 3. Costing & Valuation Method

- **Method:** **Weighted Average Cost (WAC)** across all positive inward movements (`OPENING`, `PURCHASE`, `PRODUCTION_OUTPUT`), recalculated dynamically from `stock_ledger`:
  `WAC = SUM(total_cost_paisa for inward) / SUM(qty_delta for inward)`.
- **Why WAC over FIFO:** For a small snack factory where flour and oil are topped up in shared silos/tanks, WAC avoids batch-splitting complexity while accurately reflecting price changes (e.g., ₹42/kg opening + ₹45/kg purchase → ₹43.125/kg).
- **Overhead Allocation:** Labour and gas/power are captured directly per production run (`labour_cost_paisa + overhead_cost_paisa`) and divided across `actual_good_packets`, making wastage immediately visible in `cost_per_packet_paisa`.
