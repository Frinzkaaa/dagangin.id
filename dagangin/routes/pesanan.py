"""Route monitoring pesanan (Orders) & update status selesai/batal."""

from __future__ import annotations

from flask import Flask, flash, redirect, render_template, request, url_for

from dagangin.db import DatabaseError
from dagangin.routes import get_db, login_required


def register(app: Flask) -> None:
    @app.get("/pesanan")
    @login_required("pesanan")
    def pesanan():
        status_filter = request.args.get("status", "all").strip() or "all"
        if status_filter not in ("all", "in_progress", "completed", "cancelled"):
            status_filter = "all"
        search = request.args.get("q", "").strip()
        db = get_db()
        if hasattr(db, "list_orders_with_counts"):
            orders, counts = db.list_orders_with_counts(status=status_filter, search=search)
        else:
            orders = db.list_orders(status=status_filter, search=search)
            counts = db.count_orders_by_status()
        return render_template(
            "pesanan.html",
            orders=orders,
            counts=counts,
            status_filter=status_filter,
            search=search,
        )

    @app.post("/pesanan/<int:tx_id>/status")
    @login_required("pesanan")
    def pesanan_update_status(tx_id: int):
        new_status = request.form.get("status", "").strip()
        current_filter = request.form.get("current_filter", "all").strip() or "all"
        try:
            updated = get_db().update_order_status(tx_id, new_status)
            if new_status == "completed":
                flash(f"Pesanan #{updated['invoice_number']} ditandai selesai.", "success")
            elif new_status == "cancelled":
                flash(f"Pesanan #{updated['invoice_number']} dibatalkan & stok dikembalikan.", "info")
        except (ValueError, DatabaseError) as exc:
            flash(str(exc), "error")
        except Exception as exc:
            flash(f"Gagal memperbarui status pesanan: {exc}", "error")
        return redirect(url_for("pesanan", status=current_filter))
