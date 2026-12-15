"""Route manajemen karyawan & hak akses login (RBAC)."""

from __future__ import annotations

from flask import Flask, flash, redirect, render_template, request, session, url_for

from dagangin.db import ALL_PERMISSIONS, ROLE_DEFAULT_PERMISSIONS, DatabaseError, parse_permissions
from dagangin.routes import get_db, login_required


def register(app: Flask) -> None:
    @app.get("/karyawan")
    @login_required("karyawan")
    def karyawan():
        search = request.args.get("q", "").strip()
        role_filter = request.args.get("role", "all").strip() or "all"

        # 1 query saja: filter pencarian & role dilakukan di memori.
        all_users = get_db().list_users()
        term = search.lower()
        filtered = []
        for u in all_users:
            if role_filter != "all" and u["role"] != role_filter:
                continue
            if term and not (term in u["full_name"].lower() or term in u["username"].lower()):
                continue
            parts = u["full_name"].strip().split()
            u["initials"] = "".join(p[0].upper() for p in parts[:2]) or "U"
            filtered.append(u)

        stats = {
            "total": len(all_users),
            "active": sum(1 for u in all_users if u["is_active"]),
            "admin_manager": sum(1 for u in all_users if u["role"] in ("admin", "manager")),
            "kasir": sum(1 for u in all_users if u["role"] == "kasir"),
        }
        return render_template(
            "karyawan.html",
            employees=filtered,
            stats=stats,
            search=search,
            role_filter=role_filter,
            all_permissions=ALL_PERMISSIONS,
            role_defaults={k: list(v) for k, v in ROLE_DEFAULT_PERMISSIONS.items()},
        )

    @app.post("/karyawan/simpan")
    @login_required("karyawan")
    def karyawan_simpan():
        user_id = request.form.get("user_id", "").strip()
        full_name = request.form.get("full_name", "").strip()
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        role = request.form.get("role", "kasir").strip()
        selected_perms = request.form.getlist("permissions")
        is_active = request.form.get("is_active", "1") == "1"

        db = get_db()
        try:
            if user_id:
                uid = int(user_id)
                if uid == session["user"]["id"]:
                    if not is_active:
                        raise ValueError("Anda tidak dapat menonaktifkan akun sendiri.")
                    if "karyawan" not in selected_perms:
                        selected_perms.append("karyawan")
                updated = db.update_user(
                    uid, username, full_name, role, selected_perms, password=password, is_active=is_active
                )
                if uid == session["user"]["id"]:
                    session["user"] = {
                        "id": updated["id"],
                        "username": updated["username"],
                        "full_name": updated["full_name"],
                        "role": updated["role"],
                        "permissions": parse_permissions(updated["permissions"], updated["role"]),
                    }
                flash(f"Karyawan '{full_name}' berhasil diperbarui.", "success")
            else:
                db.create_user(
                    username, password, full_name, role, permissions=selected_perms, is_active=is_active
                )
                flash(f"Karyawan '{full_name}' berhasil ditambahkan.", "success")
        except (ValueError, DatabaseError) as exc:
            flash(str(exc), "error")
        except Exception as exc:
            flash(f"Error database: {exc}", "error")
        return redirect(url_for("karyawan"))

    @app.post("/karyawan/<int:user_id>/toggle")
    @login_required("karyawan")
    def karyawan_toggle(user_id: int):
        if user_id == session["user"]["id"]:
            flash("Anda tidak dapat menonaktifkan akun yang sedang dipakai.", "error")
            return redirect(url_for("karyawan"))
        db = get_db()
        target = db.get_user(user_id)
        if not target:
            flash("Karyawan tidak ditemukan.", "error")
            return redirect(url_for("karyawan"))
        new_state = not target["is_active"]
        db.set_user_active(user_id, new_state)
        flash(
            f"Akun '{target['full_name']}' {'diaktifkan' if new_state else 'dinonaktifkan'}.",
            "success" if new_state else "info",
        )
        return redirect(url_for("karyawan"))

    @app.post("/karyawan/<int:user_id>/hapus")
    @login_required("karyawan")
    def karyawan_hapus(user_id: int):
        if user_id == session["user"]["id"]:
            flash("Anda tidak dapat menghapus akun sendiri.", "error")
            return redirect(url_for("karyawan"))
        try:
            mode = get_db().delete_user(user_id)
            if mode == "deactivated":
                flash("Karyawan memiliki histori transaksi, sehingga akun dinonaktifkan agar laporan tetap utuh.", "info")
            else:
                flash("Karyawan berhasil dihapus.", "success")
        except Exception as exc:
            flash(f"Gagal menghapus karyawan: {exc}", "error")
        return redirect(url_for("karyawan"))
