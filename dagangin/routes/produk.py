"""Route kelola produk & stok."""

from __future__ import annotations

from flask import Flask, flash, redirect, render_template, request, url_for

from dagangin.db import DatabaseError
from dagangin.logic import parse_rupiah
from dagangin.routes import get_app_settings, get_db, login_required
from dagangin.services import save_product_photo


def register(app: Flask) -> None:
    @app.get("/produk")
    @login_required("produk")
    def produk():
        search = request.args.get("q", "").strip()
        category = request.args.get("category", "Semua").strip() or "Semua"
        status_filter = request.args.get("status", "Semua").strip() or "Semua"

        low_limit = get_app_settings()["low_stock_threshold"]
        # 1 query saja: filter pencarian, kategori, statistik, & alert dihitung di memori.
        all_products = get_db().list_products()

        term = search.lower()
        filtered = []
        cat_counts: dict[str, int] = {}
        for p in all_products:
            cat_counts[p["category"]] = cat_counts.get(p["category"], 0) + 1
            if category != "Semua" and p["category"] != category:
                continue
            if term and not (
                term in p["name"].lower()
                or term in p["sku"].lower()
                or term in p["category"].lower()
            ):
                continue
            stock = int(p["stock"])
            if status_filter == "in_stock" and stock <= low_limit:
                continue
            if status_filter == "low_stock" and not (0 < stock <= low_limit):
                continue
            if status_filter == "out_of_stock" and stock != 0:
                continue
            filtered.append(p)

        categories = sorted(cat_counts)
        category_summary = [{"name": k, "count": cat_counts[k]} for k in categories]
        stock_alerts = sorted(
            [p for p in all_products if int(p["stock"]) <= low_limit],
            key=lambda p: int(p["stock"]),
        )[:5]
        stats = {
            "total": len(all_products),
            "total_stock": sum(int(p["stock"]) for p in all_products),
            "low": sum(1 for p in all_products if 0 < int(p["stock"]) <= low_limit),
            "empty": sum(1 for p in all_products if int(p["stock"]) == 0),
        }
        return render_template(
            "produk.html",
            products=filtered,
            total_all=len(all_products),
            categories=categories,
            category_summary=category_summary,
            stock_alerts=stock_alerts,
            low_threshold=low_limit,
            selected_category=category,
            selected_status=status_filter,
            search=search,
            stats=stats,
        )

    @app.post("/produk/simpan")
    @login_required("produk")
    def produk_simpan():
        product_id = request.form.get("product_id", "").strip()
        sku = request.form.get("sku", "").strip()
        name = request.form.get("name", "").strip()
        category = request.form.get("category", "").strip() or "Umum"
        raw_price = request.form.get("price", "").strip()
        raw_stock = request.form.get("stock", "").strip()
        remove_photo = request.form.get("remove_photo") == "1"

        db = get_db()
        try:
            price = parse_rupiah(raw_price)
            if not raw_stock.isdigit():
                raise ValueError("Stok harus berupa angka bulat 0 atau lebih.")
            stock = int(raw_stock)
            uploaded_path = save_product_photo(request.files.get("photo"))

            if product_id:
                new_image = uploaded_path if uploaded_path else ("" if remove_photo else None)
                db.update_product(
                    int(product_id), sku, name, category, price, stock, image_path=new_image
                )
                flash(f"Produk '{name}' berhasil diperbarui.", "success")
            else:
                db.create_product(sku, name, category, price, stock, image_path=uploaded_path or "")
                flash(f"Produk '{name}' berhasil ditambahkan.", "success")
        except (ValueError, DatabaseError) as exc:
            flash(str(exc), "error")
        except Exception as exc:
            flash(f"Error database: {exc}", "error")
        return redirect(url_for("produk"))

    @app.post("/produk/<int:product_id>/hapus")
    @login_required("produk")
    def produk_hapus(product_id: int):
        try:
            mode = get_db().delete_product(product_id)
            if mode == "archived":
                flash("Produk pernah masuk transaksi, sehingga diarsipkan agar histori laporan tetap utuh.", "info")
            else:
                flash("Produk berhasil dihapus.", "success")
        except Exception as exc:
            flash(f"Gagal menghapus produk: {exc}", "error")
        return redirect(url_for("produk"))
