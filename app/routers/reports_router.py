import csv
from datetime import date, datetime
from io import BytesIO, StringIO
from fastapi import APIRouter, Depends, Query, Response
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from app.auth import get_current_user
from app.config import FACTORY_GSTIN, FACTORY_NAME
from app.database import db_session
from app.utils import get_weighted_avg_cost_paisa, paisa_to_rupees, round_qty

router = APIRouter(prefix="/api/reports", tags=["reports"])


def _build_audit_data(conn, start_date: str | None, end_date: str | None) -> dict:
    s_date = start_date or "2026-01-01"
    e_date = end_date or "2099-12-31"
    today = date.today().isoformat()

    # 1. Sales Register
    sales_rows = conn.execute(
        """
        SELECT inv.invoice_no, inv.invoice_date, c.name AS customer_name, c.gstin AS customer_gstin,
               inv.place_of_supply, inv.is_interstate, inv.taxable_value_paisa, inv.cgst_paisa,
               inv.sgst_paisa, inv.igst_paisa, inv.total_amount_paisa, inv.paid_amount_paisa, inv.status
        FROM invoices inv
        JOIN customers c ON c.id = inv.customer_id
        WHERE inv.invoice_date BETWEEN ? AND ?
        ORDER BY inv.id
        """,
        (s_date, e_date),
    ).fetchall()
    sales_register = []
    for r in sales_rows:
        d = dict(r)
        d["taxable_rupees"] = paisa_to_rupees(d["taxable_value_paisa"])
        d["cgst_rupees"] = paisa_to_rupees(d["cgst_paisa"])
        d["sgst_rupees"] = paisa_to_rupees(d["sgst_paisa"])
        d["igst_rupees"] = paisa_to_rupees(d["igst_paisa"])
        d["total_rupees"] = paisa_to_rupees(d["total_amount_paisa"])
        d["paid_rupees"] = paisa_to_rupees(d["paid_amount_paisa"])
        d["outstanding_rupees"] = paisa_to_rupees(d["total_amount_paisa"] - d["paid_amount_paisa"]) if d["status"] != "cancelled" else 0.0
        sales_register.append(d)

    # Customer-wise & Product-wise sales
    cust_sales = [
        {
            "customer_name": r["customer_name"],
            "invoice_count": r["cnt"],
            "taxable_rupees": paisa_to_rupees(r["taxable_p"]),
            "total_rupees": paisa_to_rupees(r["total_p"]),
        }
        for r in conn.execute(
            """
            SELECT c.name AS customer_name, COUNT(inv.id) AS cnt,
                   COALESCE(SUM(inv.taxable_value_paisa), 0) AS taxable_p,
                   COALESCE(SUM(inv.total_amount_paisa), 0) AS total_p
            FROM invoices inv
            JOIN customers c ON c.id = inv.customer_id
            WHERE inv.status != 'cancelled' AND inv.invoice_date BETWEEN ? AND ?
            GROUP BY c.id
            """,
            (s_date, e_date),
        ).fetchall()
    ]

    prod_sales = [
        {
            "item_name": r["item_name"],
            "qty_packets": r["qty"],
            "taxable_rupees": paisa_to_rupees(r["taxable_p"]),
            "total_rupees": paisa_to_rupees(r["total_p"]),
        }
        for r in conn.execute(
            """
            SELECT i.name AS item_name, COALESCE(SUM(il.qty_packets), 0) AS qty,
                   COALESCE(SUM(il.taxable_value_paisa), 0) AS taxable_p,
                   COALESCE(SUM(il.line_total_paisa), 0) AS total_p
            FROM invoice_lines il
            JOIN invoices inv ON inv.id = il.invoice_id
            JOIN items i ON i.id = il.item_id
            WHERE inv.status != 'cancelled' AND inv.invoice_date BETWEEN ? AND ?
            GROUP BY i.id
            """,
            (s_date, e_date),
        ).fetchall()
    ]

    # 2. GST Summary (GSTR-1 / GSTR-3B shape)
    gst_rows = conn.execute(
        """
        SELECT il.hsn_code, il.gst_rate_bps,
               SUM(il.qty_packets) AS total_qty,
               SUM(il.taxable_value_paisa) AS taxable_p,
               SUM(il.cgst_paisa) AS cgst_p,
               SUM(il.sgst_paisa) AS sgst_p,
               SUM(il.igst_paisa) AS igst_p,
               SUM(il.line_total_paisa) AS total_p
        FROM invoice_lines il
        JOIN invoices inv ON inv.id = il.invoice_id
        WHERE inv.status != 'cancelled' AND inv.invoice_date BETWEEN ? AND ?
        GROUP BY il.hsn_code, il.gst_rate_bps
        """,
        (s_date, e_date),
    ).fetchall()
    gst_hsn_summary = [
        {
            "hsn_code": r["hsn_code"],
            "gst_rate_pct": r["gst_rate_bps"] / 100.0,
            "total_qty": r["total_qty"],
            "taxable_rupees": paisa_to_rupees(r["taxable_p"]),
            "cgst_rupees": paisa_to_rupees(r["cgst_p"]),
            "sgst_rupees": paisa_to_rupees(r["sgst_p"]),
            "igst_rupees": paisa_to_rupees(r["igst_p"]),
            "total_rupees": paisa_to_rupees(r["total_p"]),
        }
        for r in gst_rows
    ]

    # 3. Purchase Register
    pur_rows = conn.execute(
        """
        SELECT p.purchase_no, p.purchase_date, s.name AS supplier_name, s.gstin AS supplier_gstin,
               i.name AS item_name, pl.qty, pl.unit, pl.rate_paisa, pl.line_total_paisa, pl.batch_no
        FROM purchase_lines pl
        JOIN purchases p ON p.id = pl.purchase_id
        JOIN suppliers s ON s.id = p.supplier_id
        JOIN items i ON i.id = pl.item_id
        WHERE p.purchase_date BETWEEN ? AND ?
        ORDER BY p.id
        """,
        (s_date, e_date),
    ).fetchall()
    purchase_register = [
        {
            **dict(r),
            "rate_rupees": paisa_to_rupees(r["rate_paisa"]),
            "line_total_rupees": paisa_to_rupees(r["line_total_paisa"]),
        }
        for r in pur_rows
    ]

    # 4. Stock Summary & Stock Ledger
    items = conn.execute("SELECT * FROM items WHERE is_active = 1 ORDER BY category, id").fetchall()
    stock_summary = []
    for it in items:
        movs = conn.execute(
            """
            SELECT
                COALESCE(SUM(CASE WHEN movement_type = 'OPENING' THEN qty_delta ELSE 0 END), 0) AS opening_qty,
                COALESCE(SUM(CASE WHEN movement_type IN ('PURCHASE', 'PRODUCTION_OUTPUT', 'CREDIT_NOTE_RETURN') THEN qty_delta ELSE 0 END), 0) AS receipts_qty,
                COALESCE(SUM(CASE WHEN movement_type IN ('PRODUCTION_ISSUE', 'DISPATCH') THEN -qty_delta ELSE 0 END), 0) AS issues_qty,
                COALESCE(SUM(CASE WHEN movement_type = 'ADJUSTMENT' THEN qty_delta ELSE 0 END), 0) AS adj_qty,
                COALESCE(SUM(qty_delta), 0) AS closing_qty
            FROM stock_ledger
            WHERE item_id = ? AND movement_date <= ?
            """,
            (it["id"], e_date),
        ).fetchone()
        wac_p = get_weighted_avg_cost_paisa(conn, it["id"])
        closing = round_qty(movs["closing_qty"])
        stock_summary.append({
            "item_id": it["id"],
            "sku": it["sku"],
            "name": it["name"],
            "category": it["category"],
            "unit": it["base_unit"],
            "opening": round_qty(movs["opening_qty"]),
            "receipts": round_qty(movs["receipts_qty"]),
            "issues_or_sales": round_qty(movs["issues_qty"]),
            "adjustments": round_qty(movs["adj_qty"]),
            "closing": closing,
            "wac_rupees": paisa_to_rupees(wac_p),
            "closing_value_rupees": round(closing * paisa_to_rupees(wac_p), 2),
        })

    ledger_rows = conn.execute(
        """
        SELECT sl.id, sl.movement_date, i.sku, i.name AS item_name, i.category,
               sl.movement_type, sl.qty_delta, sl.unit, sl.unit_cost_paisa, sl.total_cost_paisa,
               sl.batch_no, sl.expiry_date, sl.reference_type, sl.reference_no, sl.notes
        FROM stock_ledger sl
        JOIN items i ON i.id = sl.item_id
        WHERE sl.movement_date BETWEEN ? AND ?
        ORDER BY sl.id
        """,
        (s_date, e_date),
    ).fetchall()
    stock_ledger = [
        {
            **dict(r),
            "unit_cost_rupees": paisa_to_rupees(r["unit_cost_paisa"]),
            "total_cost_rupees": paisa_to_rupees(r["total_cost_paisa"]),
        }
        for r in ledger_rows
    ]

    # 5. Production Report
    runs = conn.execute(
        """
        SELECT pr.*, i.name AS finished_item_name, i.selling_price_paisa
        FROM production_runs pr
        JOIN items i ON i.id = pr.finished_item_id
        WHERE pr.run_date BETWEEN ? AND ?
        ORDER BY pr.id
        """,
        (s_date, e_date),
    ).fetchall()
    production_report = []
    for r in runs:
        cons = conn.execute(
            """
            SELECT pc.*, i.name AS item_name
            FROM production_consumptions pc
            JOIN items i ON i.id = pc.item_id
            WHERE pc.run_id = ?
            """,
            (r["id"],),
        ).fetchall()
        production_report.append({
            "run_no": r["run_no"],
            "run_date": r["run_date"],
            "product": r["finished_item_name"],
            "expected_packets": r["expected_output_packets"],
            "actual_good_packets": r["actual_good_packets"],
            "damaged_pouches": r["damaged_pouches"],
            "cartons_used": r["cartons_used"],
            "yield_variance_pct": r["yield_variance_pct"],
            "yield_flagged": bool(r["yield_flagged"]),
            "material_cost_rupees": paisa_to_rupees(r["material_cost_paisa"]),
            "labour_cost_rupees": paisa_to_rupees(r["labour_cost_paisa"]),
            "overhead_cost_rupees": paisa_to_rupees(r["overhead_cost_paisa"]),
            "total_cost_rupees": paisa_to_rupees(r["total_cost_paisa"]),
            "cost_per_packet_rupees": paisa_to_rupees(r["cost_per_packet_paisa"]),
            "selling_price_rupees": paisa_to_rupees(r["selling_price_paisa"]),
            "consumptions": [dict(c) for c in cons],
        })

    # 6. Payments & Customer Outstanding with Ageing
    pay_rows = conn.execute(
        """
        SELECT p.receipt_no, p.payment_date, c.name AS customer_name, inv.invoice_no,
               p.amount_paisa, p.payment_mode, p.reference_no
        FROM payments p
        JOIN customers c ON c.id = p.customer_id
        JOIN invoices inv ON inv.id = p.invoice_id
        WHERE p.payment_date BETWEEN ? AND ?
        ORDER BY p.id
        """,
        (s_date, e_date),
    ).fetchall()
    payments = [{**dict(r), "amount_rupees": paisa_to_rupees(r["amount_paisa"])} for r in pay_rows]

    inv_out = conn.execute(
        """
        SELECT c.id AS customer_id, c.name AS customer_name, inv.invoice_no, inv.invoice_date,
               (inv.total_amount_paisa - inv.paid_amount_paisa) AS bal_p
        FROM invoices inv
        JOIN customers c ON c.id = inv.customer_id
        WHERE inv.status != 'cancelled' AND (inv.total_amount_paisa - inv.paid_amount_paisa) > 0
        """
    ).fetchall()
    ageing_map: dict[int, dict] = {}
    today_dt = datetime.strptime(today, "%Y-%m-%d").date()
    for r in inv_out:
        cid = r["customer_id"]
        if cid not in ageing_map:
            ageing_map[cid] = {
                "customer_name": r["customer_name"],
                "total_outstanding_rupees": 0.0,
                "bucket_0_30": 0.0,
                "bucket_31_60": 0.0,
                "bucket_61_90": 0.0,
                "bucket_90_plus": 0.0,
            }
        inv_dt = datetime.strptime(r["invoice_date"], "%Y-%m-%d").date()
        days = (today_dt - inv_dt).days
        bal = paisa_to_rupees(r["bal_p"])
        ageing_map[cid]["total_outstanding_rupees"] = round(ageing_map[cid]["total_outstanding_rupees"] + bal, 2)
        if days <= 30:
            ageing_map[cid]["bucket_0_30"] = round(ageing_map[cid]["bucket_0_30"] + bal, 2)
        elif days <= 60:
            ageing_map[cid]["bucket_31_60"] = round(ageing_map[cid]["bucket_31_60"] + bal, 2)
        elif days <= 90:
            ageing_map[cid]["bucket_61_90"] = round(ageing_map[cid]["bucket_61_90"] + bal, 2)
        else:
            ageing_map[cid]["bucket_90_plus"] = round(ageing_map[cid]["bucket_90_plus"] + bal, 2)

    audit_logs = [
        dict(r)
        for r in conn.execute("SELECT * FROM audit_logs ORDER BY id DESC LIMIT 50").fetchall()
    ]

    return {
        "period": {"start_date": s_date, "end_date": e_date},
        "sales_register": sales_register,
        "customer_wise_sales": cust_sales,
        "product_wise_sales": prod_sales,
        "gst_summary": gst_hsn_summary,
        "purchase_register": purchase_register,
        "stock_summary": stock_summary,
        "stock_ledger": stock_ledger,
        "production_report": production_report,
        "payments": payments,
        "outstanding_ageing": list(ageing_map.values()),
        "audit_logs": audit_logs,
    }


@router.get("/owner-dashboard")
def owner_dashboard(user: dict = Depends(get_current_user)):
    with db_session() as conn:
        today = date.today().isoformat()
        orders_today = conn.execute(
            "SELECT COUNT(*) AS c, COALESCE(SUM(total_taxable_paisa), 0) AS val FROM sales_orders WHERE order_date = ?",
            (today,),
        ).fetchone()
        total_orders = conn.execute(
            "SELECT COUNT(*) AS c, COALESCE(SUM(total_taxable_paisa), 0) AS val FROM sales_orders"
        ).fetchone()
        outstanding = conn.execute(
            "SELECT COALESCE(SUM(total_amount_paisa - paid_amount_paisa), 0) AS val FROM invoices WHERE status != 'cancelled'"
        ).fetchone()
        variance_alerts = conn.execute(
            """
            SELECT pr.run_no, i.name AS product, pr.yield_variance_pct, pr.yield_flagged,
                   pc.item_id, it.name AS material_name, pc.variance_pct, pc.is_flagged
            FROM production_runs pr
            JOIN items i ON i.id = pr.finished_item_id
            LEFT JOIN production_consumptions pc ON pc.run_id = pr.id AND pc.is_flagged = 1
            LEFT JOIN items it ON it.id = pc.item_id
            WHERE pr.yield_flagged = 1 OR pc.is_flagged = 1
            ORDER BY pr.id DESC
            """
        ).fetchall()
        latest_cost = conn.execute(
            """
            SELECT pr.run_no, i.name AS product, pr.cost_per_packet_paisa, i.selling_price_paisa
            FROM production_runs pr
            JOIN items i ON i.id = pr.finished_item_id
            ORDER BY pr.id DESC LIMIT 5
            """
        ).fetchall()
        stock_items = conn.execute(
            """
            SELECT i.sku, i.name, i.category, i.base_unit, i.reorder_level,
                   COALESCE(SUM(sl.qty_delta), 0) AS qty
            FROM items i
            LEFT JOIN stock_ledger sl ON sl.item_id = i.id
            GROUP BY i.id
            ORDER BY i.category, i.id
            """
        ).fetchall()

    return {
        "orders_today_count": orders_today["c"],
        "orders_today_rupees": paisa_to_rupees(orders_today["val"]),
        "total_orders_count": total_orders["c"],
        "total_orders_rupees": paisa_to_rupees(total_orders["val"]),
        "total_outstanding_rupees": paisa_to_rupees(outstanding["val"]),
        "variance_alerts": [dict(r) for r in variance_alerts],
        "latest_costing": [
            {
                "run_no": r["run_no"],
                "product": r["product"],
                "cost_per_packet_rupees": paisa_to_rupees(r["cost_per_packet_paisa"]),
                "selling_price_rupees": paisa_to_rupees(r["selling_price_paisa"]),
                "margin_rupees": round(paisa_to_rupees(r["selling_price_paisa"] - r["cost_per_packet_paisa"]), 2),
            }
            for r in latest_cost
        ],
        "stock_levels": [
            {**dict(s), "qty": round_qty(s["qty"]), "low_stock": s["qty"] <= s["reorder_level"]}
            for s in stock_items
        ],
    }


@router.get("/audit-bundle")
def audit_bundle(
    start_date: str | None = Query(default=None),
    end_date: str | None = Query(default=None),
    user: dict = Depends(get_current_user),
):
    with db_session() as conn:
        return _build_audit_data(conn, start_date, end_date)


@router.get("/export/xlsx")
def export_excel(
    start_date: str | None = Query(default=None),
    end_date: str | None = Query(default=None),
    user: dict = Depends(get_current_user),
):
    with db_session() as conn:
        data = _build_audit_data(conn, start_date, end_date)

    wb = Workbook()
    header_fill = PatternFill(start_color="1E293B", end_color="1E293B", fill_type="solid")
    header_font = Font(color="FFFFFF", bold=True)

    def add_sheet(title: str, headers: list[str], rows: list[list]):
        ws = wb.create_sheet(title=title)
        ws.append(headers)
        for cell in ws[1]:
            cell.fill = header_fill
            cell.font = header_font
        for row in rows:
            ws.append(row)
        for col in ws.columns:
            max_len = max(len(str(c.value or "")) for c in col)
            ws.column_dimensions[col[0].column_letter].width = min(max_len + 4, 38)

    # Remove default empty sheet after adding real sheets
    add_sheet(
        "Sales Register",
        ["Invoice No", "Date", "Customer", "GSTIN", "Place of Supply", "Taxable (Rs)", "CGST", "SGST", "IGST", "Total (Rs)", "Paid (Rs)", "Outstanding (Rs)", "Status"],
        [[r["invoice_no"], r["invoice_date"], r["customer_name"], r["customer_gstin"] or "", r["place_of_supply"], r["taxable_rupees"], r["cgst_rupees"], r["sgst_rupees"], r["igst_rupees"], r["total_rupees"], r["paid_rupees"], r["outstanding_rupees"], r["status"]] for r in data["sales_register"]],
    )
    add_sheet(
        "GST Summary",
        ["HSN Code", "GST Rate %", "Qty", "Taxable (Rs)", "CGST (Rs)", "SGST (Rs)", "IGST (Rs)", "Total (Rs)"],
        [[r["hsn_code"], r["gst_rate_pct"], r["total_qty"], r["taxable_rupees"], r["cgst_rupees"], r["sgst_rupees"], r["igst_rupees"], r["total_rupees"]] for r in data["gst_summary"]],
    )
    add_sheet(
        "Purchase Register",
        ["Purchase No", "Date", "Supplier", "Item", "Qty", "Unit", "Rate (Rs)", "Total (Rs)", "Batch"],
        [[r["purchase_no"], r["purchase_date"], r["supplier_name"], r["item_name"], r["qty"], r["unit"], r["rate_rupees"], r["line_total_rupees"], r["batch_no"] or ""] for r in data["purchase_register"]],
    )
    add_sheet(
        "Stock Summary",
        ["SKU", "Item", "Category", "Unit", "Opening", "Receipts", "Issues/Sales", "Closing", "WAC (Rs)", "Closing Value (Rs)"],
        [[r["sku"], r["name"], r["category"], r["unit"], r["opening"], r["receipts"], r["issues_or_sales"], r["closing"], r["wac_rupees"], r["closing_value_rupees"]] for r in data["stock_summary"]],
    )
    add_sheet(
        "Stock Ledger",
        ["Date", "SKU", "Item", "Movement", "Qty Delta", "Unit", "Unit Cost (Rs)", "Total Cost (Rs)", "Ref No", "Notes"],
        [[r["movement_date"], r["sku"], r["item_name"], r["movement_type"], r["qty_delta"], r["unit"], r["unit_cost_rupees"], r["total_cost_rupees"], r["reference_no"], r["notes"] or ""] for r in data["stock_ledger"]],
    )
    add_sheet(
        "Production Report",
        ["Run No", "Date", "Product", "Expected Pkts", "Actual Good", "Damaged Pouches", "Cartons Used", "Yield Var %", "Flagged", "Material (Rs)", "Labour (Rs)", "Overhead (Rs)", "Total Cost (Rs)", "Cost/Pkt (Rs)"],
        [[r["run_no"], r["run_date"], r["product"], r["expected_packets"], r["actual_good_packets"], r["damaged_pouches"], r["cartons_used"], r["yield_variance_pct"], "YES" if r["yield_flagged"] else "NO", r["material_cost_rupees"], r["labour_cost_rupees"], r["overhead_cost_rupees"], r["total_cost_rupees"], r["cost_per_packet_rupees"]] for r in data["production_report"]],
    )
    add_sheet(
        "Outstanding Ageing",
        ["Customer", "Total Outstanding (Rs)", "0-30 Days", "31-60 Days", "61-90 Days", "90+ Days"],
        [[r["customer_name"], r["total_outstanding_rupees"], r["bucket_0_30"], r["bucket_31_60"], r["bucket_61_90"], r["bucket_90_plus"]] for r in data["outstanding_ageing"]],
    )
    del wb["Sheet"]

    buf = BytesIO()
    wb.save(buf)
    return Response(
        content=buf.getvalue(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="monthly_audit_report.xlsx"'},
    )


@router.get("/export/csv")
def export_csv(
    report: str = Query(default="stock_summary"),
    start_date: str | None = Query(default=None),
    end_date: str | None = Query(default=None),
    user: dict = Depends(get_current_user),
):
    with db_session() as conn:
        data = _build_audit_data(conn, start_date, end_date)
    rows = data.get(report, data["stock_summary"])
    out = StringIO()
    if rows:
        keys = [k for k in rows[0].keys() if not isinstance(rows[0][k], (list, dict))]
        writer = csv.DictWriter(out, fieldnames=keys)
        writer.writeheader()
        for r in rows:
            writer.writerow({k: r.get(k) for k in keys})
    return Response(
        content=out.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{report}.csv"'},
    )


@router.get("/export/pdf")
def export_pdf(
    start_date: str | None = Query(default=None),
    end_date: str | None = Query(default=None),
    user: dict = Depends(get_current_user),
):
    with db_session() as conn:
        data = _build_audit_data(conn, start_date, end_date)

    buf = BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=12 * mm, rightMargin=12 * mm, topMargin=12 * mm, bottomMargin=12 * mm)
    styles = getSampleStyleSheet()
    elems = [
        Paragraph(f"<b>{FACTORY_NAME} — Monthly Auditor Report</b>", styles["Title"]),
        Paragraph(f"GSTIN: {FACTORY_GSTIN} | Period: {data['period']['start_date']} to {data['period']['end_date']}", styles["Normal"]),
        Spacer(1, 10),
    ]

    def add_section(title: str, headers: list[str], rows: list[list]):
        elems.append(Paragraph(f"<b>{title}</b>", styles["Heading3"]))
        t_data = [headers] + (rows if rows else [["No records"] + [""] * (len(headers) - 1)])
        t = Table(t_data, repeatRows=1)
        t.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1e293b")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTSIZE", (0, 0), (-1, -1), 8),
            ("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
        ]))
        elems.append(t)
        elems.append(Spacer(1, 10))

    add_section(
        "1. Sales Register",
        ["Invoice No", "Date", "Customer", "Taxable", "CGST", "SGST", "IGST", "Total", "Paid", "Outstanding"],
        [[r["invoice_no"], r["invoice_date"], r["customer_name"], r["taxable_rupees"], r["cgst_rupees"], r["sgst_rupees"], r["igst_rupees"], r["total_rupees"], r["paid_rupees"], r["outstanding_rupees"]] for r in data["sales_register"]],
    )
    add_section(
        "2. Stock Summary",
        ["SKU", "Item", "Category", "Unit", "Opening", "Receipts", "Issues/Sales", "Closing", "WAC (Rs)"],
        [[r["sku"], r["name"], r["category"], r["unit"], r["opening"], r["receipts"], r["issues_or_sales"], r["closing"], r["wac_rupees"]] for r in data["stock_summary"]],
    )
    add_section(
        "3. Production & Variance Report",
        ["Run No", "Product", "Expected", "Actual", "Yield Var %", "Material (Rs)", "Overheads (Rs)", "Total (Rs)", "Cost/Pkt (Rs)"],
        [[r["run_no"], r["product"], r["expected_packets"], r["actual_good_packets"], f"{r['yield_variance_pct']}%", r["material_cost_rupees"], round(r["labour_cost_rupees"] + r["overhead_cost_rupees"], 2), r["total_cost_rupees"], r["cost_per_packet_rupees"]] for r in data["production_report"]],
    )

    doc.build(elems)
    return Response(
        content=buf.getvalue(),
        media_type="application/pdf",
        headers={"Content-Disposition": 'attachment; filename="monthly_audit_report.pdf"'},
    )


@router.get("/export/tally-xml")
def export_tally_xml(user: dict = Depends(get_current_user)):
    """Stretch goal: Tally-compatible XML import for posted sales invoices."""
    with db_session() as conn:
        invs = conn.execute(
            """
            SELECT inv.*, c.name AS customer_name
            FROM invoices inv
            JOIN customers c ON c.id = inv.customer_id
            WHERE inv.status != 'cancelled'
            """
        ).fetchall()
    vouchers = []
    for inv in invs:
        vouchers.append(
            f"""    <TALLYMESSAGE xmlns:UDF="TallyUDF">
      <VOUCHER VCHTYPE="Sales" ACTION="Create">
        <DATE>{inv['invoice_date'].replace('-', '')}</DATE>
        <VOUCHERNUMBER>{inv['invoice_no']}</VOUCHERNUMBER>
        <PARTYLEDGERNAME>{inv['customer_name']}</PARTYLEDGERNAME>
        <AMOUNT>{paisa_to_rupees(inv['total_amount_paisa']):.2f}</AMOUNT>
      </VOUCHER>
    </TALLYMESSAGE>"""
        )
    xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<ENVELOPE>
  <HEADER><TALLYREQUEST>Import Data</TALLYREQUEST></HEADER>
  <BODY>
    <IMPORTDATA>
      <REQUESTDESC><REPORTNAME>Vouchers</REPORTNAME></REQUESTDESC>
      <REQUESTDATA>
{chr(10).join(vouchers)}
      </REQUESTDATA>
    </IMPORTDATA>
  </BODY>
</ENVELOPE>"""
    return Response(
        content=xml,
        media_type="application/xml",
        headers={"Content-Disposition": 'attachment; filename="tally_sales_vouchers.xml"'},
    )
