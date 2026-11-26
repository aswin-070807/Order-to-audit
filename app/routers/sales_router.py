from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
from io import BytesIO
from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from reportlab.lib.styles import getSampleStyleSheet
from app.auth import get_current_user, require_roles
from app.config import (
    FACTORY_ADDRESS,
    FACTORY_EMAIL,
    FACTORY_GSTIN,
    FACTORY_NAME,
    FACTORY_PHONE,
    FACTORY_STATE,
    FACTORY_STATE_CODE,
    FINANCIAL_YEAR,
)
from app.database import db_session
from app.utils import get_item_balance, next_doc_number, paisa_to_rupees, record_audit_log, to_paisa

router = APIRouter(prefix="/api/sales", tags=["sales"])


class OrderLineIn(BaseModel):
    item_id: int
    qty_packets: int = Field(gt=0)
    unit_price_rupees: float | None = Field(default=None, gt=0)


class OrderCreate(BaseModel):
    customer_id: int
    order_date: str | None = None
    client_offline_id: str | None = None
    notes: str | None = None
    lines: list[OrderLineIn]


class OrderApprove(BaseModel):
    action: str = Field(pattern="^(approve|reject)$")
    lines: list[OrderLineIn] | None = None
    notes: str | None = None


class PaymentCreate(BaseModel):
    amount_rupees: float = Field(gt=0)
    payment_mode: str = Field(default="upi", pattern="^(cash|upi|neft|cheque)$")
    payment_date: str | None = None
    reference_no: str | None = None


class CreditNoteCreate(BaseModel):
    reason: str = Field(min_length=3)


@router.get("/orders")
def list_orders(user: dict = Depends(get_current_user)):
    with db_session() as conn:
        query = """
            SELECT so.*, c.name AS customer_name, c.state AS customer_state, c.state_code AS customer_state_code,
                   c.gstin AS customer_gstin, u.full_name AS salesman_name
            FROM sales_orders so
            JOIN customers c ON c.id = so.customer_id
            JOIN users u ON u.id = so.salesman_id
        """
        params = []
        if user["role"] == "salesman":
            query += " WHERE so.salesman_id = ?"
            params.append(user["id"])
        query += " ORDER BY so.id DESC"
        orders = conn.execute(query, params).fetchall()

        result = []
        for o in orders:
            od = dict(o)
            od["total_taxable_rupees"] = paisa_to_rupees(od["total_taxable_paisa"])
            od["is_interstate"] = od["customer_state_code"] != FACTORY_STATE_CODE
            lines = conn.execute(
                """
                SELECT sol.*, i.name AS item_name, i.sku, i.hsn_code, i.gst_rate_bps
                FROM sales_order_lines sol
                JOIN items i ON i.id = sol.item_id
                WHERE sol.order_id = ?
                """,
                (od["id"],),
            ).fetchall()
            enriched_lines = []
            has_shortage = False
            for l in lines:
                ld = dict(l)
                avail = int(get_item_balance(conn, ld["item_id"]))
                shortage = max(0, ld["qty_packets"] - avail)
                if shortage > 0 and od["status"] in ("submitted", "approved"):
                    has_shortage = True
                ld["available_stock"] = avail
                ld["shortage_packets"] = shortage
                ld["unit_price_rupees"] = paisa_to_rupees(ld["unit_price_paisa"])
                ld["line_total_rupees"] = paisa_to_rupees(ld["line_total_paisa"])
                enriched_lines.append(ld)
            od["lines"] = enriched_lines
            od["has_shortage"] = has_shortage
            inv = conn.execute("SELECT id, invoice_no, status FROM invoices WHERE order_id = ?", (od["id"],)).fetchone()
            od["invoice"] = dict(inv) if inv else None
            result.append(od)
    return {"orders": result}


@router.post("/orders", status_code=status.HTTP_201_CREATED)
def create_order(
    payload: OrderCreate,
    user: dict = Depends(require_roles("salesman", "admin", "owner")),
):
    if not payload.lines:
        raise HTTPException(status_code=400, detail="Order must have at least one line")
    o_date = payload.order_date or date.today().isoformat()

    with db_session() as conn:
        if payload.client_offline_id:
            existing = conn.execute(
                "SELECT id, order_no, total_taxable_paisa FROM sales_orders WHERE client_offline_id = ?",
                (payload.client_offline_id,),
            ).fetchone()
            if existing:
                return {
                    "id": existing["id"],
                    "order_no": existing["order_no"],
                    "total_taxable_rupees": paisa_to_rupees(existing["total_taxable_paisa"]),
                    "deduplicated": True,
                }

        cust = conn.execute("SELECT * FROM customers WHERE id = ?", (payload.customer_id,)).fetchone()
        if not cust:
            raise HTTPException(status_code=404, detail="Customer not found")

        order_no = next_doc_number(conn, "sales_orders", "order_no", "ORD")
        cur = conn.execute(
            """
            INSERT INTO sales_orders (order_no, client_offline_id, customer_id, salesman_id, order_date, status, notes)
            VALUES (?, ?, ?, ?, ?, 'submitted', ?)
            """,
            (order_no, payload.client_offline_id, payload.customer_id, user["id"], o_date, payload.notes),
        )
        order_id = cur.lastrowid
        total_taxable_p = 0
        shortages = []

        for line in payload.lines:
            item = conn.execute("SELECT * FROM items WHERE id = ? AND category = 'finished_good'", (line.item_id,)).fetchone()
            if not item:
                raise HTTPException(status_code=404, detail=f"Finished product {line.item_id} not found")
            unit_p = to_paisa(line.unit_price_rupees) if line.unit_price_rupees else item["selling_price_paisa"]
            line_total_p = unit_p * line.qty_packets
            total_taxable_p += line_total_p

            avail = int(get_item_balance(conn, item["id"]))
            if line.qty_packets > avail:
                shortages.append({"item_name": item["name"], "requested": line.qty_packets, "available": avail, "shortage": line.qty_packets - avail})

            conn.execute(
                """
                INSERT INTO sales_order_lines (order_id, item_id, qty_packets, unit_price_paisa, line_total_paisa)
                VALUES (?, ?, ?, ?, ?)
                """,
                (order_id, item["id"], line.qty_packets, unit_p, line_total_p),
            )

        conn.execute("UPDATE sales_orders SET total_taxable_paisa = ? WHERE id = ?", (total_taxable_p, order_id))
        record_audit_log(conn, user["id"], user["username"], "CREATE_ORDER", "sales_order", order_id, f"{order_no} for {cust['name']}")

    return {
        "id": order_id,
        "order_no": order_no,
        "total_taxable_rupees": paisa_to_rupees(total_taxable_p),
        "shortages": shortages,
        "deduplicated": False,
    }


@router.post("/orders/{order_id}/approve")
def approve_or_reject_order(
    order_id: int,
    payload: OrderApprove,
    user: dict = Depends(require_roles("admin", "owner")),
):
    with db_session() as conn:
        order = conn.execute("SELECT * FROM sales_orders WHERE id = ?", (order_id,)).fetchone()
        if not order:
            raise HTTPException(status_code=404, detail="Order not found")
        if order["status"] not in ("submitted", "approved"):
            raise HTTPException(status_code=400, detail=f"Cannot modify order in status '{order['status']}'")

        if payload.action == "reject":
            conn.execute(
                "UPDATE sales_orders SET status = 'rejected', notes = COALESCE(?, notes), approved_by = ?, approved_at = ? WHERE id = ?",
                (payload.notes, user["id"], datetime.now().isoformat(), order_id),
            )
            record_audit_log(conn, user["id"], user["username"], "REJECT_ORDER", "sales_order", order_id, payload.notes)
            return {"order_id": order_id, "status": "rejected"}

        if payload.lines:
            conn.execute("DELETE FROM sales_order_lines WHERE order_id = ?", (order_id,))
            total_p = 0
            for l in payload.lines:
                item = conn.execute("SELECT * FROM items WHERE id = ?", (l.item_id,)).fetchone()
                unit_p = to_paisa(l.unit_price_rupees) if l.unit_price_rupees else item["selling_price_paisa"]
                lt = unit_p * l.qty_packets
                total_p += lt
                conn.execute(
                    "INSERT INTO sales_order_lines (order_id, item_id, qty_packets, unit_price_paisa, line_total_paisa) VALUES (?, ?, ?, ?, ?)",
                    (order_id, l.item_id, l.qty_packets, unit_p, lt),
                )
            conn.execute("UPDATE sales_orders SET total_taxable_paisa = ? WHERE id = ?", (total_p, order_id))

        # Check stock before approving
        lines = conn.execute(
            """
            SELECT sol.*, i.name AS item_name
            FROM sales_order_lines sol
            JOIN items i ON i.id = sol.item_id
            WHERE sol.order_id = ?
            """,
            (order_id,),
        ).fetchall()
        for l in lines:
            avail = int(get_item_balance(conn, l["item_id"]))
            if l["qty_packets"] > avail:
                raise HTTPException(
                    status_code=400,
                    detail=f"Insufficient finished-goods stock for {l['item_name']}: available {avail}, requested {l['qty_packets']} (shortage {l['qty_packets'] - avail})",
                )

        conn.execute(
            "UPDATE sales_orders SET status = 'approved', approved_by = ?, approved_at = ?, notes = COALESCE(?, notes) WHERE id = ?",
            (user["id"], datetime.now().isoformat(), payload.notes, order_id),
        )
        record_audit_log(conn, user["id"], user["username"], "APPROVE_ORDER", "sales_order", order_id, "Approved")
    return {"order_id": order_id, "status": "approved"}


@router.post("/orders/{order_id}/invoice", status_code=status.HTTP_201_CREATED)
def generate_gst_invoice(
    order_id: int,
    user: dict = Depends(require_roles("admin", "owner")),
):
    with db_session() as conn:
        order = conn.execute("SELECT * FROM sales_orders WHERE id = ?", (order_id,)).fetchone()
        if not order:
            raise HTTPException(status_code=404, detail="Order not found")
        if order["status"] != "approved":
            raise HTTPException(status_code=400, detail="Order must be approved before invoicing")

        existing = conn.execute("SELECT id FROM invoices WHERE order_id = ?", (order_id,)).fetchone()
        if existing:
            raise HTTPException(status_code=400, detail="Invoice already exists for this order")

        cust = conn.execute("SELECT * FROM customers WHERE id = ?", (order["customer_id"],)).fetchone()
        lines = conn.execute(
            """
            SELECT sol.*, i.hsn_code, i.gst_rate_bps, i.name AS item_name
            FROM sales_order_lines sol
            JOIN items i ON i.id = sol.item_id
            WHERE sol.order_id = ?
            """,
            (order_id,),
        ).fetchall()

        is_interstate = 1 if cust["state_code"] != FACTORY_STATE_CODE else 0
        inv_seq = conn.execute("SELECT COUNT(*) AS c FROM invoices WHERE financial_year = ?", (FINANCIAL_YEAR,)).fetchone()["c"] + 1
        inv_no = f"INV/{FINANCIAL_YEAR}/{inv_seq:04d}"
        inv_date = date.today().isoformat()

        total_taxable_p = 0
        total_cgst_p = 0
        total_sgst_p = 0
        total_igst_p = 0

        cur = conn.execute(
            """
            INSERT INTO invoices
            (invoice_no, financial_year, order_id, customer_id, invoice_date, place_of_supply, is_interstate,
             taxable_value_paisa, cgst_paisa, sgst_paisa, igst_paisa, total_amount_paisa, status, created_by)
            VALUES (?, ?, ?, ?, ?, ?, ?, 0, 0, 0, 0, 0, 'posted', ?)
            """,
            (inv_no, FINANCIAL_YEAR, order_id, cust["id"], inv_date, cust["state"], is_interstate, user["id"]),
        )
        inv_id = cur.lastrowid

        for l in lines:
            taxable_p = l["line_total_paisa"]
            gst_bps = Decimal(l["gst_rate_bps"])
            gst_amount = (Decimal(taxable_p) * gst_bps / Decimal("10000")).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
            if is_interstate:
                igst_p = int(gst_amount)
                cgst_p = 0
                sgst_p = 0
            else:
                cgst_p = int((gst_amount / Decimal("2")).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
                sgst_p = int(gst_amount) - cgst_p
                igst_p = 0
            line_total_p = taxable_p + cgst_p + sgst_p + igst_p

            total_taxable_p += taxable_p
            total_cgst_p += cgst_p
            total_sgst_p += sgst_p
            total_igst_p += igst_p

            conn.execute(
                """
                INSERT INTO invoice_lines
                (invoice_id, item_id, hsn_code, qty_packets, unit_price_paisa, taxable_value_paisa,
                 gst_rate_bps, cgst_paisa, sgst_paisa, igst_paisa, line_total_paisa)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (inv_id, l["item_id"], l["hsn_code"] or "21069099", l["qty_packets"], l["unit_price_paisa"], taxable_p, l["gst_rate_bps"], cgst_p, sgst_p, igst_p, line_total_p),
            )

        grand_total_p = total_taxable_p + total_cgst_p + total_sgst_p + total_igst_p
        conn.execute(
            """
            UPDATE invoices
            SET taxable_value_paisa = ?, cgst_paisa = ?, sgst_paisa = ?, igst_paisa = ?, total_amount_paisa = ?
            WHERE id = ?
            """,
            (total_taxable_p, total_cgst_p, total_sgst_p, total_igst_p, grand_total_p, inv_id),
        )
        conn.execute("UPDATE sales_orders SET status = 'invoiced' WHERE id = ?", (order_id,))
        record_audit_log(conn, user["id"], user["username"], "CREATE_INVOICE", "invoice", inv_id, f"{inv_no} ₹{paisa_to_rupees(grand_total_p)}")

    return {
        "id": inv_id,
        "invoice_no": inv_no,
        "taxable_rupees": paisa_to_rupees(total_taxable_p),
        "cgst_rupees": paisa_to_rupees(total_cgst_p),
        "sgst_rupees": paisa_to_rupees(total_sgst_p),
        "igst_rupees": paisa_to_rupees(total_igst_p),
        "total_amount_rupees": paisa_to_rupees(grand_total_p),
    }


@router.get("/invoices")
def list_invoices(user: dict = Depends(get_current_user)):
    with db_session() as conn:
        rows = conn.execute(
            """
            SELECT inv.*, c.name AS customer_name, c.gstin AS customer_gstin, c.phone AS customer_phone,
                   so.order_no
            FROM invoices inv
            JOIN customers c ON c.id = inv.customer_id
            JOIN sales_orders so ON so.id = inv.order_id
            ORDER BY inv.id DESC
            """
        ).fetchall()
        result = []
        for r in rows:
            d = dict(r)
            d["taxable_rupees"] = paisa_to_rupees(d["taxable_value_paisa"])
            d["cgst_rupees"] = paisa_to_rupees(d["cgst_paisa"])
            d["sgst_rupees"] = paisa_to_rupees(d["sgst_paisa"])
            d["igst_rupees"] = paisa_to_rupees(d["igst_paisa"])
            d["total_amount_rupees"] = paisa_to_rupees(d["total_amount_paisa"])
            d["paid_amount_rupees"] = paisa_to_rupees(d["paid_amount_paisa"])
            d["outstanding_rupees"] = paisa_to_rupees(d["total_amount_paisa"] - d["paid_amount_paisa"]) if d["status"] != "cancelled" else 0.0
            result.append(d)
    return {"invoices": result}


@router.post("/invoices/{invoice_id}/dispatch")
def dispatch_invoice(
    invoice_id: int,
    user: dict = Depends(require_roles("admin", "owner")),
):
    with db_session() as conn:
        inv = conn.execute("SELECT * FROM invoices WHERE id = ?", (invoice_id,)).fetchone()
        if not inv:
            raise HTTPException(status_code=404, detail="Invoice not found")
        if inv["status"] != "posted":
            raise HTTPException(status_code=400, detail=f"Invoice in status '{inv['status']}' cannot be dispatched")

        lines = conn.execute(
            """
            SELECT il.*, i.name AS item_name, i.base_unit
            FROM invoice_lines il
            JOIN items i ON i.id = il.item_id
            WHERE il.invoice_id = ?
            """,
            (invoice_id,),
        ).fetchall()

        for l in lines:
            avail = int(get_item_balance(conn, l["item_id"]))
            if l["qty_packets"] > avail:
                raise HTTPException(status_code=400, detail=f"Insufficient stock to dispatch {l['item_name']}: available {avail}, needed {l['qty_packets']}")

        d_date = date.today().isoformat()
        for l in lines:
            conn.execute(
                """
                INSERT INTO stock_ledger
                (item_id, movement_date, movement_type, qty_delta, unit, unit_cost_paisa, total_cost_paisa,
                 reference_type, reference_id, reference_no, notes, created_by)
                VALUES (?, ?, 'DISPATCH', ?, ?, ?, ?, 'invoice', ?, ?, ?, ?)
                """,
                (
                    l["item_id"], d_date, -float(l["qty_packets"]), l["base_unit"],
                    l["unit_price_paisa"], -l["taxable_value_paisa"],
                    invoice_id, inv["invoice_no"], f"Dispatched against {inv['invoice_no']}", user["id"],
                ),
            )

        conn.execute(
            "UPDATE invoices SET status = 'dispatched', dispatched_at = ?, dispatched_by = ? WHERE id = ?",
            (datetime.now().isoformat(), user["id"], invoice_id),
        )
        conn.execute("UPDATE sales_orders SET status = 'dispatched' WHERE id = ?", (inv["order_id"],))
        record_audit_log(conn, user["id"], user["username"], "DISPATCH_INVOICE", "invoice", invoice_id, inv["invoice_no"])
    return {"invoice_id": invoice_id, "status": "dispatched"}


@router.post("/invoices/{invoice_id}/payments", status_code=status.HTTP_201_CREATED)
def record_payment(
    invoice_id: int,
    payload: PaymentCreate,
    user: dict = Depends(require_roles("admin", "owner")),
):
    p_date = payload.payment_date or date.today().isoformat()
    amt_p = to_paisa(payload.amount_rupees)

    with db_session() as conn:
        inv = conn.execute("SELECT * FROM invoices WHERE id = ?", (invoice_id,)).fetchone()
        if not inv:
            raise HTTPException(status_code=404, detail="Invoice not found")
        if inv["status"] == "cancelled":
            raise HTTPException(status_code=400, detail="Cannot record payment on a cancelled invoice")

        outstanding_p = inv["total_amount_paisa"] - inv["paid_amount_paisa"]
        if amt_p > outstanding_p:
            raise HTTPException(status_code=400, detail=f"Payment ₹{payload.amount_rupees} exceeds outstanding ₹{paisa_to_rupees(outstanding_p)}")

        receipt_no = next_doc_number(conn, "payments", "receipt_no", "RCPT")
        cur = conn.execute(
            """
            INSERT INTO payments (receipt_no, invoice_id, customer_id, payment_date, amount_paisa, payment_mode, reference_no, recorded_by)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (receipt_no, invoice_id, inv["customer_id"], p_date, amt_p, payload.payment_mode, payload.reference_no, user["id"]),
        )
        new_paid = inv["paid_amount_paisa"] + amt_p
        conn.execute("UPDATE invoices SET paid_amount_paisa = ? WHERE id = ?", (new_paid, invoice_id))
        record_audit_log(conn, user["id"], user["username"], "RECORD_PAYMENT", "payment", cur.lastrowid, f"{receipt_no} ₹{payload.amount_rupees} on {inv['invoice_no']}")

    return {
        "receipt_no": receipt_no,
        "paid_amount_rupees": paisa_to_rupees(new_paid),
        "outstanding_rupees": paisa_to_rupees(inv["total_amount_paisa"] - new_paid),
    }


@router.post("/invoices/{invoice_id}/credit-note", status_code=status.HTTP_201_CREATED)
def cancel_invoice_with_credit_note(
    invoice_id: int,
    payload: CreditNoteCreate,
    user: dict = Depends(require_roles("admin", "owner")),
):
    """Audit rule: posted/dispatched invoices are cancelled via Credit Note, never deleted."""
    with db_session() as conn:
        inv = conn.execute("SELECT * FROM invoices WHERE id = ?", (invoice_id,)).fetchone()
        if not inv:
            raise HTTPException(status_code=404, detail="Invoice not found")
        if inv["status"] == "cancelled":
            raise HTTPException(status_code=400, detail="Invoice already cancelled")

        cn_no = next_doc_number(conn, "credit_notes", "credit_note_no", "CN")
        cur = conn.execute(
            """
            INSERT INTO credit_notes (credit_note_no, invoice_id, reason, amount_paisa, created_by)
            VALUES (?, ?, ?, ?, ?)
            """,
            (cn_no, invoice_id, payload.reason, inv["total_amount_paisa"], user["id"]),
        )
        cn_id = cur.lastrowid

        if inv["status"] == "dispatched":
            lines = conn.execute(
                "SELECT il.*, i.base_unit FROM invoice_lines il JOIN items i ON i.id = il.item_id WHERE il.invoice_id = ?",
                (invoice_id,),
            ).fetchall()
            for l in lines:
                conn.execute(
                    """
                    INSERT INTO stock_ledger
                    (item_id, movement_date, movement_type, qty_delta, unit, unit_cost_paisa, total_cost_paisa,
                     reference_type, reference_id, reference_no, notes, created_by)
                    VALUES (?, ?, 'CREDIT_NOTE_RETURN', ?, ?, ?, ?, 'credit_note', ?, ?, ?, ?)
                    """,
                    (
                        l["item_id"], date.today().isoformat(), float(l["qty_packets"]), l["base_unit"],
                        l["unit_price_paisa"], l["taxable_value_paisa"], cn_id, cn_no,
                        f"Reversal of {inv['invoice_no']}", user["id"],
                    ),
                )

        conn.execute("UPDATE invoices SET status = 'cancelled' WHERE id = ?", (invoice_id,))
        conn.execute("UPDATE sales_orders SET status = 'cancelled' WHERE id = ?", (inv["order_id"],))
        record_audit_log(conn, user["id"], user["username"], "CANCEL_INVOICE_CREDIT_NOTE", "credit_note", cn_id, f"{cn_no} for {inv['invoice_no']}: {payload.reason}")

    return {"credit_note_no": cn_no, "invoice_id": invoice_id, "status": "cancelled"}


@router.get("/invoices/{invoice_id}/pdf")
def download_invoice_pdf(invoice_id: int, user: dict = Depends(get_current_user)):
    with db_session() as conn:
        inv = conn.execute(
            """
            SELECT inv.*, c.name AS customer_name, c.gstin AS customer_gstin, c.address AS customer_address,
                   c.state AS customer_state, c.state_code AS customer_state_code
            FROM invoices inv
            JOIN customers c ON c.id = inv.customer_id
            WHERE inv.id = ?
            """,
            (invoice_id,),
        ).fetchone()
        if not inv:
            raise HTTPException(status_code=404, detail="Invoice not found")
        lines = conn.execute(
            """
            SELECT il.*, i.name AS item_name
            FROM invoice_lines il
            JOIN items i ON i.id = il.item_id
            WHERE il.invoice_id = ?
            """,
            (invoice_id,),
        ).fetchall()

    buf = BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=15 * mm, rightMargin=15 * mm, topMargin=15 * mm, bottomMargin=15 * mm)
    styles = getSampleStyleSheet()
    elements = [
        Paragraph(f"<b>TAX INVOICE</b>", styles["Title"]),
        Paragraph(f"<b>{FACTORY_NAME}</b><br/>GSTIN: {FACTORY_GSTIN} | State: {FACTORY_STATE} ({FACTORY_STATE_CODE})<br/>{FACTORY_ADDRESS}<br/>Phone: {FACTORY_PHONE} | {FACTORY_EMAIL}", styles["Normal"]),
        Spacer(1, 8),
        Paragraph(
            f"<b>Invoice No:</b> {inv['invoice_no']} &nbsp;&nbsp; <b>Date:</b> {inv['invoice_date']} &nbsp;&nbsp; <b>Status:</b> {inv['status'].upper()}<br/>"
            f"<b>Bill To:</b> {inv['customer_name']}<br/>"
            f"<b>Customer GSTIN:</b> {inv['customer_gstin'] or 'Unregistered'} | <b>Place of Supply:</b> {inv['place_of_supply']} ({inv['customer_state_code']})<br/>"
            f"<b>Address:</b> {inv['customer_address'] or ''}",
            styles["Normal"],
        ),
        Spacer(1, 10),
    ]

    table_data = [["#", "Item", "HSN", "Qty", "Rate (Rs)", "Taxable (Rs)", "GST %", "CGST", "SGST", "IGST", "Total (Rs)"]]
    for idx, l in enumerate(lines, start=1):
        table_data.append([
            str(idx),
            l["item_name"],
            l["hsn_code"],
            str(l["qty_packets"]),
            f"{paisa_to_rupees(l['unit_price_paisa']):.2f}",
            f"{paisa_to_rupees(l['taxable_value_paisa']):.2f}",
            f"{l['gst_rate_bps']/100:.1f}%",
            f"{paisa_to_rupees(l['cgst_paisa']):.2f}",
            f"{paisa_to_rupees(l['sgst_paisa']):.2f}",
            f"{paisa_to_rupees(l['igst_paisa']):.2f}",
            f"{paisa_to_rupees(l['line_total_paisa']):.2f}",
        ])

    table_data.append([
        "", "TOTAL", "", "", "",
        f"{paisa_to_rupees(inv['taxable_value_paisa']):.2f}", "",
        f"{paisa_to_rupees(inv['cgst_paisa']):.2f}",
        f"{paisa_to_rupees(inv['sgst_paisa']):.2f}",
        f"{paisa_to_rupees(inv['igst_paisa']):.2f}",
        f"{paisa_to_rupees(inv['total_amount_paisa']):.2f}",
    ])

    t = Table(table_data, repeatRows=1)
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1e293b")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 8),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
        ("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#f1f5f9")),
        ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
        ("ALIGN", (3, 1), (-1, -1), "RIGHT"),
    ]))
    elements.append(t)
    elements.append(Spacer(1, 12))
    elements.append(Paragraph(
        f"<b>Paid:</b> Rs. {paisa_to_rupees(inv['paid_amount_paisa']):.2f} &nbsp;&nbsp; "
        f"<b>Outstanding:</b> Rs. {paisa_to_rupees(inv['total_amount_paisa'] - inv['paid_amount_paisa']):.2f}",
        styles["Normal"],
    ))
    doc.build(elements)
    pdf_bytes = buf.getvalue()
    filename = inv["invoice_no"].replace("/", "_") + ".pdf"
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
