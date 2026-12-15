"""Operasi database untuk pelanggan/member & klaim reward loyalitas."""

from __future__ import annotations

from psycopg.errors import UniqueViolation

from dagangin.db.connection import DatabaseError
from dagangin.logic import evaluate_member_progress


class CustomersMixin:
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
