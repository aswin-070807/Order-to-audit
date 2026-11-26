from datetime import date
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from app.auth import get_current_user, require_roles
from app.config import VARIANCE_TOLERANCE_PCT
from app.database import db_session
from app.utils import (
    convert_to_base_unit,
    get_item_balance,
    get_weighted_avg_cost_paisa,
    next_doc_number,
    paisa_to_rupees,
    record_audit_log,
    round_qty,
    to_paisa,
)

router = APIRouter(prefix="/api/production", tags=["production"])


class PurchaseLineIn(BaseModel):
    item_id: int
    qty: float = Field(gt=0)
    unit: str
    rate_rupees: float = Field(gt=0)
    batch_no: str | None = None
    expiry_date: str | None = None


class PurchaseCreate(BaseModel):
    supplier_id: int
    purchase_date: str | None = None
    invoice_ref: str | None = None
    notes: str | None = None
    lines: list[PurchaseLineIn]


class RawConsumptionIn(BaseModel):
    item_id: int
    actual_qty: float = Field(ge=0)
    unit: str


class ProductionRunCreate(BaseModel):
    bom_id: int
    run_date: str | None = None
    batches: float = Field(default=1.0, gt=0)
    raw_consumptions: list[RawConsumptionIn]
    actual_good_packets: int = Field(gt=0)
    damaged_pouches: int = Field(default=0, ge=0)
    cartons_used: int = Field(default=0, ge=0)
    labour_cost_rupees: float = Field(default=0.0, ge=0)
    overhead_cost_rupees: float = Field(default=0.0, ge=0)
    batch_no: str | None = None
    expiry_date: str | None = None
    notes: str | None = None


class OverheadUpdate(BaseModel):
    labour_cost_rupees: float = Field(ge=0)
    overhead_cost_rupees: float = Field(ge=0)
    notes: str | None = None


@router.get("/purchases")
def list_purchases(user: dict = Depends(get_current_user)):
    with db_session() as conn:
        rows = conn.execute(
            """
            SELECT p.*, s.name AS supplier_name, u.full_name AS created_by_name
            FROM purchases p
            JOIN suppliers s ON s.id = p.supplier_id
            JOIN users u ON u.id = p.created_by
            ORDER BY p.id DESC
            """
        ).fetchall()
        result = []
        for r in rows:
            pd = dict(r)
            pd["total_amount_rupees"] = paisa_to_rupees(pd["total_amount_paisa"])
            lines = conn.execute(
                """
                SELECT pl.*, i.name AS item_name, i.sku
                FROM purchase_lines pl
                JOIN items i ON i.id = pl.item_id
                WHERE pl.purchase_id = ?
                """,
                (pd["id"],),
            ).fetchall()
            pd["lines"] = [
                {**dict(l), "rate_rupees": paisa_to_rupees(l["rate_paisa"]), "line_total_rupees": paisa_to_rupees(l["line_total_paisa"])}
                for l in lines
            ]
            result.append(pd)
    return {"purchases": result}


@router.post("/purchases", status_code=status.HTTP_201_CREATED)
def create_purchase(
    payload: PurchaseCreate,
    user: dict = Depends(require_roles("production", "admin", "owner")),
):
    if not payload.lines:
        raise HTTPException(status_code=400, detail="At least one purchase line is required")
    p_date = payload.purchase_date or date.today().isoformat()

    with db_session() as conn:
        sup = conn.execute("SELECT id, name FROM suppliers WHERE id = ?", (payload.supplier_id,)).fetchone()
        if not sup:
            raise HTTPException(status_code=404, detail="Supplier not found")

        p_no = next_doc_number(conn, "purchases", "purchase_no", "PUR")
        cur = conn.execute(
            """
            INSERT INTO purchases (purchase_no, supplier_id, purchase_date, invoice_ref, total_amount_paisa, notes, created_by)
            VALUES (?, ?, ?, ?, 0, ?, ?)
            """,
            (p_no, payload.supplier_id, p_date, payload.invoice_ref, payload.notes, user["id"]),
        )
        purchase_id = cur.lastrowid
        total_paisa = 0

        for line in payload.lines:
            item = conn.execute("SELECT * FROM items WHERE id = ?", (line.item_id,)).fetchone()
            if not item:
                raise HTTPException(status_code=404, detail=f"Item {line.item_id} not found")
            qty_base = convert_to_base_unit(line.qty, line.unit, item["base_unit"], item["packets_per_carton"])
            rate_p = to_paisa(line.rate_rupees)
            line_total_p = int(round(qty_base * rate_p))
            total_paisa += line_total_p

            conn.execute(
                """
                INSERT INTO purchase_lines (purchase_id, item_id, qty, unit, rate_paisa, line_total_paisa, batch_no, expiry_date)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (purchase_id, item["id"], qty_base, item["base_unit"], rate_p, line_total_p, line.batch_no, line.expiry_date),
            )
            conn.execute(
                """
                INSERT INTO stock_ledger
                (item_id, movement_date, movement_type, qty_delta, unit, unit_cost_paisa, total_cost_paisa,
                 batch_no, expiry_date, reference_type, reference_id, reference_no, notes, created_by)
                VALUES (?, ?, 'PURCHASE', ?, ?, ?, ?, ?, ?, 'purchase', ?, ?, ?, ?)
                """,
                (
                    item["id"], p_date, qty_base, item["base_unit"], rate_p, line_total_p,
                    line.batch_no or f"BATCH-{p_no}", line.expiry_date,
                    purchase_id, p_no, f"Purchase from {sup['name']}", user["id"],
                ),
            )

        conn.execute("UPDATE purchases SET total_amount_paisa = ? WHERE id = ?", (total_paisa, purchase_id))
        record_audit_log(conn, user["id"], user["username"], "CREATE_PURCHASE", "purchase", purchase_id, f"{p_no} total ₹{paisa_to_rupees(total_paisa)}")

    return {"id": purchase_id, "purchase_no": p_no, "total_amount_rupees": paisa_to_rupees(total_paisa)}


@router.get("/runs")
def list_production_runs(user: dict = Depends(get_current_user)):
    with db_session() as conn:
        runs = conn.execute(
            """
            SELECT pr.*, b.name AS bom_name, i.name AS finished_item_name, i.selling_price_paisa, u.full_name AS created_by_name
            FROM production_runs pr
            JOIN boms b ON b.id = pr.bom_id
            JOIN items i ON i.id = pr.finished_item_id
            JOIN users u ON u.id = pr.created_by
            ORDER BY pr.id DESC
            """
        ).fetchall()
        result = []
        for r in runs:
            rd = dict(r)
            cons = conn.execute(
                """
                SELECT pc.*, it.name AS item_name, it.sku, it.category
                FROM production_consumptions pc
                JOIN items it ON it.id = pc.item_id
                WHERE pc.run_id = ?
                ORDER BY it.category, pc.id
                """,
                (rd["id"],),
            ).fetchall()
            rd["consumptions"] = [
                {**dict(c), "unit_cost_rupees": paisa_to_rupees(c["unit_cost_paisa"]), "total_cost_rupees": paisa_to_rupees(c["total_cost_paisa"])}
                for c in cons
            ]
            rd["labour_cost_rupees"] = paisa_to_rupees(rd["labour_cost_paisa"])
            rd["overhead_cost_rupees"] = paisa_to_rupees(rd["overhead_cost_paisa"])
            rd["material_cost_rupees"] = paisa_to_rupees(rd["material_cost_paisa"])
            rd["total_cost_rupees"] = paisa_to_rupees(rd["total_cost_paisa"])
            rd["cost_per_packet_rupees"] = paisa_to_rupees(rd["cost_per_packet_paisa"])
            rd["selling_price_rupees"] = paisa_to_rupees(rd["selling_price_paisa"])
            rd["margin_per_packet_rupees"] = round(rd["selling_price_rupees"] - rd["cost_per_packet_rupees"], 2)
            result.append(rd)
    return {"runs": result}


@router.post("/runs", status_code=status.HTTP_201_CREATED)
def create_production_run(
    payload: ProductionRunCreate,
    user: dict = Depends(require_roles("production", "admin", "owner")),
):
    r_date = payload.run_date or date.today().isoformat()

    with db_session() as conn:
        bom = conn.execute("SELECT * FROM boms WHERE id = ?", (payload.bom_id,)).fetchone()
        if not bom:
            raise HTTPException(status_code=404, detail="BOM not found")
        finished_item = conn.execute("SELECT * FROM items WHERE id = ?", (bom["finished_item_id"],)).fetchone()
        bom_lines = conn.execute(
            """
            SELECT bl.*, i.name AS item_name, i.base_unit, i.packets_per_carton, i.sku
            FROM bom_lines bl
            JOIN items i ON i.id = bl.item_id
            WHERE bl.bom_id = ?
            """,
            (bom["id"],),
        ).fetchall()

        expected_output = int(round(bom["expected_yield_packets"] * payload.batches))
        yield_var_pct = round(((payload.actual_good_packets - expected_output) / expected_output) * 100.0, 2) if expected_output > 0 else 0.0
        yield_flagged = 1 if abs(yield_var_pct) > VARIANCE_TOLERANCE_PCT else 0

        raw_map = {c.item_id: c for c in payload.raw_consumptions}
        run_no = next_doc_number(conn, "production_runs", "run_no", "RUN")
        batch_no = payload.batch_no or f"FG-{run_no}"

        labour_p = to_paisa(payload.labour_cost_rupees)
        overhead_p = to_paisa(payload.overhead_cost_rupees)

        cur = conn.execute(
            """
            INSERT INTO production_runs
            (run_no, bom_id, finished_item_id, run_date, batches, expected_output_packets, actual_good_packets,
             damaged_pouches, cartons_used, yield_variance_pct, yield_flagged,
             labour_cost_paisa, overhead_cost_paisa, batch_no, expiry_date, notes, created_by)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_no, bom["id"], finished_item["id"], r_date, payload.batches, expected_output,
                payload.actual_good_packets, payload.damaged_pouches, payload.cartons_used,
                yield_var_pct, yield_flagged, labour_p, overhead_p,
                batch_no, payload.expiry_date, payload.notes, user["id"],
            ),
        )
        run_id = cur.lastrowid
        material_cost_paisa = 0

        for bl in bom_lines:
            planned_qty = round_qty(bl["standard_qty"] * payload.batches)
            if bl["line_type"] == "raw_material":
                if bl["item_id"] in raw_map:
                    rc = raw_map[bl["item_id"]]
                    actual_qty = convert_to_base_unit(rc.actual_qty, rc.unit, bl["base_unit"], bl["packets_per_carton"])
                else:
                    actual_qty = planned_qty
            elif "POUCH" in bl["sku"]:
                actual_qty = float(payload.actual_good_packets + payload.damaged_pouches)
            elif "CARTON" in bl["sku"]:
                actual_qty = float(payload.cartons_used)
            else:
                actual_qty = planned_qty

            avail = get_item_balance(conn, bl["item_id"])
            if actual_qty > avail + 1e-6:
                raise HTTPException(
                    status_code=400,
                    detail=f"Insufficient stock for {bl['item_name']}: available {avail} {bl['base_unit']}, required {actual_qty}",
                )

            var_pct = round(((actual_qty - planned_qty) / planned_qty) * 100.0, 2) if planned_qty > 0 else 0.0
            is_flagged = 1 if abs(var_pct) > VARIANCE_TOLERANCE_PCT else 0

            wac_p = get_weighted_avg_cost_paisa(conn, bl["item_id"])
            line_cost_p = int(round(actual_qty * wac_p))
            material_cost_paisa += line_cost_p

            conn.execute(
                """
                INSERT INTO production_consumptions
                (run_id, item_id, planned_qty, actual_qty, unit, variance_pct, is_flagged, unit_cost_paisa, total_cost_paisa)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (run_id, bl["item_id"], planned_qty, actual_qty, bl["base_unit"], var_pct, is_flagged, wac_p, line_cost_p),
            )

            conn.execute(
                """
                INSERT INTO stock_ledger
                (item_id, movement_date, movement_type, qty_delta, unit, unit_cost_paisa, total_cost_paisa,
                 batch_no, reference_type, reference_id, reference_no, notes, created_by)
                VALUES (?, ?, 'PRODUCTION_ISSUE', ?, ?, ?, ?, ?, 'production_run', ?, ?, ?, ?)
                """,
                (
                    bl["item_id"], r_date, -actual_qty, bl["base_unit"], wac_p, -line_cost_p,
                    batch_no, run_id, run_no, f"Issued to {run_no}", user["id"],
                ),
            )

        total_cost_p = material_cost_paisa + labour_p + overhead_p
        cost_per_pkt_p = int(round(total_cost_p / payload.actual_good_packets))

        conn.execute(
            """
            UPDATE production_runs
            SET material_cost_paisa = ?, total_cost_paisa = ?, cost_per_packet_paisa = ?
            WHERE id = ?
            """,
            (material_cost_paisa, total_cost_p, cost_per_pkt_p, run_id),
        )

        # Add finished goods output to stock_ledger
        conn.execute(
            """
            INSERT INTO stock_ledger
            (item_id, movement_date, movement_type, qty_delta, unit, unit_cost_paisa, total_cost_paisa,
             batch_no, expiry_date, reference_type, reference_id, reference_no, notes, created_by)
            VALUES (?, ?, 'PRODUCTION_OUTPUT', ?, ?, ?, ?, ?, ?, 'production_run', ?, ?, ?, ?)
            """,
            (
                finished_item["id"], r_date, float(payload.actual_good_packets), finished_item["base_unit"],
                cost_per_pkt_p, total_cost_p, batch_no, payload.expiry_date or "2027-02-26",
                run_id, run_no, f"Output from {run_no}", user["id"],
            ),
        )

        record_audit_log(
            conn, user["id"], user["username"], "CREATE_PRODUCTION_RUN", "production_run", run_id,
            f"{run_no}: {payload.actual_good_packets} pkts (yield var {yield_var_pct}%)",
        )

    return {
        "id": run_id,
        "run_no": run_no,
        "expected_output_packets": expected_output,
        "actual_good_packets": payload.actual_good_packets,
        "yield_variance_pct": yield_var_pct,
        "yield_flagged": bool(yield_flagged),
        "material_cost_rupees": paisa_to_rupees(material_cost_paisa),
        "total_cost_rupees": paisa_to_rupees(total_cost_p),
        "cost_per_packet_rupees": paisa_to_rupees(cost_per_pkt_p),
    }


@router.patch("/runs/{run_id}/overheads")
def update_run_overheads(
    run_id: int,
    payload: OverheadUpdate,
    user: dict = Depends(require_roles("production", "admin", "owner")),
):
    with db_session() as conn:
        run = conn.execute("SELECT * FROM production_runs WHERE id = ?", (run_id,)).fetchone()
        if not run:
            raise HTTPException(status_code=404, detail="Production run not found")
        labour_p = to_paisa(payload.labour_cost_rupees)
        overhead_p = to_paisa(payload.overhead_cost_rupees)
        total_p = run["material_cost_paisa"] + labour_p + overhead_p
        cpp_p = int(round(total_p / run["actual_good_packets"]))

        conn.execute(
            """
            UPDATE production_runs
            SET labour_cost_paisa = ?, overhead_cost_paisa = ?, total_cost_paisa = ?, cost_per_packet_paisa = ?,
                notes = COALESCE(?, notes)
            WHERE id = ?
            """,
            (labour_p, overhead_p, total_p, cpp_p, payload.notes, run_id),
        )
        conn.execute(
            """
            UPDATE stock_ledger
            SET unit_cost_paisa = ?, total_cost_paisa = ?
            WHERE reference_type = 'production_run' AND reference_id = ? AND movement_type = 'PRODUCTION_OUTPUT'
            """,
            (cpp_p, total_p, run_id),
        )
        record_audit_log(
            conn, user["id"], user["username"], "UPDATE_RUN_OVERHEADS", "production_run", run_id,
            f"Labour ₹{payload.labour_cost_rupees}, Overhead ₹{payload.overhead_cost_rupees} -> ₹{paisa_to_rupees(cpp_p)}/pkt",
        )
    return {
        "run_id": run_id,
        "total_cost_rupees": paisa_to_rupees(total_p),
        "cost_per_packet_rupees": paisa_to_rupees(cpp_p),
    }


@router.get("/plan-from-orders")
def production_plan_from_orders(user: dict = Depends(get_current_user)):
    """Stretch goal: Suggest batches needed to fulfill pending (submitted/approved) orders."""
    with db_session() as conn:
        rows = conn.execute(
            """
            SELECT i.id AS item_id, i.name, i.sku,
                   COALESCE(SUM(sol.qty_packets), 0) AS pending_qty,
                   COALESCE((SELECT SUM(qty_delta) FROM stock_ledger WHERE item_id = i.id), 0) AS current_stock,
                   b.expected_yield_packets
            FROM items i
            LEFT JOIN sales_order_lines sol ON sol.item_id = i.id
            LEFT JOIN sales_orders so ON so.id = sol.order_id AND so.status IN ('submitted', 'approved')
            LEFT JOIN boms b ON b.finished_item_id = i.id AND b.is_active = 1
            WHERE i.category = 'finished_good'
            GROUP BY i.id
            """
        ).fetchall()
        plans = []
        for r in rows:
            pending = int(r["pending_qty"] or 0)
            stock = int(r["current_stock"] or 0)
            shortage = max(0, pending - stock)
            yield_pkt = r["expected_yield_packets"] or 200
            batches_needed = (shortage + yield_pkt - 1) // yield_pkt if shortage > 0 else 0
            plans.append({
                "item_id": r["item_id"],
                "item_name": r["name"],
                "pending_order_packets": pending,
                "current_stock_packets": stock,
                "shortage_packets": shortage,
                "recommended_batches": batches_needed,
            })
    return {"plan": plans}
