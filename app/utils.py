import sqlite3
from decimal import Decimal, ROUND_HALF_UP


def to_paisa(rupees: float | int | str | Decimal) -> int:
    d = Decimal(str(rupees)) * Decimal("100")
    return int(d.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def paisa_to_rupees(paisa: int) -> float:
    return float((Decimal(paisa) / Decimal("100")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def round_qty(val: float | Decimal, places: int = 3) -> float:
    q = Decimal("1").scaleb(-places)
    return float(Decimal(str(val)).quantize(q, rounding=ROUND_HALF_UP))


def convert_to_base_unit(qty: float, from_unit: str, base_unit: str, packets_per_carton: int = 20) -> float:
    """Convert quantities across kg/g, litre/ml, and carton/packet."""
    f = from_unit.strip().lower()
    b = base_unit.strip().lower()
    if f == b:
        return round_qty(qty)
    if f in ("g", "gram", "grams") and b == "kg":
        return round_qty(Decimal(str(qty)) / Decimal("1000"))
    if f == "kg" and b in ("g", "gram", "grams"):
        return round_qty(Decimal(str(qty)) * Decimal("1000"))
    if f in ("ml", "millilitre") and b in ("l", "litre", "litres"):
        return round_qty(Decimal(str(qty)) / Decimal("1000"))
    if f in ("l", "litre", "litres") and b in ("ml", "millilitre"):
        return round_qty(Decimal(str(qty)) * Decimal("1000"))
    if f in ("carton", "cartons") and b in ("packet", "packets"):
        return round_qty(Decimal(str(qty)) * Decimal(str(packets_per_carton)))
    if f in ("packet", "packets") and b in ("carton", "cartons"):
        return round_qty(Decimal(str(qty)) / Decimal(str(packets_per_carton)))
    raise ValueError(f"Unsupported unit conversion: {from_unit} -> {base_unit}")


def get_item_balance(conn: sqlite3.Connection, item_id: int) -> float:
    row = conn.execute(
        "SELECT COALESCE(SUM(qty_delta), 0) AS bal FROM stock_ledger WHERE item_id = ?",
        (item_id,),
    ).fetchone()
    return round_qty(row["bal"] if row else 0.0)


def get_weighted_avg_cost_paisa(conn: sqlite3.Connection, item_id: int) -> int:
    """
    Compute Weighted Average Cost (WAC) per base unit from positive inward movements
    (OPENING, PURCHASE, PRODUCTION_OUTPUT).
    """
    row = conn.execute(
        """
        SELECT
            COALESCE(SUM(CASE WHEN qty_delta > 0 THEN qty_delta ELSE 0 END), 0) AS total_in_qty,
            COALESCE(SUM(CASE WHEN qty_delta > 0 THEN total_cost_paisa ELSE 0 END), 0) AS total_in_cost
        FROM stock_ledger
        WHERE item_id = ?
          AND movement_type IN ('OPENING', 'PURCHASE', 'PRODUCTION_OUTPUT')
        """,
        (item_id,),
    ).fetchone()
    total_qty = Decimal(str(row["total_in_qty"] or 0))
    total_cost = Decimal(str(row["total_in_cost"] or 0))
    if total_qty <= 0:
        return 0
    return int((total_cost / total_qty).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def record_audit_log(
    conn: sqlite3.Connection,
    user_id: int | None,
    username: str,
    action: str,
    entity_type: str,
    entity_id: int | None = None,
    details: str | None = None,
):
    conn.execute(
        """
        INSERT INTO audit_logs (user_id, username, action, entity_type, entity_id, details)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (user_id, username, action, entity_type, entity_id, details),
    )


def next_doc_number(conn: sqlite3.Connection, table: str, col: str, prefix: str) -> str:
    row = conn.execute(f"SELECT COUNT(*) AS cnt FROM {table}").fetchone()
    seq = (row["cnt"] if row else 0) + 1
    return f"{prefix}-{seq:04d}"
