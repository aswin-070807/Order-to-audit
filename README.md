# Order-to-Audit System for Small Food Manufacturer

Built for **Centre for Digital Infrastructure, NIT Tiruchirappalli** internship evaluation.

## Tech Stack & Justification

- **Backend:** Python 3.11 + **FastAPI** + **SQLite** (with integer-paisa arithmetic and an immutable `stock_ledger`). FastAPI gives strict Pydantic validation, automatic OpenAPI docs (`/docs`), and clean RBAC dependencies, while SQLite requires zero external DB setup for local runs and maps 1:1 to PostgreSQL in production.
- **Frontend:** Mobile-first **Progressive Web App (HTML5 + CSS3 + Vanilla ES6 JS)** served directly by FastAPI, with `localStorage` offline order queueing and idempotent `client_offline_id` sync for weak-network field salesmen.
- **Exports:** **ReportLab** for GST Tax Invoice PDFs and Monthly Audit PDFs, **OpenPyXL** for multi-sheet Excel (`.xlsx`) workbooks, **CSV**, and **Tally XML** vouchers.

## Quick Start (Local & Docker)

### Option 1: Single Command (Python)
```bash
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000
```
Open `http://localhost:8000` (API docs at `http://localhost:8000/docs`). The Section 5 master data seeds automatically on first boot.

### Option 2: Docker Compose
```bash
docker compose up --build
```

### Run Automated Benchmark Tests
```bash
python3 -m unittest discover -s tests -v
```

## Demo Logins (Password: `pass123`)

| Role | Username | Capabilities |
| --- | --- | --- |
| Salesman A | `salesman_a` | Mobile order entry, offline queue & sync, own orders & customer sales |
| Salesman B | `salesman_b` | Mobile order entry, own orders & customer sales |
| Factory Admin | `admin` | Order verification, stock check, GST invoices (PDF/WhatsApp), dispatch, payments, credit notes |
| Production Supervisor | `production` | Raw material purchases, BOM production runs, variance alerts, overheads |
| External Auditor | `auditor` | Read-only access to all 6 monthly reports + Excel/PDF/CSV/Tally XML exports |
| Owner | `owner` | Executive KPIs, variance alerts, cost/packet, stock levels, outstanding dues |

## Feature Checklist (Section 6 Tiers)

- **Must Have:** 5-role RBAC login, Product/Customer/Supplier/BOM masters, mobile-friendly order entry & admin approval, GST Tax Invoice PDF, automatic ledger-based stock updates on production & dispatch, planned vs actual variance (>3% flagged), stock summary & ledger, Excel/CSV/PDF exports.
- **Should Have:** Purchases & supplier records, payments & customer ageing (`0-30`, `31-60`, `61-90`, `90+` days), cost per packet with overheads, GSTR-1/3B summary, variance alerts, Owner dashboard.
- **Stretch Goals Implemented:** Offline order capture with idempotent sync (`client_offline_id`), batch & expiry tracking on stock ledger, reorder-level low-stock alerts, production planning from pending orders (`/api/production/plan-from-orders`), Tally-compatible XML export (`/api/reports/export/tally-xml`).

## Section 5 Benchmark Verification Results

| Check | Expected | System Output |
| --- | --- | --- |
| Flour closing balance | 120 kg | **120.0 kg** (`100 + 60 - 40`) |
| Oil closing balance | 19.5 L | **19.5 L** (`30 - 10.5`) |
| Pouches closing balance | 306 pieces | **306.0 pieces** (`500 - (188 + 6)`) |
| Finished goods after run | 238 packets | **238.0 packets** (`50 + 188`) |
| Finished goods after Retailer A dispatch | 88 packets | **88.0 packets** (`238 - 150`) |
| Yield variance | -6%, flagged | **-6.0%**, `yield_flagged = True` |
| Oil consumption variance | +5%, flagged | **+5.0%**, `is_flagged = 1` |
| Retailer A invoice | ₹7,500 + ₹187.50 CGST + ₹187.50 SGST = ₹7,875 | **₹7,875.00** (exact integer-paisa) |
| Retailer A outstanding | ₹3,875 | **₹3,875.00** (`7875 - 4000`) |
| Distributor B order (120 pkts) | Shortage of 32 packets flagged; IGST applies | **Shortage 32 flagged**; approval blocked; `is_interstate = True` (IGST) |
| Cost per packet | Documented valuation & overhead rule | **₹31.14 / packet** (WAC + direct run overhead allocation) |

### Costing & Assumptions
- **Inventory Valuation:** Weighted Average Cost (WAC). Flour opening `100 kg @ ₹42` + purchase `60 kg @ ₹45` = `160 kg @ ₹43.13/kg (4313 paisa)`.
- **Direct Material + Packaging:** Flour `40 × ₹43.13 = ₹1,725.20` + Oil `10.5 × ₹140 = ₹1,470` + Spice `1.2 × ₹200 = ₹240` + Pouches `194 × ₹2.50 = ₹485` + Cartons `9 × ₹15 = ₹135` = **₹4,055.20**.
- **Overhead Allocation:** Direct per-run allocation (`₹1,200` labour + `₹600` gas/power = `₹1,800`). Total run cost = **₹5,855.20** ÷ `188` good packets = **₹31.14 / packet** (Gross margin **₹18.86 / packet** against ₹50 selling price).
- **Known Gaps:** Customer-specific price lists and partial dispatch are omitted in favor of clean single-dispatch invoices; GST e-Invoice IRN generation is not wired to NIC portal.
