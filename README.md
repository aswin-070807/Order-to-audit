# Cauvery Crunch — Order-to-Audit System

[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115.0-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![SQLite](https://img.shields.io/badge/SQLite-Ledger--First-003B57?logo=sqlite&logoColor=white)](https://www.sqlite.org/)
[![PWA](https://img.shields.io/badge/Frontend-Mobile--First%20PWA-5A0FC8)](https://web.dev/progressive-web-apps/)
[![Docker](https://img.shields.io/badge/Docker-Ready-2496ED?logo=docker&logoColor=white)](./Dockerfile)
[![Vercel](https://img.shields.io/badge/Vercel-Deploy%20Ready-000000?logo=vercel&logoColor=white)](./vercel.json)

An end-to-end **Order → Production BOM → Immutable Stock Ledger → GST Invoicing → Monthly Audit** system built for a small food manufacturer (**Cauvery Crunch Foods Pvt. Ltd.**, Tiruchirappalli, Tamil Nadu).

> Built for the **Centre for Digital Infrastructure, NIT Tiruchirappalli** internship evaluation. For deep architectural and accounting details, see **[DESIGN_NOTE.md](./DESIGN_NOTE.md)**.

---

## Key Highlights

- **Ledger-Derived Inventory:** No mutable stock counters — every raw material, packaging, and finished-goods balance is computed from an append-only `stock_ledger`.
- **Integer-Paisa Arithmetic:** All monetary values (`*_paisa`) are stored as 64-bit integers (`1 INR = 100 paisa`) to eliminate IEEE-754 floating-point drift in GST and audit totals.
- **5-Role RBAC:** Salesman, Factory Admin, Production Supervisor, External Auditor (read-only), and Owner, enforced at the API layer.
- **Offline-First Field Sales:** Mobile-first PWA with `localStorage` order queueing and idempotent `client_offline_id` sync for weak-network environments.
- **Automated Variance & Costing:** BOM explosion flags material or yield variances beyond `±3.0%` and computes **Weighted Average Cost (WAC)** + direct run overheads per packet.
- **Audit-Ready Exports:** One-click GST Tax Invoice PDFs, Monthly Audit PDFs, multi-sheet Excel (`.xlsx`), CSV, and Tally-compatible XML vouchers.

---

## Architecture Overview

```text
[Suppliers] ──< [Purchases] ──────────────────┐
                                              ├──> [stock_ledger] <──┐
[BOMs] ───────< [Production Runs] ────────────┘                      │
                      │                                              │
                      └──< [Consumption & Variance (±3%)]            │
                                                                     │
[Salesman PWA] ──> [Sales Orders] ──> [GST Invoices] ────────────────┘
   (offline sync)                       ├──> [Payments & Ageing]
                                        └──> [Credit Notes (Immutable Reversal)]
```

---

## Project Structure

```text
order-to-audit/
├── api/
│   └── index.py                  # Vercel serverless ASGI entrypoint
├── app/
│   ├── routers/
│   │   ├── auth_router.py        # JWT login, current user, demo accounts
│   │   ├── masters_router.py     # Items, customers, suppliers, BOMs
│   │   ├── production_router.py  # Purchases, BOM runs, overheads, MRP from orders
│   │   ├── sales_router.py       # Orders, approvals, GST invoices, dispatch, payments, credit notes
│   │   └── reports_router.py     # Owner KPIs, 6-report audit bundle, XLSX/CSV/PDF/Tally XML
│   ├── auth.py                   # Password hashing & HMAC token RBAC
│   ├── config.py                 # Environment, DB path (/tmp on Vercel), factory GST & rules
│   ├── database.py               # SQLite connection & transaction context manager
│   ├── main.py                   # FastAPI app, lifespan seeding, static PWA mount
│   ├── schema.sql                # Normalized relational schema & immutable ledger
│   ├── seed.py                   # Section 5 benchmark master data & demo users
│   └── utils.py                  # Integer-paisa math, Decimal unit conversions, WAC helpers
├── static/
│   ├── index.html                # Mobile-first PWA shell
│   ├── app.js                    # Role-based UI, offline queue & sync
│   ├── styles.css                # Responsive styling
│   └── manifest.json             # PWA manifest
├── tests/
│   └── test_benchmark_section5.py # End-to-end Section 5 verification test suite
├── DESIGN_NOTE.md                # Architecture, ledger, BOM variance & WAC design note
├── Dockerfile                    # Production container image
├── docker-compose.yml            # Local container orchestration with persistent volume
├── requirements.txt              # Python dependencies
└── vercel.json                   # Vercel Python serverless routing & bundle config
```

---

## Quick Start

### 1. Local Python
```bash
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000
```
Open `http://localhost:8000` (Interactive OpenAPI docs at `http://localhost:8000/docs`). Section 5 master data seeds automatically on first boot.

### 2. Docker Compose
```bash
docker compose up --build
```

### 3. Deploy on Vercel
This repository includes [`vercel.json`](./vercel.json) and [`api/index.py`](./api/index.py) configured for Vercel's `@vercel/python` runtime:
1. Import the GitHub repository in **Vercel**.
2. Set `SECRET_KEY` in Vercel Project Environment Variables (recommended for production).
3. Deploy — when `VERCEL` is detected, SQLite automatically uses `/tmp/order_to_audit.db` and seeds on cold start.

> **Note on Serverless Persistence:** `/tmp` on Vercel is ephemeral across cold starts. For persistent production storage, configure an external database or mountable volume.

### 4. Run Automated Tests
```bash
python -m unittest discover -s tests -v
```

---

## Demo Logins (Password: `pass123`)

| Role | Username | Capabilities |
| :--- | :--- | :--- |
| **Salesman A** | `salesman_a` | Mobile order entry, offline queue & sync, own orders & customer sales |
| **Salesman B** | `salesman_b` | Mobile order entry, own orders & customer sales |
| **Factory Admin** | `admin` | Order verification, stock check, GST invoices (PDF/WhatsApp), dispatch, payments, credit notes |
| **Production Supervisor** | `production` | Raw material purchases, BOM production runs, variance alerts, overheads |
| **External Auditor** | `auditor` | Read-only access to all 6 monthly reports + Excel/PDF/CSV/Tally XML exports |
| **Owner** | `owner` | Executive KPIs, variance alerts, cost/packet, stock levels, outstanding dues |

---

## API Overview

| Domain | Prefix | Key Endpoints |
| :--- | :--- | :--- |
| **Auth** | `/api/auth` | `POST /login`, `GET /me`, `GET /demo-users` |
| **Masters** | `/api/masters` | `GET /items`, `GET /customers`, `GET /suppliers`, `GET /boms` |
| **Production** | `/api/production` | `GET/POST /purchases`, `GET/POST /runs`, `PATCH /runs/{id}/overheads`, `GET /plan-from-orders` |
| **Sales & GST** | `/api/sales` | `GET/POST /orders`, `POST /orders/{id}/approve`, `POST /orders/{id}/invoice`, `POST /invoices/{id}/dispatch`, `POST /invoices/{id}/payments`, `POST /invoices/{id}/credit-note`, `GET /invoices/{id}/pdf` |
| **Reports & Audit** | `/api/reports` | `GET /owner-dashboard`, `GET /audit-bundle`, `GET /export/xlsx`, `GET /export/csv`, `GET /export/pdf`, `GET /export/tally-xml` |

---

## Feature Checklist

- **Must Have:** 5-role RBAC login, Product/Customer/Supplier/BOM masters, mobile-friendly order entry & admin approval, GST Tax Invoice PDF, automatic ledger-based stock updates on production & dispatch, planned vs actual variance (`>3%` flagged), stock summary & ledger, Excel/CSV/PDF exports.
- **Should Have:** Purchases & supplier records, payments & customer ageing (`0-30`, `31-60`, `61-90`, `90+` days), cost per packet with overheads, GSTR-1/3B summary, variance alerts, Owner dashboard.
- **Stretch Goals Implemented:** Offline order capture with idempotent sync (`client_offline_id`), batch & expiry tracking on stock ledger, reorder-level low-stock alerts, production planning from pending orders (`/api/production/plan-from-orders`), Tally-compatible XML export (`/api/reports/export/tally-xml`).

---

## Section 5 Benchmark Verification

| Check | Expected | System Output |
| :--- | :--- | :--- |
| Flour closing balance | `120 kg` | **120.0 kg** (`100 + 60 - 40`) |
| Oil closing balance | `19.5 L` | **19.5 L** (`30 - 10.5`) |
| Pouches closing balance | `306 pieces` | **306.0 pieces** (`500 - (188 + 6)`) |
| Finished goods after run | `238 packets` | **238.0 packets** (`50 + 188`) |
| Finished goods after Retailer A dispatch | `88 packets` | **88.0 packets** (`238 - 150`) |
| Yield variance | `-6%`, flagged | **-6.0%**, `yield_flagged = True` |
| Oil consumption variance | `+5%`, flagged | **+5.0%**, `is_flagged = 1` |
| Retailer A invoice | `₹7,500 + ₹187.50 CGST + ₹187.50 SGST = ₹7,875` | **₹7,875.00** (exact integer-paisa) |
| Retailer A outstanding | `₹3,875` | **₹3,875.00** (`7875 - 4000`) |
| Distributor B order (`120 pkts`) | Shortage of `32` packets flagged; IGST applies | **Shortage 32 flagged**; approval blocked; `is_interstate = True` (IGST) |
| Cost per packet | Documented valuation & overhead rule | **₹31.14 / packet** (WAC + direct run overhead allocation) |

### Costing & Assumptions
- **Inventory Valuation:** Weighted Average Cost (WAC). Flour opening `100 kg @ ₹42` + purchase `60 kg @ ₹45` = `160 kg @ ₹43.13/kg (4313 paisa)`.
- **Direct Material + Packaging:** Flour `40 × ₹43.13 = ₹1,725.20` + Oil `10.5 × ₹140 = ₹1,470` + Spice `1.2 × ₹200 = ₹240` + Pouches `194 × ₹2.50 = ₹485` + Cartons `9 × ₹15 = ₹135` = **₹4,055.20**.
- **Overhead Allocation:** Direct per-run allocation (`₹1,200` labour + `₹600` gas/power = `₹1,800`). Total run cost = **₹5,855.20** ÷ `188` good packets = **₹31.14 / packet** (Gross margin **₹18.86 / packet** against ₹50 selling price).
- **Known Scope Boundaries:** Customer-specific price lists and partial dispatch are omitted in favor of clean single-dispatch invoices; GST e-Invoice IRN generation is not wired to NIC portal.
