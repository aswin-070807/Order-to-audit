from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from app.routers import auth_router, masters_router, production_router, reports_router, sales_router
from app.seed import seed_database


@asynccontextmanager
async def lifespan(app: FastAPI):
    seed_database(reset=False)
    yield


app = FastAPI(
    title="Cauvery Crunch — Order-to-Audit System",
    description="End-to-end Order, Production BOM, Stock Ledger, GST Billing & Monthly Audit prototype.",
    version="1.0.0",
    lifespan=lifespan,
)

app.include_router(auth_router.router)
app.include_router(masters_router.router)
app.include_router(production_router.router)
app.include_router(sales_router.router)
app.include_router(reports_router.router)

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/")
def serve_index():
    return FileResponse(str(STATIC_DIR / "index.html"))


@app.get("/health")
def health():
    return {"status": "ok"}
