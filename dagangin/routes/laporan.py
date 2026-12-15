"""Route ringkasan penjualan (/laporan), pusat laporan (/reports), & ekspor."""

from __future__ import annotations

from datetime import date, timedelta

from flask import Flask, render_template, request, send_file

from dagangin.routes import get_app_settings, get_db, login_required, parse_date_arg, parse_period_arg
from dagangin.services import (
    save_daily_report_csv,
    save_daily_report_docx,
    save_daily_report_pdf,
    save_full_report_csv,
    save_full_report_docx,
    save_full_report_pdf,
)


def register(app: Flask) -> None:
    @app.get("/laporan")
    @login_required("laporan")
    def laporan():
        selected = parse_date_arg(request.args.get("date"))
        period = parse_period_arg(request.args.get("period"))
        report = get_db().get_sales_report(period, selected)
        tx_count = report["transaction_count"]
        avg_order = int(report["total_revenue"] / tx_count) if tx_count else 0
        series = report["series"]
        max_rev = max((pt["revenue"] for pt in series), default=0)
        max_qty = max((int(p["qty_sold"]) for p in report["top_products"]), default=1)
        return render_template(
            "laporan.html",
            report=report,
            period=period,
            series=series,
            max_rev=max_rev,
            max_qty=max_qty,
            avg_order=avg_order,
            selected_date=selected.strftime("%Y-%m-%d"),
            prev_date=(selected - timedelta(days=1)).strftime("%Y-%m-%d"),
            next_date=(selected + timedelta(days=1)).strftime("%Y-%m-%d"),
            today_date=date.today().strftime("%Y-%m-%d"),
        )

    @app.get("/laporan/ekspor.<ext>")
    @login_required("laporan")
    def laporan_ekspor(ext: str):
        exporters = {
            "pdf": save_daily_report_pdf,
            "csv": save_daily_report_csv,
            "docx": save_daily_report_docx,
        }
        if ext not in exporters:
            return "Format tidak didukung.", 400
        selected = parse_date_arg(request.args.get("date"))
        period = parse_period_arg(request.args.get("period"))
        report = get_db().get_sales_report(period, selected)
        path = exporters[ext](report, settings=get_app_settings())
        return send_file(path, as_attachment=True, download_name=path.name)

    @app.get("/reports")
    @login_required("reports")
    def reports():
        selected = parse_date_arg(request.args.get("date"))
        period = parse_period_arg(request.args.get("period"))
        active_tab = request.args.get("tab", "sales").strip() or "sales"
        if active_tab not in ("sales", "inventory", "orders", "cashiers", "members"):
            active_tab = "sales"
        data = get_db().get_comprehensive_report(period, selected)
        return render_template(
            "reports.html",
            data=data,
            period=period,
            active_tab=active_tab,
            selected_date=selected.strftime("%Y-%m-%d"),
            prev_date=(selected - timedelta(days=1)).strftime("%Y-%m-%d"),
            next_date=(selected + timedelta(days=1)).strftime("%Y-%m-%d"),
            today_date=date.today().strftime("%Y-%m-%d"),
        )

    @app.get("/reports/ekspor.<ext>")
    @login_required("reports")
    def reports_ekspor(ext: str):
        exporters = {
            "pdf": save_full_report_pdf,
            "csv": save_full_report_csv,
            "docx": save_full_report_docx,
        }
        if ext not in exporters:
            return "Format tidak didukung.", 400
        selected = parse_date_arg(request.args.get("date"))
        period = parse_period_arg(request.args.get("period"))
        data = get_db().get_comprehensive_report(period, selected)
        path = exporters[ext](data, settings=get_app_settings())
        return send_file(path, as_attachment=True, download_name=path.name)
