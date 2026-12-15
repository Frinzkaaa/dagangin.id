"""Route manajemen pelanggan/member & klaim reward loyalitas."""

from __future__ import annotations

from flask import Flask, flash, redirect, render_template, request, session, url_for

from dagangin.db import DatabaseError
from dagangin.logic import evaluate_member_progress
from dagangin.routes import get_db, login_required


def register(app: Flask) -> None:
    @app.get("/pelanggan")
    @login_required("pelanggan")
    def pelanggan():
        search = request.args.get("q", "").strip()
        tier_filter = request.args.get("tier", "all").strip() or "all"
        raw_customers = get_db().list_customers(search=search)

        enriched = []
        for cust in raw_customers:
            prog = evaluate_member_progress(cust["total_spent"], cust["rewards_claimed"])
            parts = cust["name"].strip().split()
            cust["initials"] = "".join(p[0].upper() for p in parts[:2]) or "M"
            cust["progress"] = prog
            if tier_filter == "reward" and prog["rewards_available"] <= 0:
                continue
            if tier_filter in ("500000", "1000000", "3000000", "5000000", "max") and prog["group_key"] != tier_filter:
                continue
            enriched.append(cust)

        grouped = []
        for key in ("500000", "1000000", "3000000", "5000000", "max"):
            members = [c for c in enriched if c["progress"]["group_key"] == key]
            if members:
                grouped.append({"key": key, "members": members})

        return render_template(
            "pelanggan.html",
            grouped=grouped,
            total_members=len(raw_customers),
            search=search,
            tier_filter=tier_filter,
            selected_customer_id=session.get("selected_customer_id"),
        )

    @app.post("/pelanggan/simpan")
    @login_required("pelanggan")
    def pelanggan_simpan():
        customer_id = request.form.get("customer_id", "").strip()
        name = request.form.get("name", "").strip()
        phone = request.form.get("phone", "").strip()
        db = get_db()
        try:
            if customer_id:
                db.update_customer(int(customer_id), name, phone)
                flash(f"Member '{name}' berhasil diperbarui.", "success")
            else:
                db.create_customer(name, phone)
                flash(f"Member '{name}' berhasil ditambahkan.", "success")
        except (ValueError, DatabaseError) as exc:
            flash(str(exc), "error")
        except Exception as exc:
            flash(f"Error database: {exc}", "error")
        return redirect(url_for("pelanggan"))

    @app.post("/pelanggan/<int:customer_id>/hapus")
    @login_required("pelanggan")
    def pelanggan_hapus(customer_id: int):
        try:
            get_db().delete_customer(customer_id)
            if session.get("selected_customer_id") == customer_id:
                session.pop("selected_customer_id", None)
            flash("Member berhasil dihapus.", "success")
        except Exception as exc:
            flash(f"Gagal menghapus member: {exc}", "error")
        return redirect(url_for("pelanggan"))

    @app.post("/pelanggan/<int:customer_id>/klaim")
    @login_required("pelanggan")
    def pelanggan_klaim(customer_id: int):
        try:
            cust = get_db().claim_customer_reward(customer_id)
            flash(
                f"Reward Free 1 Kopi & 1 Makanan untuk '{cust['name']}' berhasil diklaim.",
                "success",
            )
        except (ValueError, DatabaseError) as exc:
            flash(str(exc), "error")
        except Exception as exc:
            flash(f"Gagal mengklaim reward: {exc}", "error")
        return redirect(url_for("pelanggan"))

    @app.post("/pelanggan/<int:customer_id>/pilih")
    @login_required()
    def pelanggan_pilih(customer_id: int):
        cust = get_db().get_customer(customer_id)
        if not cust:
            flash("Member tidak ditemukan.", "error")
            return redirect(url_for("pelanggan"))
        session["selected_customer_id"] = customer_id
        return redirect(url_for("kasir"))

    @app.post("/pelanggan/batal-pilih")
    @login_required()
    def pelanggan_batal_pilih():
        session.pop("selected_customer_id", None)
        return redirect(url_for("kasir"))
