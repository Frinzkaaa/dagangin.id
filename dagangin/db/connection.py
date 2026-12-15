"""Koneksi PostgreSQL (psycopg 3), reuse koneksi pooled, & migrasi ringan."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
import os
from pathlib import Path
import threading
from typing import Iterator
from urllib.parse import urlparse

from dotenv import load_dotenv
import psycopg
from psycopg.rows import dict_row

from dagangin.config import BASE_DIR, SCHEMA_PATH

load_dotenv(BASE_DIR / ".env")

INVOICE_LOCK_KEY = 742001
SCHEMA_VERSION = "2"

ALL_PERMISSIONS: tuple[str, ...] = (
    "kasir",
    "pesanan",
    "pelanggan",
    "produk",
    "laporan",
    "reports",
    "karyawan",
    "settings",
)

ROLE_DEFAULT_PERMISSIONS: dict[str, tuple[str, ...]] = {
    "admin": ALL_PERMISSIONS,
    "manager": ("kasir", "pesanan", "pelanggan", "produk", "laporan", "reports"),
    "kasir": ("kasir", "pesanan", "pelanggan"),
}

ALL_PAYMENT_METHODS: tuple[str, ...] = ("Tunai", "QRIS", "Debit", "Midtrans")


def default_settings() -> dict[str, str]:
    return {
        "store_name": os.getenv("STORE_NAME", "DAGANGIN F&B POS"),
        "store_address": os.getenv("STORE_ADDRESS", "Jl. Contoh UMKM No. 10, Indonesia"),
        "store_phone": os.getenv("STORE_PHONE", "0812-0000-0000"),
        "store_tagline": "",
        "tax_enabled": "1",
        "tax_percent": "10",
        "enabled_payments": "Tunai,QRIS,Debit,Midtrans",
        "receipt_footer": "Terima kasih telah berbelanja!",
        "receipt_show_cashier": "1",
        "receipt_show_customer": "1",
        "low_stock_threshold": "10",
        "default_lang": "id",
    }


def normalize_settings(raw: dict[str, str] | None = None) -> dict:
    merged = default_settings()
    if raw:
        for k, v in raw.items():
            if k in merged and v is not None:
                merged[k] = str(v)

    tax_enabled = merged["tax_enabled"] == "1"
    try:
        tax_pct = max(0, min(50, int(round(float(merged["tax_percent"])))))
    except ValueError:
        tax_pct = 10
    try:
        low_stock = max(1, min(500, int(merged["low_stock_threshold"])))
    except ValueError:
        low_stock = 10

    payments = [
        p.strip()
        for p in merged["enabled_payments"].split(",")
        if p.strip() in ALL_PAYMENT_METHODS
    ] or ["Tunai"]

    default_lang = merged["default_lang"] if merged["default_lang"] in ("id", "en") else "id"
    return {
        "store_name": merged["store_name"].strip() or "DAGANGIN F&B POS",
        "store_address": merged["store_address"].strip(),
        "store_phone": merged["store_phone"].strip(),
        "store_tagline": merged["store_tagline"].strip(),
        "tax_enabled": tax_enabled,
        "tax_percent": tax_pct,
        "tax_rate": (tax_pct / 100.0) if tax_enabled else 0.0,
        "enabled_payments": payments,
        "receipt_footer": merged["receipt_footer"].strip(),
        "receipt_show_cashier": merged["receipt_show_cashier"] == "1",
        "receipt_show_customer": merged["receipt_show_customer"] == "1",
        "low_stock_threshold": low_stock,
        "default_lang": default_lang,
    }


def parse_permissions(raw: str | list[str] | None, role: str = "kasir") -> list[str]:
    if isinstance(raw, list):
        chosen = [p for p in raw if p in ALL_PERMISSIONS]
    elif isinstance(raw, str) and raw.strip():
        chosen = [p.strip() for p in raw.split(",") if p.strip() in ALL_PERMISSIONS]
    else:
        chosen = list(ROLE_DEFAULT_PERMISSIONS.get(role, ROLE_DEFAULT_PERMISSIONS["kasir"]))
    return [p for p in ALL_PERMISSIONS if p in chosen] or ["kasir"]


def _env_url(name: str) -> str:
    # Toleran terhadap nilai yang ditempel dengan tanda kutip atau baris tambahan dari .env.
    raw = os.getenv(name, "").strip()
    if not raw:
        return ""
    return raw.split()[0].strip("\"'")


@dataclass(frozen=True)
class DBConfig:
    database_url: str = field(default_factory=lambda: _env_url("DATABASE_URL"))
    database_url_unpooled: str = field(default_factory=lambda: _env_url("DATABASE_URL_UNPOOLED"))
    host: str = field(default_factory=lambda: os.getenv("DB_HOST", "localhost"))
    port: int = field(default_factory=lambda: int(os.getenv("DB_PORT", "5432")))
    dbname: str = field(default_factory=lambda: os.getenv("DB_NAME", "dagangin"))
    user: str = field(default_factory=lambda: os.getenv("DB_USER", "dagangin"))
    password: str = field(default_factory=lambda: os.getenv("DB_PASSWORD", "dagangin_pass"))

    @property
    def is_pooled_url(self) -> bool:
        return bool(self.database_url) and "-pooler" in self.database_url

    def conninfo(self, direct: bool = False) -> str:
        url = (
            (self.database_url_unpooled or self.database_url)
            if direct
            else (self.database_url or self.database_url_unpooled)
        )
        if url:
            return url
        return (
            f"host={self.host} port={self.port} dbname={self.dbname} "
            f"user={self.user} password={self.password} connect_timeout=10"
        )

    def display_target(self) -> str:
        url = self.database_url or self.database_url_unpooled
        if url:
            parsed = urlparse(url)
            host = parsed.hostname or "postgres"
            port = parsed.port or 5432
            dbname = (parsed.path or "").lstrip("/") or "neondb"
            return f"{host}:{port}/{dbname}"
        return f"{self.host}:{self.port}/{self.dbname}"


class DatabaseError(Exception):
    """Error ramah pengguna dari lapisan database."""


class ConnectionBase:
    """Kelola koneksi persistent per thread (bebas handshake TLS berulang) & migrasi schema."""

    def __init__(self, config: DBConfig | None = None) -> None:
        self.config = config or DBConfig()
        self._local = threading.local()
        self._schema_ready = False

    def _open_connection(self, direct: bool = False) -> psycopg.Connection:
        connect_kwargs: dict = {
            "row_factory": dict_row,
            "connect_timeout": 10,
            "autocommit": True,
        }
        # Neon PgBouncer transaction pooling mewajibkan server-side prepared statements dimatikan.
        if not direct and self.config.is_pooled_url:
            connect_kwargs["prepare_threshold"] = None
        return psycopg.connect(self.config.conninfo(direct=direct), **connect_kwargs)

    def _get_pooled_connection(self) -> psycopg.Connection:
        conn: psycopg.Connection | None = getattr(self._local, "conn", None)
        if conn is not None and not conn.closed and not conn.broken:
            return conn
        self._reset_pooled_connection()
        conn = self._open_connection(direct=False)
        self._local.conn = conn
        return conn

    def _reset_pooled_connection(self) -> None:
        conn: psycopg.Connection | None = getattr(self._local, "conn", None)
        self._local.conn = None
        if conn is not None and not conn.closed:
            try:
                conn.close()
            except Exception:
                pass

    def close(self) -> None:
        self._reset_pooled_connection()

    @contextmanager
    def _cursor(self, transactional: bool = False, direct: bool = False) -> Iterator[psycopg.Cursor]:
        if direct:
            conn = self._open_connection(direct=True)
            try:
                if transactional:
                    with conn.transaction():
                        with conn.cursor() as cur:
                            yield cur
                else:
                    with conn.cursor() as cur:
                        yield cur
            finally:
                conn.close()
            return

        conn = self._get_pooled_connection()
        try:
            if transactional:
                with conn.transaction():
                    with conn.cursor() as cur:
                        yield cur
            else:
                with conn.cursor() as cur:
                    yield cur
        except (psycopg.OperationalError, psycopg.InterfaceError):
            self._reset_pooled_connection()
            raise

    def test_connection(self) -> tuple[bool, str]:
        try:
            with self._cursor() as cur:
                cur.execute("SELECT 1")
                cur.fetchone()
            return True, f"Terhubung ({self.config.display_target()})"
        except Exception as exc:
            self._reset_pooled_connection()
            return False, f"Gagal terhubung ke PostgreSQL: {exc}"

    def init_schema(self, schema_path: Path | str | None = None) -> None:
        sql = (Path(schema_path) if schema_path else SCHEMA_PATH).read_text(encoding="utf-8")
        with self._cursor(transactional=True, direct=True) as cur:
            cur.execute(sql)

    def ensure_migrations(self) -> None:
        """Jalankan schema awal & migrasi hanya bila versi schema belum mutakhir."""
        if self._schema_ready:
            return

        # Cek cepat 1 query via koneksi pooled: jika schema_version sudah sesuai, langsung lewati 20+ DDL.
        try:
            with self._cursor() as cur:
                cur.execute("SELECT value FROM store_settings WHERE key = 'schema_version'")
                row = cur.fetchone()
                if row and str(row["value"]) == SCHEMA_VERSION:
                    self._schema_ready = True
                    return
        except Exception:
            self._reset_pooled_connection()

        with self._cursor(direct=True) as cur:
            cur.execute("SELECT to_regclass('public.users') AS tbl")
            has_users = bool((cur.fetchone() or {}).get("tbl"))
        if not has_users:
            self.init_schema()

        with self._cursor(transactional=True, direct=True) as cur:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS store_settings (
                    key VARCHAR(64) PRIMARY KEY,
                    value TEXT NOT NULL DEFAULT '',
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                )
                """
            )
            cur.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS permissions TEXT NOT NULL DEFAULT ''")
            cur.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS is_active BOOLEAN NOT NULL DEFAULT TRUE")
            cur.execute("ALTER TABLE users DROP CONSTRAINT IF EXISTS users_role_check")
            cur.execute("ALTER TABLE users ADD CONSTRAINT users_role_check CHECK (role IN ('kasir', 'manager', 'admin'))")
            for role, perms in ROLE_DEFAULT_PERMISSIONS.items():
                cur.execute(
                    "UPDATE users SET permissions = %s WHERE role = %s AND permissions = ''",
                    (",".join(perms), role),
                )
            cur.execute("ALTER TABLE products ADD COLUMN IF NOT EXISTS image_path TEXT NOT NULL DEFAULT ''")
            cur.execute("ALTER TABLE products ALTER COLUMN image_path TYPE TEXT")
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS customers (
                    id SERIAL PRIMARY KEY,
                    name VARCHAR(120) NOT NULL,
                    phone VARCHAR(30) UNIQUE NOT NULL,
                    total_spent NUMERIC(12, 2) NOT NULL DEFAULT 0 CHECK (total_spent >= 0),
                    rewards_claimed INTEGER NOT NULL DEFAULT 0 CHECK (rewards_claimed >= 0),
                    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                )
                """
            )
            cur.execute(
                "ALTER TABLE transactions ADD COLUMN IF NOT EXISTS customer_id INTEGER REFERENCES customers(id) ON DELETE SET NULL"
            )
            cur.execute("ALTER TABLE transactions ADD COLUMN IF NOT EXISTS customer_name VARCHAR(120) NOT NULL DEFAULT ''")
            cur.execute("ALTER TABLE transactions ADD COLUMN IF NOT EXISTS table_number VARCHAR(20) NOT NULL DEFAULT ''")
            cur.execute("ALTER TABLE transactions ADD COLUMN IF NOT EXISTS order_type VARCHAR(30) NOT NULL DEFAULT 'Dine In'")
            cur.execute("ALTER TABLE transactions ADD COLUMN IF NOT EXISTS payment_method VARCHAR(30) NOT NULL DEFAULT 'Tunai'")
            cur.execute("ALTER TABLE transactions ADD COLUMN IF NOT EXISTS note TEXT NOT NULL DEFAULT ''")
            cur.execute("ALTER TABLE transactions ADD COLUMN IF NOT EXISTS status VARCHAR(20) NOT NULL DEFAULT 'completed'")
            cur.execute("ALTER TABLE transactions ALTER COLUMN status SET DEFAULT 'in_progress'")

            # Indeks performa untuk halaman Kasir, Pesanan, & Laporan
            cur.execute("CREATE INDEX IF NOT EXISTS idx_products_active_cat_name ON products (is_active, category, name)")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_transactions_status_created ON transactions (status, created_at DESC)")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_transactions_customer_id ON transactions (customer_id)")

            cur.execute("SELECT COUNT(*) AS cnt FROM customers")
            if int(cur.fetchone()["cnt"]) == 0:
                cur.execute(
                    """
                    INSERT INTO customers (name, phone, total_spent, rewards_claimed)
                    VALUES
                        ('Andi Pratama', '0812-3456-7890', 350000, 0),
                        ('Siti Rahma', '0813-9876-5432', 750000, 0),
                        ('Budi Santoso', '0856-1122-3344', 2100000, 1),
                        ('Dewi Lestari', '0878-5566-7788', 5200000, 3)
                    ON CONFLICT (phone) DO NOTHING
                    """
                )

            cur.execute(
                """
                INSERT INTO store_settings (key, value, updated_at)
                VALUES ('schema_version', %s, NOW())
                ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = NOW()
                """,
                (SCHEMA_VERSION,),
            )

        self._schema_ready = True
