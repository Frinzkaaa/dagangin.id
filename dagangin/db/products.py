"""Operasi database untuk katalog produk & kategori."""

from __future__ import annotations

from decimal import Decimal

from psycopg.errors import UniqueViolation

from dagangin.db.connection import DatabaseError
from dagangin.logic import round_rupiah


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


class ProductsMixin:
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

    def get_products_by_ids(self, product_ids: list[int]) -> dict[int, dict]:
        if not product_ids:
            return {}
        with self._cursor() as cur:
            cur.execute(
                "SELECT id, sku, name, category, price, stock, image_path, is_active FROM products WHERE id = ANY(%s)",
                (product_ids,),
            )
            return {r["id"]: dict(r) for r in cur.fetchall()}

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
