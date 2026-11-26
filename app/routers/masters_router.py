from fastapi import APIRouter, Depends
from app.auth import get_current_user
from app.database import db_session
from app.utils import get_weighted_avg_cost_paisa, paisa_to_rupees, round_qty

router = APIRouter(prefix="/api/masters", tags=["masters"])


@router.get("/items")
def list_items(category: str | None = None, user: dict = Depends(get_current_user)):
    with db_session() as conn:
        query = """
            SELECT i.*, COALESCE(SUM(sl.qty_delta), 0) AS current_stock
            FROM items i
            LEFT JOIN stock_ledger sl ON sl.item_id = i.id
            WHERE i.is_active = 1
        """
        params = []
        if category:
            query += " AND i.category = ?"
            params.append(category)
        query += " GROUP BY i.id ORDER BY i.category, i.id"
        rows = conn.execute(query, params).fetchall()

        result = []
        for r in rows:
            d = dict(r)
            wac_p = get_weighted_avg_cost_paisa(conn, d["id"])
            d["current_stock"] = round_qty(d["current_stock"])
            d["selling_price_rupees"] = paisa_to_rupees(d["selling_price_paisa"])
            d["wac_cost_paisa"] = wac_p
            d["wac_cost_rupees"] = paisa_to_rupees(wac_p)
            d["low_stock"] = d["current_stock"] <= d["reorder_level"]
            result.append(d)
    return {"items": result}


@router.get("/customers")
def list_customers(user: dict = Depends(get_current_user)):
    with db_session() as conn:
        rows = conn.execute(
            """
            SELECT c.*,
                   COALESCE(SUM(CASE WHEN inv.status != 'cancelled' THEN inv.total_amount_paisa - inv.paid_amount_paisa ELSE 0 END), 0) AS outstanding_paisa
            FROM customers c
            LEFT JOIN invoices inv ON inv.customer_id = c.id
            GROUP BY c.id
            ORDER BY c.id
            """
        ).fetchall()
        result = []
        for r in rows:
            d = dict(r)
            d["outstanding_rupees"] = paisa_to_rupees(d["outstanding_paisa"])
            result.append(d)
    return {"customers": result}


@router.get("/suppliers")
def list_suppliers(user: dict = Depends(get_current_user)):
    with db_session() as conn:
        rows = conn.execute("SELECT * FROM suppliers ORDER BY id").fetchall()
    return {"suppliers": [dict(r) for r in rows]}


@router.get("/boms")
def list_boms(user: dict = Depends(get_current_user)):
    with db_session() as conn:
        boms = conn.execute(
            """
            SELECT b.*, i.name AS finished_item_name, i.sku AS finished_item_sku, i.selling_price_paisa
            FROM boms b
            JOIN items i ON i.id = b.finished_item_id
            WHERE b.is_active = 1
            ORDER BY b.id
            """
        ).fetchall()
        result = []
        for b in boms:
            bd = dict(b)
            lines = conn.execute(
                """
                SELECT bl.*, it.name AS item_name, it.sku AS item_sku, it.base_unit,
                       COALESCE((SELECT SUM(qty_delta) FROM stock_ledger WHERE item_id = it.id), 0) AS current_stock
                FROM bom_lines bl
                JOIN items it ON it.id = bl.item_id
                WHERE bl.bom_id = ?
                ORDER BY bl.line_type, bl.id
                """,
                (bd["id"],),
            ).fetchall()
            bd["lines"] = [dict(l) for l in lines]
            bd["selling_price_rupees"] = paisa_to_rupees(bd["selling_price_paisa"])
            result.append(bd)
    return {"boms": result}
