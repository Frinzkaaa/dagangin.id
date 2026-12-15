"""Operasi database untuk transaksi POS (ACID) & monitoring pesanan."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

import psycopg

from dagangin.db.connection import DatabaseError, INVOICE_LOCK_KEY
from dagangin.logic import TAX_RATE, calculate_change, calculate_totals, round_rupiah


class OrdersMixin:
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

            cur.executemany(
                """
                INSERT INTO transaction_items
                    (transaction_id, product_id, product_name, unit_price, quantity, line_total)
                VALUES (%s, %s, %s, %s, %s, %s)
                """,
                [
                    (tx["id"], i["product_id"], i["product_name"], i["unit_price"], i["quantity"], i["line_total"])
                    for i in items
                ],
            )
            cur.executemany(
                "UPDATE products SET stock = stock - %s, updated_at = NOW() WHERE id = %s",
                [(i["quantity"], i["product_id"]) for i in items],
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

    def _fetch_orders(
        self, cur: psycopg.Cursor, status: str = "all", search: str = "", limit: int = 60
    ) -> list[dict]:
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

    def _fetch_order_counts(self, cur: psycopg.Cursor) -> dict[str, int]:
        counts = {"all": 0, "in_progress": 0, "completed": 0, "cancelled": 0}
        cur.execute("SELECT status, COUNT(*) AS cnt FROM transactions GROUP BY status")
        for row in cur.fetchall():
            st = row["status"]
            if st in counts:
                counts[st] = int(row["cnt"])
                counts["all"] += int(row["cnt"])
        return counts

    def list_orders(self, status: str = "all", search: str = "", limit: int = 60) -> list[dict]:
        with self._cursor() as cur:
            return self._fetch_orders(cur, status=status, search=search, limit=limit)

    def count_orders_by_status(self) -> dict[str, int]:
        with self._cursor() as cur:
            return self._fetch_order_counts(cur)

    def list_orders_with_counts(
        self, status: str = "all", search: str = "", limit: int = 60
    ) -> tuple[list[dict], dict[str, int]]:
        with self._cursor() as cur:
            return self._fetch_orders(cur, status=status, search=search, limit=limit), self._fetch_order_counts(cur)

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
                restock_rows = [(item["quantity"], item["product_id"]) for item in cur.fetchall()]
                if restock_rows:
                    cur.executemany(
                        "UPDATE products SET stock = stock + %s, updated_at = NOW() WHERE id = %s",
                        restock_rows,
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
