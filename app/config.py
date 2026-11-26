import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
_DEFAULT_DB = "/tmp/order_to_audit.db" if os.environ.get("VERCEL") else str(BASE_DIR / "data" / "order_to_audit.db")
DB_PATH = os.environ.get("ORDER_TO_AUDIT_DB", _DEFAULT_DB)
SECRET_KEY = os.environ.get("SECRET_KEY", "nit-trichy-cdi-order-to-audit-secret-2026")

# Factory Identity (Tamil Nadu)
FACTORY_NAME = "Cauvery Crunch Foods Pvt. Ltd."
FACTORY_GSTIN = "33AABCC1234D1Z5"
FACTORY_STATE = "Tamil Nadu"
FACTORY_STATE_CODE = "33"
FACTORY_ADDRESS = "Plot 14, SIDCO Industrial Estate, Thuvakudi, Tiruchirappalli, Tamil Nadu 620015"
FACTORY_PHONE = "+91 431 250 1234"
FACTORY_EMAIL = "accounts@cauverycrunch.in"

# Business Rules
VARIANCE_TOLERANCE_PCT = 3.0  # Flag consumption or yield variance beyond +/- 3%
FINANCIAL_YEAR = "2026-27"
