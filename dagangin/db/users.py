"""Operasi database untuk autentikasi, karyawan, dan hak akses (RBAC)."""

from __future__ import annotations

from psycopg.errors import UniqueViolation

from dagangin.db.connection import DatabaseError, parse_permissions
from dagangin.logic import hash_password, verify_password


class UsersMixin:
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
                cur.execute("UPDATE users SET is_active = FALSE WHERE id = %s RETURNING id", (user_id,))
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
