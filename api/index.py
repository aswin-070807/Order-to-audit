from app.main import app
from app.seed import seed_database

# Ensure SQLite schema and Section 5 demo data are initialized on serverless cold starts.
seed_database(reset=False)
