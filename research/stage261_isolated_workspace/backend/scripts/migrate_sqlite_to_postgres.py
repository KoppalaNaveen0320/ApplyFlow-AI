"""Safe, idempotent SQLite -> PostgreSQL migration & verification utility for ApplyFlow AI.

Usage (from backend/ directory):
    python scripts/migrate_sqlite_to_postgres.py --sqlite applyflow.db
"""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine.url import make_url
from sqlalchemy import MetaData


BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from config import settings  # noqa: E402


MIGRATION_TABLE_ORDER = [
    "users",
    "profiles",
    "documents",
    "educations",
    "experiences",
    "skills",
    "projects",
    "certifications",
    "languages",
    "links",
    "jobs",
    "applications",
    "application_events",
]


def _parse_datetime(val):
    if val is None or isinstance(val, datetime):
        return val
    s = str(val).strip()
    if not s:
        return None
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    dt = datetime.fromisoformat(s)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _parse_json(val):
    if val is None or isinstance(val, (dict, list)):
        return val
    if isinstance(val, str):
        s = val.strip()
        return json.loads(s) if s else None
    return val


def _coerce_value(col_type_str: str, val):
    if val is None:
        return None
    upper = col_type_str.upper()
    if "BOOL" in upper:
        return bool(val)
    if "JSON" in upper:
        return _parse_json(val)
    if "DATETIME" in upper or "TIMESTAMP" in upper:
        return _parse_datetime(val)
    return val


def ensure_postgres_database(pg_url_str: str) -> None:
    url = make_url(pg_url_str)
    if not url.drivername.startswith("postgresql"):
        raise ValueError(f"DATABASE_URL must target PostgreSQL, got driver '{url.drivername}'")

    # Try connecting directly first
    test_engine = create_engine(pg_url_str, pool_pre_ping=True)
    try:
        with test_engine.connect() as conn:
            ver = conn.execute(text("SELECT version()")).scalar()
            print(f"Connected to PostgreSQL database '{url.database}': {ver}")
            return
    except Exception as first_err:
        # If target DB does not exist yet, attempt creation via 'postgres' maintenance DB
        if url.database and "does not exist" in str(first_err).lower():
            admin_url = url.set(database="postgres")
            admin_engine = create_engine(admin_url, isolation_level="AUTOCOMMIT", pool_pre_ping=True)
            with admin_engine.connect() as conn:
                exists = conn.execute(
                    text("SELECT 1 FROM pg_database WHERE datname = :name"),
                    {"name": url.database},
                ).scalar()
                if not exists:
                    safe_db = url.database.replace('"', "")
                    conn.execute(text(f'CREATE DATABASE "{safe_db}"'))
                    print(f"Created PostgreSQL database '{safe_db}'.")
            admin_engine.dispose()
        else:
            raise
    finally:
        test_engine.dispose()


def run_alembic_upgrade(pg_url_str: str) -> None:
    env = os.environ.copy()
    env["DATABASE_URL"] = pg_url_str
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=str(BACKEND_DIR),
        env=env,
        check=True,
    )


def migrate_data(sqlite_path: Path, pg_url_str: str) -> dict[str, tuple[int, int]]:
    if not sqlite_path.is_file():
        raise FileNotFoundError(f"SQLite source database not found: {sqlite_path}")

    sqlite_conn = sqlite3.connect(str(sqlite_path))
    sqlite_conn.row_factory = sqlite3.Row

    pg_engine = create_engine(pg_url_str, pool_pre_ping=True)
    metadata = MetaData()
    metadata.reflect(bind=pg_engine)

    results: dict[str, tuple[int, int]] = {}
    try:
        with pg_engine.begin() as pg_conn:
            for table_name in MIGRATION_TABLE_ORDER:
                if table_name not in metadata.tables:
                    raise RuntimeError(f"Expected table '{table_name}' missing in PostgreSQL schema after Alembic upgrade.")

                pg_table = metadata.tables[table_name]
                col_types = {c.name: str(c.type) for c in pg_table.columns}

                rows = sqlite_conn.execute(f'SELECT * FROM "{table_name}" ORDER BY id ASC').fetchall()
                payloads = []
                for row in rows:
                    item = {}
                    for col_name in row.keys():
                        if col_name in col_types:
                            item[col_name] = _coerce_value(col_types[col_name], row[col_name])
                    payloads.append(item)

                if payloads:
                    stmt = pg_insert(pg_table).values(payloads).on_conflict_do_nothing(index_elements=["id"])
                    pg_conn.execute(stmt)

                # Reset PostgreSQL sequence cleanly to max(id)
                pg_conn.execute(
                    text(
                        f"SELECT setval(pg_get_serial_sequence('{table_name}', 'id'), "
                        f"COALESCE((SELECT MAX(id) FROM {table_name}), 1), "
                        f"(SELECT MAX(id) IS NOT NULL FROM {table_name}))"
                    )
                )

                pg_count = pg_conn.execute(text(f"SELECT COUNT(*) FROM {table_name}")).scalar()
                results[table_name] = (len(rows), int(pg_count))
                print(f"Migrated {table_name:20s}: SQLite={len(rows):4d} | PostgreSQL={pg_count:4d}")

        # Verify Alembic version matches
        src_rev = sqlite_conn.execute("SELECT version_num FROM alembic_version").fetchone()[0]
        with pg_engine.connect() as pg_conn:
            dst_rev = pg_conn.execute(text("SELECT version_num FROM alembic_version")).scalar()
        print(f"Alembic revision: SQLite={src_rev} | PostgreSQL={dst_rev}")
    finally:
        sqlite_conn.close()
        pg_engine.dispose()

    return results


def main() -> int:
    parser = argparse.ArgumentParser(description="Migrate ApplyFlow AI SQLite DB to PostgreSQL")
    parser.add_argument("--sqlite", default=str(BACKEND_DIR / "applyflow.db"), help="Path to source SQLite DB")
    args = parser.parse_args()

    pg_url = os.getenv("DATABASE_URL") or settings.DATABASE_URL
    ensure_postgres_database(pg_url)
    run_alembic_upgrade(pg_url)
    counts = migrate_data(Path(args.sqlite).resolve(), pg_url)
    mismatches = {k: v for k, v in counts.items() if v[0] != v[1]}
    if mismatches:
        print(f"WARNING: Row count differences detected: {mismatches}", file=sys.stderr)
        return 1
    print("Migration completed and verified with 100% row-count parity.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
