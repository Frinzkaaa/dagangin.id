"""Akses data PostgreSQL (psycopg 3) untuk aplikasi POS Dagangin."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal
import os
from pathlib import Path
from typing import Iterator

from dotenv import load_dotenv
import psycopg
from psycopg.errors import UniqueViolation
from psycopg.rows import dict_row

from logic import (
    TAX_RATE,
    calculate_change,
    calculate_totals,
    hash_password,
    round_rupiah,
    verify_password,
)

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

INVOICE_LOCK_KEY = 742001


@dataclass(frozen=True)
class DBConfig:
    host: str = os.getenv("DB_HOST", "localhost")
    port: int = int(os.getenv("DB_PORT", "5432"))
    dbname: str = os.getenv("DB_NAME", "dagangin")
    user: str = os.getenv("DB_USER", "dagangin")
    password: str = os.getenv("DB_PASSWORD", "dagangin_pass")

    def conninfo(self) -> str:
        return (
            f"host={self.host} port={self.port} dbname={self.dbname} "
            f"user={self.user} password={self.password} connect_timeout=5"
        )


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
    def _cursor(self, transactional: bool = False) -> Iterator[psycopg.Cursor]:
        conn = psycopg.connect(self.config.conninfo(), row_factory=dict_row)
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
            return True, f"Terhubung ({self.config.host}:{self.config.port}/{self.config.dbname})"
        except Exception as exc:
            return False, f"Gagal terhubung ke PostgreSQL: {exc}"

    def init_schema(self, schema_path: Path | str | None = None) -> None:
        sql = (Path(schema_path) if schema_path else BASE_DIR / "schema.sql").read_text(encoding="utf-8")
        with self._cursor(transactional=True) as cur:
            cur.execute(sql)

    # --- Users ---

    def authenticate_user(self, username: str, password: str) -> dict | None:
        if not username.strip() or not password:
            return None
        with self._cursor() as cur:
            cur.execute(
                "SELECT id, username, password_hash, full_name, role FROM users WHERE username = %s",
                (username.strip(),),
            )
            row = cur.fetchone()
        if not row or not verify_password(password, row["password_hash"]):
            return None
        return {k: row[k] for k in ("id", "username", "full_name", "role")}

    def create_user(self, username: str, password: str, full_name: str, role: str) -> dict:
        if role not in ("kasir", "admin"):
            raise ValueError("Role harus 'kasir' atau 'admin'.")
        try:
            with self._cursor(transactional=True) as cur:
                cur.execute(
                    """
                    INSERT INTO users (username, password_hash, full_name, role)
                    VALUES (%s, %s, %s, %s)
                    RETURNING id, username, full_name, role, created_at
                    """,
                    (username.strip(), hash_password(password), full_name.strip(), role),
                )
                return dict(cur.fetchone())
        except UniqueViolation as exc:
            raise DatabaseError(f"Username '{username}' sudah digunakan.") from exc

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
                f"SELECT id, sku, name, category, price, stock, is_active FROM products {where} ORDER BY category, name",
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
                "SELECT id, sku, name, category, price, stock, is_active FROM products WHERE id = %s",
                (product_id,),
            )
            row = cur.fetchone()
            return dict(row) if row else None

    def create_product(
        self, sku: str, name: str, category: str, price: Decimal | int | str, stock: int
    ) -> dict:
        data = _validate_product(sku, name, category, price, stock)
        try:
            with self._cursor(transactional=True) as cur:
                cur.execute(
                    """
                    INSERT INTO products (sku, name, category, price, stock)
                    VALUES (%s, %s, %s, %s, %s)
                    RETURNING id, sku, name, category, price, stock, is_active
                    """,
                    data,
                )
                return dict(cur.fetchone())
        except UniqueViolation as exc:
            raise DatabaseError(f"SKU '{data[0]}' sudah terdaftar.") from exc

    def update_product(
        self, product_id: int, sku: str, name: str, category: str, price: Decimal | int | str, stock: int
    ) -> dict:
        data = _validate_product(sku, name, category, price, stock)
        try:
            with self._cursor(transactional=True) as cur:
                cur.execute(
                    """
                    UPDATE products
                    SET sku = %s, name = %s, category = %s, price = %s, stock = %s, updated_at = NOW()
                    WHERE id = %s
                    RETURNING id, sku, name, category, price, stock, is_active
                    """,
                    (*data, product_id),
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
                    (invoice_number, user_id, subtotal, tax_rate, tax_amount, total, cash_received, change_amount)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id, invoice_number, user_id, subtotal, tax_rate,
                          tax_amount, total, cash_received, change_amount, created_at
                """,
                (invoice, user_id, subtotal, tax_dec, tax_amount, total, cash_dec, change_amount),
            )
            tx = dict(cur.fetchone())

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

    # --- Laporan Harian ---

    def get_daily_report(self, target_date: date | None = None) -> dict:
        report_date = target_date or date.today()
        start_dt = datetime.combine(report_date, time.min).astimezone()
        end_dt = start_dt + timedelta(days=1)

        with self._cursor() as cur:
            cur.execute(
                """
                SELECT COUNT(id) AS transaction_count,
                       COALESCE(SUM(subtotal), 0) AS total_subtotal,
                       COALESCE(SUM(tax_amount), 0) AS total_tax,
                       COALESCE(SUM(total), 0) AS total_revenue
                FROM transactions
                WHERE created_at >= %s AND created_at < %s
                """,
                (start_dt, end_dt),
            )
            summary = dict(cur.fetchone())

            cur.execute(
                """
                SELECT COALESCE(SUM(ti.quantity), 0) AS total_items_sold
                FROM transaction_items ti
                JOIN transactions t ON t.id = ti.transaction_id
                WHERE t.created_at >= %s AND t.created_at < %s
                """,
                (start_dt, end_dt),
            )
            total_items = int(cur.fetchone()["total_items_sold"])

            cur.execute(
                """
                SELECT t.id, t.invoice_number, t.created_at, u.full_name AS cashier_name,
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
                WHERE t.created_at >= %s AND t.created_at < %s
                GROUP BY ti.product_name
                ORDER BY qty_sold DESC, revenue DESC
                """,
                (start_dt, end_dt),
            )
            top_products = [dict(r) for r in cur.fetchall()]

        return {
            "date": report_date,
            "transaction_count": int(summary["transaction_count"]),
            "total_items_sold": total_items,
            "total_subtotal": round_rupiah(summary["total_subtotal"]),
            "total_tax": round_rupiah(summary["total_tax"]),
            "total_revenue": round_rupiah(summary["total_revenue"]),
            "transactions": transactions,
            "top_products": top_products,
        }
