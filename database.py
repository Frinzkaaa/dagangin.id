"""Akses data PostgreSQL (psycopg 3) untuk aplikasi POS Dagangin."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal
import os
from pathlib import Path
from typing import Iterator
from urllib.parse import urlparse

from dotenv import load_dotenv
import psycopg
from psycopg.errors import UniqueViolation
from psycopg.rows import dict_row

from logic import (
    TAX_RATE,
    calculate_change,
    calculate_totals,
    evaluate_member_progress,
    hash_password,
    round_rupiah,
    verify_password,
)

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

INVOICE_LOCK_KEY = 742001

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

    return {
        "store_name": merged["store_name"].strip() or "DAGANGIN F&B POS",
        "store_address": merged["store_address"].strip(),
        "store_phone": merged["store_phone"].strip(),
        "store_tagline": merged["store_tagline"].strip(),
        "tax_enabled": tax_enabled,
        "tax_percent": tax_pct if tax_enabled else 0,
        "tax_percent_raw": tax_pct,
        "tax_rate": Decimal(str(tax_pct if tax_enabled else 0)) / Decimal("100"),
        "enabled_payments": payments,
        "receipt_footer": merged["receipt_footer"].strip() or "Terima kasih telah berbelanja!",
        "receipt_show_cashier": merged["receipt_show_cashier"] == "1",
        "receipt_show_customer": merged["receipt_show_customer"] == "1",
        "low_stock_threshold": low_stock,
        "default_lang": merged["default_lang"] if merged["default_lang"] in ("id", "en") else "id",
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
    first = raw.split()[0].strip("\"'")
    return first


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
        url = (self.database_url_unpooled or self.database_url) if direct else (self.database_url or self.database_url_unpooled)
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


def _validate_product(
    sku: str, name: str, category: str, price: Decimal | int | str, stock: int
) -> tuple[str, str, str, Decimal, int]:
    clean_sku = sku.strip().upper()
    clean_name = name.strip()
    clean_cat = category.strip() or "Umum"
    price_dec = round_rupiah(price)
    if not clean_sku:
        raise ValueError("SKU tidak boleh kosong.")
    if not clean_name:
        raise ValueError("Nama produk tidak boleh kosong.")
    if price_dec < 0:
        raise ValueError("Harga tidak boleh negatif.")
    if stock < 0:
        raise ValueError("Stok tidak boleh negatif.")
    return clean_sku, clean_name, clean_cat, price_dec, int(stock)


class Database:
    """Data Access Layer untuk Dagangin menggunakan psycopg 3."""

    def __init__(self, config: DBConfig | None = None) -> None:
        self.config = config or DBConfig()

    @contextmanager
    def _cursor(self, transactional: bool = False, direct: bool = False) -> Iterator[psycopg.Cursor]:
        # Neon PgBouncer transaction pooling requires disabling server-side prepared statements.
        connect_kwargs: dict = {"row_factory": dict_row, "connect_timeout": 10}
        if not direct and self.config.is_pooled_url:
            connect_kwargs["prepare_threshold"] = None
        conn = psycopg.connect(self.config.conninfo(direct=direct), **connect_kwargs)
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

    def test_connection(self) -> tuple[bool, str]:
        try:
            with self._cursor() as cur:
                cur.execute("SELECT 1")
                cur.fetchone()
            return True, f"Terhubung ({self.config.display_target()})"
        except Exception as exc:
            return False, f"Gagal terhubung ke PostgreSQL: {exc}"

    def init_schema(self, schema_path: Path | str | None = None) -> None:
        sql = (Path(schema_path) if schema_path else BASE_DIR / "schema.sql").read_text(encoding="utf-8")
        with self._cursor(transactional=True, direct=True) as cur:
            cur.execute(sql)

    def ensure_migrations(self) -> None:
        """Inisialisasi schema awal (jika kosong) & migrasi ringan agar kolom/tabel selalu terbaru."""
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
            cur.execute(
                "UPDATE users SET permissions = %s WHERE role = 'admin' AND permissions = ''",
                (",".join(ROLE_DEFAULT_PERMISSIONS["admin"]),),
            )
            cur.execute(
                "UPDATE users SET permissions = %s WHERE role = 'manager' AND permissions = ''",
                (",".join(ROLE_DEFAULT_PERMISSIONS["manager"]),),
            )
            cur.execute(
                "UPDATE users SET permissions = %s WHERE role = 'kasir' AND permissions = ''",
                (",".join(ROLE_DEFAULT_PERMISSIONS["kasir"]),),
            )
            cur.execute(
                "ALTER TABLE products ADD COLUMN IF NOT EXISTS image_path TEXT NOT NULL DEFAULT ''"
            )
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

    # --- Users & Karyawan ---

    def authenticate_user(self, username: str, password: str) -> dict | None:
        if not username.strip() or not password:
            return None
        with self._cursor() as cur:
            cur.execute(
                "SELECT id, username, password_hash, full_name, role, permissions, is_active FROM users WHERE username = %s",
                (username.strip(),),
            )
            row = cur.fetchone()
        if not row or not row["is_active"] or not verify_password(password, row["password_hash"]):
            return None
        return {
            "id": row["id"],
            "username": row["username"],
            "full_name": row["full_name"],
            "role": row["role"],
            "permissions": parse_permissions(row["permissions"], row["role"]),
        }

    def list_users(self, search: str = "", role: str = "") -> list[dict]:
        clauses, params = [], []
        if search.strip():
            term = f"%{search.strip()}%"
            clauses.append("(full_name ILIKE %s OR username ILIKE %s)")
            params.extend([term, term])
        if role.strip() and role != "all":
            clauses.append("role = %s")
            params.append(role.strip())
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._cursor() as cur:
            cur.execute(
                f"""
                SELECT id, username, full_name, role, permissions, is_active, created_at
                FROM users
                {where}
                ORDER BY is_active DESC,
                         CASE role WHEN 'admin' THEN 0 WHEN 'manager' THEN 1 ELSE 2 END,
                         full_name ASC
                """,
                params,
            )
            rows = []
            for r in cur.fetchall():
                d = dict(r)
                d["permissions_list"] = parse_permissions(d["permissions"], d["role"])
                rows.append(d)
            return rows

    def get_user(self, user_id: int) -> dict | None:
        with self._cursor() as cur:
            cur.execute(
                "SELECT id, username, full_name, role, permissions, is_active, created_at FROM users WHERE id = %s",
                (user_id,),
            )
            row = cur.fetchone()
            if not row:
                return None
            d = dict(row)
            d["permissions_list"] = parse_permissions(d["permissions"], d["role"])
            return d

    def create_user(
        self,
        username: str,
        password: str,
        full_name: str,
        role: str,
        permissions: list[str] | None = None,
        is_active: bool = True,
    ) -> dict:
        if role not in ("kasir", "manager", "admin"):
            raise ValueError("Role harus 'admin', 'manager', atau 'kasir'.")
        clean_user = username.strip().lower()
        clean_name = full_name.strip()
        if not clean_user:
            raise ValueError("Username tidak boleh kosong.")
        if not clean_name:
            raise ValueError("Nama lengkap tidak boleh kosong.")
        if len(password) < 4:
            raise ValueError("Password minimal 4 karakter.")
        perms_str = ",".join(parse_permissions(permissions, role))
        try:
            with self._cursor(transactional=True) as cur:
                cur.execute(
                    """
                    INSERT INTO users (username, password_hash, full_name, role, permissions, is_active)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    RETURNING id, username, full_name, role, permissions, is_active, created_at
                    """,
                    (clean_user, hash_password(password), clean_name, role, perms_str, bool(is_active)),
                )
                return dict(cur.fetchone())
        except UniqueViolation as exc:
            raise DatabaseError(f"Username '{clean_user}' sudah digunakan.") from exc

    def update_user(
        self,
        user_id: int,
        username: str,
        full_name: str,
        role: str,
        permissions: list[str] | None = None,
        password: str = "",
        is_active: bool = True,
    ) -> dict:
        if role not in ("kasir", "manager", "admin"):
            raise ValueError("Role harus 'admin', 'manager', atau 'kasir'.")
        clean_user = username.strip().lower()
        clean_name = full_name.strip()
        if not clean_user:
            raise ValueError("Username tidak boleh kosong.")
        if not clean_name:
            raise ValueError("Nama lengkap tidak boleh kosong.")
        if password and len(password) < 4:
            raise ValueError("Password baru minimal 4 karakter.")
        perms_str = ",".join(parse_permissions(permissions, role))
        try:
            with self._cursor(transactional=True) as cur:
                if password:
                    cur.execute(
                        """
                        UPDATE users
                        SET username = %s, full_name = %s, role = %s, permissions = %s,
                            is_active = %s, password_hash = %s
                        WHERE id = %s
                        RETURNING id, username, full_name, role, permissions, is_active, created_at
                        """,
                        (clean_user, clean_name, role, perms_str, bool(is_active), hash_password(password), user_id),
                    )
                else:
                    cur.execute(
                        """
                        UPDATE users
                        SET username = %s, full_name = %s, role = %s, permissions = %s, is_active = %s
                        WHERE id = %s
                        RETURNING id, username, full_name, role, permissions, is_active, created_at
                        """,
                        (clean_user, clean_name, role, perms_str, bool(is_active), user_id),
                    )
                row = cur.fetchone()
                if not row:
                    raise DatabaseError("Karyawan tidak ditemukan.")
                return dict(row)
        except UniqueViolation as exc:
            raise DatabaseError(f"Username '{clean_user}' sudah digunakan karyawan lain.") from exc

    def set_user_active(self, user_id: int, is_active: bool) -> dict:
        with self._cursor(transactional=True) as cur:
            cur.execute(
                "UPDATE users SET is_active = %s WHERE id = %s RETURNING id, username, full_name, is_active",
                (bool(is_active), user_id),
            )
            row = cur.fetchone()
            if not row:
                raise DatabaseError("Karyawan tidak ditemukan.")
            return dict(row)

    def delete_user(self, user_id: int) -> str:
        """Hapus karyawan jika belum punya transaksi; jika sudah, nonaktifkan agar histori tetap utuh."""
        with self._cursor(transactional=True) as cur:
            cur.execute("SELECT 1 FROM transactions WHERE user_id = %s LIMIT 1", (user_id,))
            if cur.fetchone():
                cur.execute(
                    "UPDATE users SET is_active = FALSE WHERE id = %s RETURNING id",
                    (user_id,),
                )
                mode = "deactivated"
            else:
                cur.execute("DELETE FROM users WHERE id = %s RETURNING id", (user_id,))
                mode = "deleted"
            if not cur.fetchone():
                raise DatabaseError("Karyawan tidak ditemukan.")
            return mode

    def change_own_password(self, user_id: int, old_password: str, new_password: str) -> None:
        if len(new_password) < 4:
            raise ValueError("Password baru minimal 4 karakter.")
        with self._cursor(transactional=True) as cur:
            cur.execute("SELECT password_hash FROM users WHERE id = %s", (user_id,))
            row = cur.fetchone()
            if not row or not verify_password(old_password, row["password_hash"]):
                raise ValueError("Password lama tidak sesuai.")
            cur.execute(
                "UPDATE users SET password_hash = %s WHERE id = %s",
                (hash_password(new_password), user_id),
            )

    # --- Pengaturan Toko ---

    def get_settings(self) -> dict:
        try:
            with self._cursor() as cur:
                cur.execute("SELECT key, value FROM store_settings")
                raw = {r["key"]: r["value"] for r in cur.fetchall()}
            return normalize_settings(raw)
        except Exception:
            return normalize_settings()

    def save_settings(self, updates: dict[str, str]) -> dict:
        allowed = set(default_settings().keys())
        with self._cursor(transactional=True) as cur:
            for key, value in updates.items():
                if key not in allowed:
                    continue
                cur.execute(
                    """
                    INSERT INTO store_settings (key, value, updated_at)
                    VALUES (%s, %s, NOW())
                    ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = NOW()
                    """,
                    (key, str(value)),
                )
        return self.get_settings()

    # --- Produk ---

    def list_products(
        self, search: str = "", category: str = "", include_inactive: bool = False
    ) -> list[dict]:
        clauses, params = [], []
        if not include_inactive:
            clauses.append("is_active = TRUE")
        if search.strip():
            term = f"%{search.strip()}%"
            clauses.append("(name ILIKE %s OR sku ILIKE %s OR category ILIKE %s)")
            params.extend([term, term, term])
        if category.strip() and category != "Semua":
            clauses.append("category = %s")
            params.append(category.strip())

        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._cursor() as cur:
            cur.execute(
                f"SELECT id, sku, name, category, price, stock, image_path, is_active FROM products {where} ORDER BY category, name",
                params,
            )
            return [dict(r) for r in cur.fetchall()]

    def list_categories(self) -> list[str]:
        with self._cursor() as cur:
            cur.execute("SELECT DISTINCT category FROM products WHERE is_active = TRUE ORDER BY category")
            return [r["category"] for r in cur.fetchall()]

    def get_product(self, product_id: int) -> dict | None:
        with self._cursor() as cur:
            cur.execute(
                "SELECT id, sku, name, category, price, stock, image_path, is_active FROM products WHERE id = %s",
                (product_id,),
            )
            row = cur.fetchone()
            return dict(row) if row else None

    def create_product(
        self,
        sku: str,
        name: str,
        category: str,
        price: Decimal | int | str,
        stock: int,
        image_path: str = "",
    ) -> dict:
        data = _validate_product(sku, name, category, price, stock)
        try:
            with self._cursor(transactional=True) as cur:
                cur.execute(
                    """
                    INSERT INTO products (sku, name, category, price, stock, image_path)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    RETURNING id, sku, name, category, price, stock, image_path, is_active
                    """,
                    (*data, image_path.strip()),
                )
                return dict(cur.fetchone())
        except UniqueViolation as exc:
            raise DatabaseError(f"SKU '{data[0]}' sudah terdaftar.") from exc

    def update_product(
        self,
        product_id: int,
        sku: str,
        name: str,
        category: str,
        price: Decimal | int | str,
        stock: int,
        image_path: str | None = None,
    ) -> dict:
        data = _validate_product(sku, name, category, price, stock)
        try:
            with self._cursor(transactional=True) as cur:
                if image_path is None:
                    cur.execute(
                        """
                        UPDATE products
                        SET sku = %s, name = %s, category = %s, price = %s, stock = %s, updated_at = NOW()
                        WHERE id = %s
                        RETURNING id, sku, name, category, price, stock, image_path, is_active
                        """,
                        (*data, product_id),
                    )
                else:
                    cur.execute(
                        """
                        UPDATE products
                        SET sku = %s, name = %s, category = %s, price = %s, stock = %s, image_path = %s, updated_at = NOW()
                        WHERE id = %s
                        RETURNING id, sku, name, category, price, stock, image_path, is_active
                        """,
                        (*data, image_path.strip(), product_id),
                    )
                row = cur.fetchone()
                if not row:
                    raise DatabaseError("Produk tidak ditemukan.")
                return dict(row)
        except UniqueViolation as exc:
            raise DatabaseError(f"SKU '{data[0]}' sudah digunakan produk lain.") from exc

    def delete_product(self, product_id: int) -> str:
        """Hapus produk permanen, atau arsipkan jika sudah tercatat di transaksi."""
        with self._cursor(transactional=True) as cur:
            cur.execute("SELECT 1 FROM transaction_items WHERE product_id = %s LIMIT 1", (product_id,))
            if cur.fetchone():
                cur.execute(
                    "UPDATE products SET is_active = FALSE, updated_at = NOW() WHERE id = %s RETURNING id",
                    (product_id,),
                )
                mode = "archived"
            else:
                cur.execute("DELETE FROM products WHERE id = %s RETURNING id", (product_id,))
                mode = "deleted"
            if not cur.fetchone():
                raise DatabaseError("Produk tidak ditemukan.")
            return mode

    # --- Pelanggan / Member ---

    def list_customers(self, search: str = "") -> list[dict]:
        clauses, params = [], []
        if search.strip():
            term = f"%{search.strip()}%"
            clauses.append("(name ILIKE %s OR phone ILIKE %s)")
            params.extend([term, term])
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._cursor() as cur:
            cur.execute(
                f"SELECT id, name, phone, total_spent, rewards_claimed, created_at FROM customers {where} ORDER BY total_spent DESC, name ASC",
                params,
            )
            return [dict(r) for r in cur.fetchall()]

    def get_customer(self, customer_id: int) -> dict | None:
        with self._cursor() as cur:
            cur.execute(
                "SELECT id, name, phone, total_spent, rewards_claimed, created_at FROM customers WHERE id = %s",
                (customer_id,),
            )
            row = cur.fetchone()
            return dict(row) if row else None

    def create_customer(self, name: str, phone: str) -> dict:
        clean_name = name.strip()
        clean_phone = phone.strip()
        if not clean_name:
            raise ValueError("Nama member tidak boleh kosong.")
        if not clean_phone:
            raise ValueError("Nomor telepon tidak boleh kosong.")
        try:
            with self._cursor(transactional=True) as cur:
                cur.execute(
                    """
                    INSERT INTO customers (name, phone)
                    VALUES (%s, %s)
                    RETURNING id, name, phone, total_spent, rewards_claimed, created_at
                    """,
                    (clean_name, clean_phone),
                )
                return dict(cur.fetchone())
        except UniqueViolation as exc:
            raise DatabaseError(f"Nomor telepon '{clean_phone}' sudah terdaftar.") from exc

    def update_customer(self, customer_id: int, name: str, phone: str) -> dict:
        clean_name = name.strip()
        clean_phone = phone.strip()
        if not clean_name:
            raise ValueError("Nama member tidak boleh kosong.")
        if not clean_phone:
            raise ValueError("Nomor telepon tidak boleh kosong.")
        try:
            with self._cursor(transactional=True) as cur:
                cur.execute(
                    """
                    UPDATE customers
                    SET name = %s, phone = %s, updated_at = NOW()
                    WHERE id = %s
                    RETURNING id, name, phone, total_spent, rewards_claimed, created_at
                    """,
                    (clean_name, clean_phone, customer_id),
                )
                row = cur.fetchone()
                if not row:
                    raise DatabaseError("Member tidak ditemukan.")
                return dict(row)
        except UniqueViolation as exc:
            raise DatabaseError(f"Nomor telepon '{clean_phone}' sudah digunakan member lain.") from exc

    def delete_customer(self, customer_id: int) -> None:
        with self._cursor(transactional=True) as cur:
            cur.execute("DELETE FROM customers WHERE id = %s RETURNING id", (customer_id,))
            if not cur.fetchone():
                raise DatabaseError("Member tidak ditemukan.")

    def claim_customer_reward(self, customer_id: int) -> dict:
        with self._cursor(transactional=True) as cur:
            cur.execute(
                "SELECT id, name, phone, total_spent, rewards_claimed FROM customers WHERE id = %s FOR UPDATE",
                (customer_id,),
            )
            row = cur.fetchone()
            if not row:
                raise DatabaseError("Member tidak ditemukan.")
            progress = evaluate_member_progress(row["total_spent"], row["rewards_claimed"])
            if progress["rewards_available"] <= 0:
                raise ValueError("Belum ada reward yang bisa diklaim.")
            cur.execute(
                """
                UPDATE customers
                SET rewards_claimed = rewards_claimed + 1, updated_at = NOW()
                WHERE id = %s
                RETURNING id, name, phone, total_spent, rewards_claimed
                """,
                (customer_id,),
            )
            return dict(cur.fetchone())

    # --- Transaksi ---

    def _next_invoice_number(self, cur: psycopg.Cursor) -> str:
        prefix = f"INV-{datetime.now().strftime('%Y%m%d')}-"
        cur.execute(
            "SELECT invoice_number FROM transactions WHERE invoice_number LIKE %s ORDER BY invoice_number DESC LIMIT 1",
            (f"{prefix}%",),
        )
        last = cur.fetchone()
        seq = int(last["invoice_number"].rsplit("-", 1)[-1]) + 1 if last else 1
        return f"{prefix}{seq:04d}"

    def create_transaction(
        self,
        user_id: int,
        cart_items: list[dict],
        cash_received: Decimal | int | str,
        tax_rate: Decimal = TAX_RATE,
        customer_id: int | None = None,
        customer_name: str = "",
        table_number: str = "",
        order_type: str = "Dine In",
        payment_method: str = "Tunai",
        note: str = "",
    ) -> dict:
        if not cart_items:
            raise ValueError("Keranjang transaksi tidak boleh kosong.")

        qty_by_id: dict[int, int] = {}
        for entry in cart_items:
            pid, qty = int(entry["product_id"]), int(entry["quantity"])
            if qty <= 0:
                raise ValueError("Jumlah item harus lebih dari 0.")
            qty_by_id[pid] = qty_by_id.get(pid, 0) + qty

        cash_dec = round_rupiah(cash_received)
        tax_dec = Decimal(str(tax_rate))
        pids = sorted(qty_by_id)

        with self._cursor(transactional=True) as cur:
            cur.execute("SELECT pg_advisory_xact_lock(%s)", (INVOICE_LOCK_KEY,))

            cur.execute("SELECT full_name FROM users WHERE id = %s", (user_id,))
            user = cur.fetchone()
            if not user:
                raise DatabaseError("Pengguna kasir tidak ditemukan.")

            cur.execute(
                "SELECT id, sku, name, price, stock, is_active FROM products WHERE id = ANY(%s) ORDER BY id FOR UPDATE",
                (pids,),
            )
            products = {r["id"]: r for r in cur.fetchall()}

            items = []
            for pid in pids:
                prod, qty = products.get(pid), qty_by_id[pid]
                if not prod or not prod["is_active"]:
                    raise DatabaseError(f"Produk ID {pid} tidak tersedia.")
                if prod["stock"] < qty:
                    raise ValueError(f"Stok '{prod['name']}' tidak cukup (sisa {prod['stock']}).")
                unit_price = round_rupiah(prod["price"])
                items.append({
                    "product_id": pid,
                    "sku": prod["sku"],
                    "product_name": prod["name"],
                    "unit_price": unit_price,
                    "quantity": qty,
                    "line_total": round_rupiah(unit_price * qty),
                })

            subtotal, tax_amount, total = calculate_totals((i["line_total"] for i in items), tax_dec)
            change_amount = calculate_change(total, cash_dec)
            invoice = self._next_invoice_number(cur)

            cur.execute(
                """
                INSERT INTO transactions
                    (invoice_number, user_id, customer_id, customer_name, table_number,
                     order_type, payment_method, note, status,
                     subtotal, tax_rate, tax_amount, total, cash_received, change_amount)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'in_progress', %s, %s, %s, %s, %s, %s)
                RETURNING id, invoice_number, user_id, customer_id, customer_name, table_number,
                          order_type, payment_method, note, status,
                          subtotal, tax_rate, tax_amount, total, cash_received, change_amount, created_at
                """,
                (
                    invoice,
                    user_id,
                    customer_id,
                    customer_name.strip(),
                    table_number.strip(),
                    order_type.strip() or "Dine In",
                    payment_method.strip() or "Tunai",
                    note.strip(),
                    subtotal,
                    tax_dec,
                    tax_amount,
                    total,
                    cash_dec,
                    change_amount,
                ),
            )
            tx = dict(cur.fetchone())

            if customer_id is not None:
                cur.execute(
                    "UPDATE customers SET total_spent = total_spent + %s, updated_at = NOW() WHERE id = %s",
                    (total, customer_id),
                )

            for item in items:
                cur.execute(
                    """
                    INSERT INTO transaction_items
                        (transaction_id, product_id, product_name, unit_price, quantity, line_total)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    """,
                    (tx["id"], item["product_id"], item["product_name"], item["unit_price"], item["quantity"], item["line_total"]),
                )
                cur.execute(
                    "UPDATE products SET stock = stock - %s, updated_at = NOW() WHERE id = %s",
                    (item["quantity"], item["product_id"]),
                )

            tx["cashier_name"] = user["full_name"]
            tx["items"] = items
            return tx

    def get_transaction_detail(self, transaction_id: int) -> dict | None:
        with self._cursor() as cur:
            cur.execute(
                """
                SELECT t.*, u.full_name AS cashier_name
                FROM transactions t
                JOIN users u ON u.id = t.user_id
                WHERE t.id = %s
                """,
                (transaction_id,),
            )
            tx = cur.fetchone()
            if not tx:
                return None
            result = dict(tx)
            cur.execute(
                """
                SELECT ti.product_id, p.sku, ti.product_name, ti.unit_price, ti.quantity, ti.line_total
                FROM transaction_items ti
                LEFT JOIN products p ON p.id = ti.product_id
                WHERE ti.transaction_id = %s
                ORDER BY ti.id
                """,
                (transaction_id,),
            )
            result["items"] = [dict(r) for r in cur.fetchall()]
            return result

    # --- Monitoring Pesanan (Orders) ---

    def list_orders(self, status: str = "all", search: str = "", limit: int = 60) -> list[dict]:
        clauses, params = [], []
        if status in ("in_progress", "completed", "cancelled"):
            clauses.append("t.status = %s")
            params.append(status)
        if search.strip():
            term = f"%{search.strip()}%"
            clauses.append(
                "(t.invoice_number ILIKE %s OR t.customer_name ILIKE %s OR t.table_number ILIKE %s OR t.payment_method ILIKE %s)"
            )
            params.extend([term, term, term, term])
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""

        with self._cursor() as cur:
            cur.execute(
                f"""
                SELECT t.id, t.invoice_number, t.customer_id, t.customer_name, t.table_number,
                       t.order_type, t.payment_method, t.note, t.status, t.total, t.created_at,
                       u.full_name AS cashier_name
                FROM transactions t
                JOIN users u ON u.id = t.user_id
                {where}
                ORDER BY
                    CASE t.status WHEN 'in_progress' THEN 0 WHEN 'completed' THEN 1 ELSE 2 END,
                    t.created_at DESC
                LIMIT %s
                """,
                (*params, limit),
            )
            orders = [dict(r) for r in cur.fetchall()]
            if not orders:
                return []

            order_ids = [o["id"] for o in orders]
            cur.execute(
                """
                SELECT transaction_id, product_name, quantity, unit_price, line_total
                FROM transaction_items
                WHERE transaction_id = ANY(%s)
                ORDER BY id ASC
                """,
                (order_ids,),
            )
            items_by_tx: dict[int, list[dict]] = {}
            for item in cur.fetchall():
                items_by_tx.setdefault(item["transaction_id"], []).append(dict(item))
            for o in orders:
                o["items"] = items_by_tx.get(o["id"], [])
            return orders

    def count_orders_by_status(self) -> dict[str, int]:
        counts = {"all": 0, "in_progress": 0, "completed": 0, "cancelled": 0}
        with self._cursor() as cur:
            cur.execute("SELECT status, COUNT(*) AS cnt FROM transactions GROUP BY status")
            for row in cur.fetchall():
                st = row["status"]
                if st in counts:
                    counts[st] = int(row["cnt"])
                    counts["all"] += int(row["cnt"])
        return counts

    def update_order_status(self, transaction_id: int, new_status: str) -> dict:
        if new_status not in ("in_progress", "completed", "cancelled"):
            raise ValueError("Status pesanan tidak valid.")

        with self._cursor(transactional=True) as cur:
            cur.execute(
                "SELECT id, invoice_number, status, customer_id, total FROM transactions WHERE id = %s FOR UPDATE",
                (transaction_id,),
            )
            tx = cur.fetchone()
            if not tx:
                raise DatabaseError("Pesanan tidak ditemukan.")

            old_status = tx["status"]
            if old_status == new_status:
                return dict(tx)
            if old_status == "cancelled":
                raise ValueError("Pesanan yang sudah dibatalkan tidak dapat diubah kembali.")

            if new_status == "cancelled":
                cur.execute(
                    "SELECT product_id, quantity FROM transaction_items WHERE transaction_id = %s",
                    (transaction_id,),
                )
                for item in cur.fetchall():
                    cur.execute(
                        "UPDATE products SET stock = stock + %s, updated_at = NOW() WHERE id = %s",
                        (item["quantity"], item["product_id"]),
                    )
                if tx["customer_id"]:
                    cur.execute(
                        "UPDATE customers SET total_spent = GREATEST(0, total_spent - %s), updated_at = NOW() WHERE id = %s",
                        (tx["total"], tx["customer_id"]),
                    )

            cur.execute(
                "UPDATE transactions SET status = %s WHERE id = %s RETURNING id, invoice_number, status",
                (new_status, transaction_id),
            )
            return dict(cur.fetchone())

    # --- Laporan Penjualan (Harian, 7 Hari, 1 Bulan, 1 Tahun) ---

    def get_daily_report(self, target_date: date | None = None) -> dict:
        return self.get_sales_report("day", target_date)

    def get_sales_report(
        self, period: str = "day", target_date: date | None = None
    ) -> dict:
        end_date = target_date or date.today()
        if period not in ("day", "7d", "1m", "1y"):
            period = "day"

        if period == "day":
            start_date = end_date
        elif period == "7d":
            start_date = end_date - timedelta(days=6)
        elif period == "1m":
            start_date = end_date - timedelta(days=29)
        else:
            end_ym = end_date.year * 12 + (end_date.month - 1)
            start_ym = end_ym - 11
            start_date = date(start_ym // 12, start_ym % 12 + 1, 1)

        start_dt = datetime.combine(start_date, time.min).astimezone()
        end_dt = datetime.combine(end_date + timedelta(days=1), time.min).astimezone()

        with self._cursor() as cur:
            cur.execute(
                """
                SELECT COUNT(id) AS transaction_count,
                       COALESCE(SUM(subtotal), 0) AS total_subtotal,
                       COALESCE(SUM(tax_amount), 0) AS total_tax,
                       COALESCE(SUM(total), 0) AS total_revenue
                FROM transactions
                WHERE created_at >= %s AND created_at < %s AND status != 'cancelled'
                """,
                (start_dt, end_dt),
            )
            summary = dict(cur.fetchone())

            cur.execute(
                """
                SELECT COALESCE(SUM(ti.quantity), 0) AS total_items_sold
                FROM transaction_items ti
                JOIN transactions t ON t.id = ti.transaction_id
                WHERE t.created_at >= %s AND t.created_at < %s AND t.status != 'cancelled'
                """,
                (start_dt, end_dt),
            )
            total_items = int(cur.fetchone()["total_items_sold"])

            cur.execute(
                """
                SELECT t.id, t.invoice_number, t.created_at, u.full_name AS cashier_name,
                       t.status, t.payment_method,
                       COALESCE(SUM(ti.quantity), 0) AS item_count, t.total
                FROM transactions t
                JOIN users u ON u.id = t.user_id
                LEFT JOIN transaction_items ti ON ti.transaction_id = t.id
                WHERE t.created_at >= %s AND t.created_at < %s
                GROUP BY t.id, u.full_name
                ORDER BY t.created_at DESC
                """,
                (start_dt, end_dt),
            )
            transactions = [dict(r) for r in cur.fetchall()]

            cur.execute(
                """
                SELECT ti.product_name, SUM(ti.quantity) AS qty_sold, SUM(ti.line_total) AS revenue
                FROM transaction_items ti
                JOIN transactions t ON t.id = ti.transaction_id
                WHERE t.created_at >= %s AND t.created_at < %s AND t.status != 'cancelled'
                GROUP BY ti.product_name
                ORDER BY qty_sold DESC, revenue DESC
                """,
                (start_dt, end_dt),
            )
            top_products = [dict(r) for r in cur.fetchall()]

        active_txs = [tx for tx in transactions if tx.get("status") != "cancelled"]
        series = self._build_sales_series(period, start_date, end_date, active_txs)
        range_label = (
            end_date.strftime("%d/%m/%Y")
            if period == "day"
            else f"{start_date.strftime('%d/%m/%Y')} - {end_date.strftime('%d/%m/%Y')}"
        )

        return {
            "period": period,
            "date": end_date,
            "start_date": start_date,
            "end_date": end_date,
            "range_label": range_label,
            "transaction_count": int(summary["transaction_count"]),
            "total_items_sold": total_items,
            "total_subtotal": round_rupiah(summary["total_subtotal"]),
            "total_tax": round_rupiah(summary["total_tax"]),
            "total_revenue": round_rupiah(summary["total_revenue"]),
            "transactions": transactions,
            "top_products": top_products,
            "series": series,
        }

    @staticmethod
    def _build_sales_series(
        period: str, start_date: date, end_date: date, transactions: list[dict]
    ) -> list[dict]:
        month_abbr = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
        day_abbr = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

        buckets: dict[object, list[int]] = {}
        for tx in transactions:
            dt = tx["created_at"].astimezone() if tx["created_at"].tzinfo else tx["created_at"]
            rev = int(round_rupiah(tx["total"]))
            if period == "day":
                key: object = (dt.hour // 3) * 3
            elif period == "1y":
                key = (dt.year, dt.month)
            else:
                key = dt.date()
            entry = buckets.setdefault(key, [0, 0])
            entry[0] += rev
            entry[1] += 1

        series: list[dict] = []
        if period == "day":
            for hour in range(0, 24, 3):
                rev, cnt = buckets.get(hour, [0, 0])
                series.append({
                    "label": f"{hour:02d}:00",
                    "tooltip": f"{hour:02d}:00-{hour + 3:02d}:00",
                    "revenue": rev,
                    "tx_count": cnt,
                })
        elif period == "1y":
            end_ym = end_date.year * 12 + (end_date.month - 1)
            for offset in range(11, -1, -1):
                ym = end_ym - offset
                y, m = ym // 12, ym % 12 + 1
                rev, cnt = buckets.get((y, m), [0, 0])
                series.append({
                    "label": month_abbr[m - 1],
                    "tooltip": f"{month_abbr[m - 1]} {y}",
                    "revenue": rev,
                    "tx_count": cnt,
                })
        else:
            total_days = (end_date - start_date).days + 1
            for offset in range(total_days):
                d = start_date + timedelta(days=offset)
                rev, cnt = buckets.get(d, [0, 0])
                label = day_abbr[d.weekday()] if period == "7d" else f"{d.day} {month_abbr[d.month - 1]}"
                series.append({
                    "label": label,
                    "tooltip": f"{d.day} {month_abbr[d.month - 1]} {d.year}",
                    "revenue": rev,
                    "tx_count": cnt,
                })
        return series

    def get_comprehensive_report(
        self, period: str = "day", target_date: date | None = None
    ) -> dict:
        """Laporan komprehensif: Penjualan, Stok, Pesanan/Pembatalan, Kasir, & Member."""
        sales = self.get_sales_report(period, target_date)
        start_dt = datetime.combine(sales["start_date"], time.min).astimezone()
        end_dt = datetime.combine(sales["end_date"] + timedelta(days=1), time.min).astimezone()

        with self._cursor() as cur:
            # 1. Breakdown Metode Pembayaran (transaksi valid)
            cur.execute(
                """
                SELECT COALESCE(NULLIF(payment_method, ''), 'Tunai') AS method,
                       COUNT(id) AS tx_count,
                       COALESCE(SUM(total), 0) AS revenue
                FROM transactions
                WHERE created_at >= %s AND created_at < %s AND status != 'cancelled'
                GROUP BY method
                ORDER BY revenue DESC
                """,
                (start_dt, end_dt),
            )
            payment_breakdown = [
                {"method": r["method"], "tx_count": int(r["tx_count"]), "revenue": round_rupiah(r["revenue"])}
                for r in cur.fetchall()
            ]

            # 2. Breakdown Tipe Layanan (Dine In, Take Away, Ojek Online)
            cur.execute(
                """
                SELECT COALESCE(NULLIF(order_type, ''), 'Dine In') AS order_type,
                       COUNT(id) AS tx_count,
                       COALESCE(SUM(total), 0) AS revenue
                FROM transactions
                WHERE created_at >= %s AND created_at < %s AND status != 'cancelled'
                GROUP BY order_type
                ORDER BY revenue DESC
                """,
                (start_dt, end_dt),
            )
            order_type_breakdown = [
                {"order_type": r["order_type"], "tx_count": int(r["tx_count"]), "revenue": round_rupiah(r["revenue"])}
                for r in cur.fetchall()
            ]

            # 3. Penjualan per Kategori Menu
            cur.execute(
                """
                SELECT COALESCE(p.category, 'Umum') AS category,
                       COALESCE(SUM(ti.quantity), 0) AS qty_sold,
                       COALESCE(SUM(ti.line_total), 0) AS revenue
                FROM transaction_items ti
                JOIN transactions t ON t.id = ti.transaction_id
                LEFT JOIN products p ON p.id = ti.product_id
                WHERE t.created_at >= %s AND t.created_at < %s AND t.status != 'cancelled'
                GROUP BY COALESCE(p.category, 'Umum')
                ORDER BY revenue DESC
                """,
                (start_dt, end_dt),
            )
            category_sales = [
                {"category": r["category"], "qty_sold": int(r["qty_sold"]), "revenue": round_rupiah(r["revenue"])}
                for r in cur.fetchall()
            ]

            # 4. Laporan Status Pesanan & Pembatalan (Void / Refund Audit)
            cur.execute(
                """
                SELECT status, COUNT(id) AS cnt, COALESCE(SUM(total), 0) AS amount
                FROM transactions
                WHERE created_at >= %s AND created_at < %s
                GROUP BY status
                """,
                (start_dt, end_dt),
            )
            status_map = {r["status"]: {"count": int(r["cnt"]), "amount": round_rupiah(r["amount"])} for r in cur.fetchall()}
            order_stats = {
                "completed": status_map.get("completed", {"count": 0, "amount": Decimal("0")}),
                "in_progress": status_map.get("in_progress", {"count": 0, "amount": Decimal("0")}),
                "cancelled": status_map.get("cancelled", {"count": 0, "amount": Decimal("0")}),
            }
            total_orders_all = sum(v["count"] for v in order_stats.values())
            order_stats["total_all"] = total_orders_all
            order_stats["cancel_rate"] = (
                round((order_stats["cancelled"]["count"] / total_orders_all) * 100, 1)
                if total_orders_all
                else 0.0
            )

            cur.execute(
                """
                SELECT t.id, t.invoice_number, t.created_at, u.full_name AS cashier_name,
                       t.customer_name, t.table_number, t.order_type, t.payment_method,
                       COALESCE(SUM(ti.quantity), 0) AS item_count, t.total
                FROM transactions t
                JOIN users u ON u.id = t.user_id
                LEFT JOIN transaction_items ti ON ti.transaction_id = t.id
                WHERE t.created_at >= %s AND t.created_at < %s AND t.status = 'cancelled'
                GROUP BY t.id, u.full_name
                ORDER BY t.created_at DESC
                """,
                (start_dt, end_dt),
            )
            cancelled_orders = [dict(r) for r in cur.fetchall()]

            # 5. Laporan Stok & Valuasi Inventaris + Pergerakan di Periode Ini
            cur.execute(
                """
                SELECT p.id, p.sku, p.name, p.category, p.price, p.stock,
                       (p.price * p.stock) AS stock_value,
                       COALESCE(sold.qty_sold, 0) AS period_sold
                FROM products p
                LEFT JOIN (
                    SELECT ti.product_id, SUM(ti.quantity) AS qty_sold
                    FROM transaction_items ti
                    JOIN transactions t ON t.id = ti.transaction_id
                    WHERE t.created_at >= %s AND t.created_at < %s AND t.status != 'cancelled'
                    GROUP BY ti.product_id
                ) sold ON sold.product_id = p.id
                WHERE p.is_active = TRUE
                ORDER BY p.stock ASC, period_sold DESC, p.name ASC
                """,
                (start_dt, end_dt),
            )
            inventory_items = [dict(r) for r in cur.fetchall()]

            # 6. Laporan Performa Kasir / Shift (Z-Report)
            cur.execute(
                """
                SELECT u.full_name AS cashier_name, u.role,
                       COUNT(t.id) FILTER (WHERE t.status != 'cancelled') AS valid_count,
                       COUNT(t.id) FILTER (WHERE t.status = 'cancelled') AS cancelled_count,
                       COALESCE(SUM(t.total) FILTER (WHERE t.status != 'cancelled' AND t.payment_method = 'Tunai'), 0) AS cash_total,
                       COALESCE(SUM(t.total) FILTER (WHERE t.status != 'cancelled' AND t.payment_method != 'Tunai'), 0) AS non_cash_total,
                       COALESCE(SUM(t.total) FILTER (WHERE t.status != 'cancelled'), 0) AS total_sales
                FROM users u
                LEFT JOIN transactions t
                  ON t.user_id = u.id AND t.created_at >= %s AND t.created_at < %s
                GROUP BY u.id, u.full_name, u.role
                ORDER BY total_sales DESC, u.full_name ASC
                """,
                (start_dt, end_dt),
            )
            cashier_performance = []
            for r in cur.fetchall():
                vc = int(r["valid_count"])
                tot = round_rupiah(r["total_sales"])
                cashier_performance.append({
                    "cashier_name": r["cashier_name"],
                    "role": r["role"],
                    "valid_count": vc,
                    "cancelled_count": int(r["cancelled_count"]),
                    "cash_total": round_rupiah(r["cash_total"]),
                    "non_cash_total": round_rupiah(r["non_cash_total"]),
                    "total_sales": tot,
                    "avg_ticket": int(tot / vc) if vc else 0,
                })

            # 7. Laporan Loyalitas Member
            cur.execute(
                """
                SELECT c.id, c.name, c.phone, c.total_spent, c.rewards_claimed,
                       COUNT(t.id) FILTER (WHERE t.status != 'cancelled') AS period_tx,
                       COALESCE(SUM(t.total) FILTER (WHERE t.status != 'cancelled'), 0) AS period_spent
                FROM customers c
                LEFT JOIN transactions t
                  ON t.customer_id = c.id AND t.created_at >= %s AND t.created_at < %s
                GROUP BY c.id
                ORDER BY period_spent DESC, c.total_spent DESC
                """,
                (start_dt, end_dt),
            )
            member_rows = []
            total_rewards_ready = 0
            total_rewards_claimed = 0
            member_period_tx = 0
            for r in cur.fetchall():
                prog = evaluate_member_progress(r["total_spent"], r["rewards_claimed"])
                total_rewards_ready += prog["rewards_available"]
                total_rewards_claimed += prog["rewards_claimed"]
                member_period_tx += int(r["period_tx"])
                member_rows.append({
                    "id": r["id"],
                    "name": r["name"],
                    "phone": r["phone"],
                    "total_spent": round_rupiah(r["total_spent"]),
                    "period_tx": int(r["period_tx"]),
                    "period_spent": round_rupiah(r["period_spent"]),
                    "progress": prog,
                })

        low_limit = self.get_settings()["low_stock_threshold"]
        inventory_summary = {
            "total_sku": len(inventory_items),
            "total_units": sum(int(i["stock"]) for i in inventory_items),
            "total_valuation": round_rupiah(sum((Decimal(str(i["stock_value"])) for i in inventory_items), Decimal("0"))),
            "low_count": sum(1 for i in inventory_items if 0 < int(i["stock"]) <= low_limit),
            "empty_count": sum(1 for i in inventory_items if int(i["stock"]) == 0),
            "low_threshold": low_limit,
        }
        member_summary = {
            "total_members": len(member_rows),
            "period_member_tx": member_period_tx,
            "member_tx_share": round((member_period_tx / sales["transaction_count"]) * 100, 1) if sales["transaction_count"] else 0.0,
            "rewards_ready": total_rewards_ready,
            "rewards_claimed": total_rewards_claimed,
        }

        return {
            "sales": sales,
            "payment_breakdown": payment_breakdown,
            "order_type_breakdown": order_type_breakdown,
            "category_sales": category_sales,
            "order_stats": order_stats,
            "cancelled_orders": cancelled_orders,
            "inventory_summary": inventory_summary,
            "inventory_items": inventory_items,
            "cashier_performance": cashier_performance,
            "member_summary": member_summary,
            "members": member_rows,
        }
