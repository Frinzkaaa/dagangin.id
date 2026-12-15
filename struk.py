from __future__ import annotations

import csv
from datetime import datetime
import io
import os
from pathlib import Path
from xml.sax.saxutils import escape as xml_escape
import zipfile

from logic import format_rupiah

BASE_DIR = Path(__file__).resolve().parent
_OUTPUT_BASE = Path("/tmp/dagangin") if os.getenv("VERCEL") else BASE_DIR
RECEIPTS_DIR = _OUTPUT_BASE / "receipts"
REPORTS_DIR = _OUTPUT_BASE / "reports"
RECEIPT_WIDTH = 42


def _store_info(settings: dict | None = None) -> tuple[str, str, str, str]:
    if settings:
        return (
            str(settings.get("store_name") or "DAGANGIN F&B POS"),
            str(settings.get("store_address") or ""),
            str(settings.get("store_phone") or ""),
            str(settings.get("store_tagline") or ""),
        )
    return (
        os.getenv("STORE_NAME", "DAGANGIN F&B POS"),
        os.getenv("STORE_ADDRESS", "Jl. Contoh UMKM No. 10, Indonesia"),
        os.getenv("STORE_PHONE", "Telp: 0812-0000-0000"),
        "",
    )


def _row(left: str, right: str, width: int = RECEIPT_WIDTH) -> str:
    gap = max(1, width - len(left) - len(right))
    return f"{left}{' ' * gap}{right}"


def _fmt_dt(value: datetime | str, fmt: str = "%d/%m/%Y %H:%M:%S") -> str:
    if isinstance(value, datetime):
        return (value.astimezone() if value.tzinfo else value).strftime(fmt)
    return str(value)


def render_receipt_text(tx: dict, settings: dict | None = None) -> str:
    name, addr, phone, tagline = _store_info(settings)
    show_cashier = settings.get("receipt_show_cashier", True) if settings else True
    show_customer = settings.get("receipt_show_customer", True) if settings else True
    footer_text = (settings.get("receipt_footer") if settings else None) or "Terima kasih telah berbelanja!"
    sep, dash = "=" * RECEIPT_WIDTH, "-" * RECEIPT_WIDTH
    tax_pct = int(round(float(tx.get("tax_rate", 0.10)) * 100))

    lines = [sep, name.center(RECEIPT_WIDTH)]
    if tagline:
        lines.append(tagline[:RECEIPT_WIDTH].center(RECEIPT_WIDTH))
    if addr:
        lines.append(addr[:RECEIPT_WIDTH].center(RECEIPT_WIDTH))
    if phone:
        lines.append(phone[:RECEIPT_WIDTH].center(RECEIPT_WIDTH))
    lines.extend([
        sep,
        _row("No. Struk", str(tx["invoice_number"])),
        _row("Tanggal", _fmt_dt(tx["created_at"])),
    ])
    if show_cashier:
        lines.append(_row("Kasir", str(tx.get("cashier_name", "-"))))
    if show_customer and tx.get("customer_name"):
        lines.append(_row("Pelanggan", str(tx["customer_name"])[:28]))
    if show_customer and tx.get("order_type"):
        layanan = str(tx["order_type"])
        if tx.get("table_number"):
            layanan = f"{layanan} (Meja {tx['table_number']})"
        lines.append(_row("Layanan", layanan[:28]))
    if tx.get("payment_method"):
        lines.append(_row("Pembayaran", str(tx["payment_method"])))
    if tx.get("note"):
        lines.append(_row("Catatan", str(tx["note"])[:28]))
    lines.append(dash)
    for item in tx.get("items", []):
        lines.append(str(item["product_name"])[:RECEIPT_WIDTH])
        lines.append(
            _row(
                f"  {int(item['quantity'])} x {format_rupiah(item['unit_price'])}",
                format_rupiah(item["line_total"]),
            )
        )

    pay_label = str(tx.get("payment_method") or "Tunai")
    lines += [
        dash,
        _row("Subtotal", format_rupiah(tx["subtotal"])),
        _row(f"Pajak ({tax_pct}%)", format_rupiah(tx["tax_amount"])),
        _row("TOTAL", format_rupiah(tx["total"])),
        dash,
        _row(pay_label, format_rupiah(tx["cash_received"])),
        _row("Kembalian", format_rupiah(tx["change_amount"])),
        sep,
    ]
    for f_line in footer_text.splitlines():
        if f_line.strip():
            lines.append(f_line.strip()[:RECEIPT_WIDTH].center(RECEIPT_WIDTH))
    lines.append(sep)
    return "\n".join(lines) + "\n"


def _report_slug(report: dict) -> str:
    period = report.get("period", "day")
    date_part = report["date"].strftime("%Y-%m-%d")
    return f"laporan-{date_part}" if period == "day" else f"laporan-{period}-{date_part}"


def _report_period_text(report: dict) -> str:
    return str(report.get("range_label") or report["date"].strftime("%d/%m/%Y"))


def render_daily_report_text(report: dict, settings: dict | None = None) -> str:
    store_name, _, _, _ = _store_info(settings)
    sep, dash = "=" * 62, "-" * 62
    lines = [
        sep,
        f"LAPORAN PENJUALAN - {store_name}",
        f"Periode: {_report_period_text(report)}",
        sep,
        _row("Jumlah Transaksi", str(report["transaction_count"]), 62),
        _row("Total Item Terjual", str(report["total_items_sold"]), 62),
        _row("Total Subtotal", format_rupiah(report["total_subtotal"]), 62),
        _row("Total Pajak (10%)", format_rupiah(report["total_tax"]), 62),
        _row("TOTAL PENJUALAN", format_rupiah(report["total_revenue"]), 62),
        dash,
        "DAFTAR TRANSAKSI:",
    ]
    if not report["transactions"]:
        lines.append("  (Belum ada transaksi)")
    else:
        for tx in report["transactions"]:
            jam = _fmt_dt(tx["created_at"], "%H:%M")
            left = f"  #{tx['invoice_number']} | {jam} | {tx['cashier_name']} ({tx.get('item_count', '-')} item)"
            lines.append(_row(left, format_rupiah(tx["total"]), 62))

    lines += [dash, "PRODUK TERLARIS:"]
    if not report["top_products"]:
        lines.append("  (Belum ada data produk)")
    else:
        for i, p in enumerate(report["top_products"], 1):
            lines.append(_row(f"  {i}. {p['product_name']} ({p['qty_sold']} pcs)", format_rupiah(p["revenue"]), 62))

    lines.append(sep)
    return "\n".join(lines) + "\n"


# --- Builder PDF & DOCX (stdlib only) ---


def _build_pdf(lines: list[str], page_width: int = 270) -> bytes:
    """Bangun PDF 1.4 monospace (Courier) minimal tanpa dependensi eksternal."""
    height = max(240, 50 + len(lines) * 12)
    ops = ["BT", "/F1 9 Tf", "12 TL", f"20 {height - 22} Td"]
    for idx, line in enumerate(lines):
        safe = line.encode("latin-1", "replace").decode("latin-1")
        safe = safe.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        ops.append(f"({safe}) Tj" if idx == 0 else f"T* ({safe}) Tj")
    ops.append("ET")
    stream = ("\n".join(ops) + "\n").encode("latin-1")

    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {page_width} {height}] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>".encode(),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier >>",
        f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"endstream",
    ]

    buf = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = []
    for num, body in enumerate(objs, 1):
        offsets.append(len(buf))
        buf += f"{num} 0 obj\n".encode() + body + b"\nendobj\n"

    xref = len(buf)
    buf += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    for off in offsets:
        buf += f"{off:010d} 00000 n \n".encode()
    buf += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(buf)


def _docx_paragraph(text: str, bold: bool = False, size_half_pt: int = 22) -> str:
    rpr = f"<w:rPr>{'<w:b/>' if bold else ''}<w:sz w:val=\"{size_half_pt}\"/></w:rPr>"
    return f"<w:p><w:r>{rpr}<w:t xml:space=\"preserve\">{xml_escape(text)}</w:t></w:r></w:p>"


def _docx_table(headers: list[str], rows: list[list[str]]) -> str:
    def cell(text: str, bold: bool = False) -> str:
        return f"<w:tc>{_docx_paragraph(text, bold=bold, size_half_pt=20)}</w:tc>"

    borders = (
        '<w:tblPr><w:tblBorders>'
        '<w:top w:val="single" w:sz="4" w:color="CBD5E1"/>'
        '<w:bottom w:val="single" w:sz="4" w:color="CBD5E1"/>'
        '<w:insideH w:val="single" w:sz="4" w:color="E2E8F0"/>'
        '</w:tblBorders></w:tblPr>'
    )
    head_row = "<w:tr>" + "".join(cell(h, bold=True) for h in headers) + "</w:tr>"
    body_rows = "".join("<w:tr>" + "".join(cell(str(v)) for v in row) + "</w:tr>" for row in rows)
    return f"<w:tbl>{borders}{head_row}{body_rows}</w:tbl>"


def _build_docx(body_xml: str) -> bytes:
    """Bangun file OpenXML .docx valid (bisa dibuka di Word, LibreOffice, & Google Docs)."""
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        "</Types>"
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="word/document.xml"/>'
        "</Relationships>"
    )
    document = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{body_xml}<w:sectPr/></w:body></w:document>"
    )

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", rels)
        zf.writestr("word/document.xml", document)
    return buf.getvalue()


# --- Ekspor Struk (PDF & DOCX) ---


def save_receipt_pdf(
    tx: dict, output_dir: Path | str | None = None, settings: dict | None = None
) -> Path:
    folder = Path(output_dir) if output_dir else RECEIPTS_DIR
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{tx['invoice_number']}.pdf"
    path.write_bytes(_build_pdf(render_receipt_text(tx, settings=settings).splitlines(), page_width=270))
    return path


def save_receipt_docx(
    tx: dict, output_dir: Path | str | None = None, settings: dict | None = None
) -> Path:
    folder = Path(output_dir) if output_dir else RECEIPTS_DIR
    folder.mkdir(parents=True, exist_ok=True)
    store_name, store_addr, store_phone, _ = _store_info(settings)
    tax_pct = int(round(float(tx.get("tax_rate", 0.10)) * 100))

    parts = [
        _docx_paragraph(store_name, bold=True, size_half_pt=28),
        _docx_paragraph(f"{store_addr} | {store_phone}", size_half_pt=18),
        _docx_paragraph(f"No. Struk: {tx['invoice_number']}  |  Tanggal: {_fmt_dt(tx['created_at'])}  |  Kasir: {tx.get('cashier_name', '-')}", size_half_pt=20),
        _docx_table(
            ["Menu", "Qty", "Harga", "Subtotal"],
            [
                [
                    str(i["product_name"]),
                    str(int(i["quantity"])),
                    format_rupiah(i["unit_price"]),
                    format_rupiah(i["line_total"]),
                ]
                for i in tx.get("items", [])
            ],
        ),
        _docx_paragraph(f"Subtotal: {format_rupiah(tx['subtotal'])}", size_half_pt=20),
        _docx_paragraph(f"Pajak ({tax_pct}%): {format_rupiah(tx['tax_amount'])}", size_half_pt=20),
        _docx_paragraph(f"TOTAL: {format_rupiah(tx['total'])}", bold=True, size_half_pt=24),
        _docx_paragraph(f"Tunai: {format_rupiah(tx['cash_received'])}  |  Kembalian: {format_rupiah(tx['change_amount'])}", size_half_pt=20),
    ]
    path = folder / f"{tx['invoice_number']}.docx"
    path.write_bytes(_build_docx("".join(parts)))
    return path


# --- Ekspor Laporan Harian (PDF, CSV, DOCX) ---


def save_daily_report_pdf(
    report: dict, output_dir: Path | str | None = None, settings: dict | None = None
) -> Path:
    folder = Path(output_dir) if output_dir else REPORTS_DIR
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{_report_slug(report)}.pdf"
    path.write_bytes(_build_pdf(render_daily_report_text(report, settings=settings).splitlines(), page_width=420))
    return path


def save_daily_report_csv(report: dict, output_dir: Path | str | None = None) -> Path:
    folder = Path(output_dir) if output_dir else REPORTS_DIR
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{_report_slug(report)}.csv"

    with path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(["Laporan Penjualan", _report_period_text(report)])
        writer.writerow(["Total Penjualan", int(report["total_revenue"])])
        writer.writerow(["Jumlah Transaksi", report["transaction_count"]])
        writer.writerow(["Item Terjual", report["total_items_sold"]])
        writer.writerow(["Total Pajak (10%)", int(report["total_tax"])])
        writer.writerow([])
        writer.writerow(["No. Transaksi", "Jam", "Kasir", "Item", "Total"])
        for tx in report["transactions"]:
            writer.writerow([
                tx["invoice_number"],
                _fmt_dt(tx["created_at"], "%H:%M"),
                tx["cashier_name"],
                tx.get("item_count", 0),
                int(tx["total"]),
            ])
        writer.writerow([])
        writer.writerow(["Produk Terlaris", "Qty Terjual", "Pendapatan"])
        for prod in report["top_products"]:
            writer.writerow([prod["product_name"], prod["qty_sold"], int(prod["revenue"])])
    return path


def save_daily_report_docx(
    report: dict, output_dir: Path | str | None = None, settings: dict | None = None
) -> Path:
    folder = Path(output_dir) if output_dir else REPORTS_DIR
    folder.mkdir(parents=True, exist_ok=True)
    store_name, _, _, _ = _store_info(settings)
    date_label = _report_period_text(report)

    tx_rows = [
        [
            f"#{tx['invoice_number']}",
            _fmt_dt(tx["created_at"], "%H:%M"),
            str(tx["cashier_name"]),
            str(tx.get("item_count", 0)),
            format_rupiah(tx["total"]),
        ]
        for tx in report["transactions"]
    ] or [["Belum ada transaksi", "-", "-", "-", "-"]]

    parts = [
        _docx_paragraph(f"Laporan Penjualan Harian — {store_name}", bold=True, size_half_pt=28),
        _docx_paragraph(f"Tanggal: {date_label}", size_half_pt=20),
        _docx_paragraph(
            f"Total Penjualan: {format_rupiah(report['total_revenue'])}  |  "
            f"Jumlah Transaksi: {report['transaction_count']}  |  "
            f"Item Terjual: {report['total_items_sold']}  |  "
            f"Pajak (10%): {format_rupiah(report['total_tax'])}",
            bold=True,
            size_half_pt=20,
        ),
        _docx_paragraph("Daftar Transaksi", bold=True, size_half_pt=24),
        _docx_table(["No. Transaksi", "Jam", "Kasir", "Item", "Total"], tx_rows),
    ]

    if report["top_products"]:
        parts.append(_docx_paragraph("Produk Terlaris", bold=True, size_half_pt=24))
        parts.append(
            _docx_table(
                ["Produk", "Qty Terjual", "Pendapatan"],
                [
                    [str(p["product_name"]), str(p["qty_sold"]), format_rupiah(p["revenue"])]
                    for p in report["top_products"]
                ],
            )
        )

    path = folder / f"{_report_slug(report)}.docx"
    path.write_bytes(_build_docx("".join(parts)))
    return path


# --- Ekspor Laporan Komprehensif (Penjualan, Stok, Pembatalan, Kasir, Member) ---


def _full_slug(data: dict) -> str:
    sales = data["sales"]
    period = sales.get("period", "day")
    date_part = sales["date"].strftime("%Y-%m-%d")
    return f"laporan-lengkap-{period}-{date_part}"


def render_full_report_text(data: dict, settings: dict | None = None) -> str:
    store_name, _, _, _ = _store_info(settings)
    sales = data["sales"]
    os_ = data["order_stats"]
    inv = data["inventory_summary"]
    sep, dash = "=" * 64, "-" * 64

    lines = [
        sep,
        f"LAPORAN LENGKAP POS - {store_name}",
        f"Periode: {_report_period_text(sales)}",
        sep,
        "[1] RINGKASAN PENJUALAN",
        _row("  Penjualan Bersih (Subtotal)", format_rupiah(sales["total_subtotal"]), 64),
        _row("  Pajak Terkumpul (10%)", format_rupiah(sales["total_tax"]), 64),
        _row("  Total Pendapatan", format_rupiah(sales["total_revenue"]), 64),
        _row("  Transaksi Valid", str(sales["transaction_count"]), 64),
        _row("  Item Terjual", str(sales["total_items_sold"]), 64),
        dash,
        "[2] METODE PEMBAYARAN",
    ]
    for p in data["payment_breakdown"] or []:
        lines.append(_row(f"  {p['method']} ({p['tx_count']} trx)", format_rupiah(p["revenue"]), 64))
    if not data["payment_breakdown"]:
        lines.append("  (Belum ada data)")

    lines += [
        dash,
        "[3] STATUS PESANAN & PEMBATALAN",
        _row("  Total Pesanan", str(os_["total_all"]), 64),
        _row("  Selesai", f"{os_['completed']['count']} ({format_rupiah(os_['completed']['amount'])})", 64),
        _row("  Sedang Dibuat", f"{os_['in_progress']['count']} ({format_rupiah(os_['in_progress']['amount'])})", 64),
        _row("  Dibatalkan / Dikembalikan", f"{os_['cancelled']['count']} ({os_['cancel_rate']}% | {format_rupiah(os_['cancelled']['amount'])})", 64),
        dash,
        "[4] RINGKASAN STOK & INVENTARIS",
        _row("  Total SKU Aktif", str(inv["total_sku"]), 64),
        _row("  Total Unit Stok", str(inv["total_units"]), 64),
        _row("  Nilai Aset Stok", format_rupiah(inv["total_valuation"]), 64),
        _row("  Stok Menipis / Habis", f"{inv['low_count']} menipis | {inv['empty_count']} habis", 64),
        dash,
        "[5] PERFORMA KASIR (Z-REPORT)",
    ]
    for c in data["cashier_performance"]:
        lines.append(
            _row(
                f"  {c['cashier_name']} ({c['valid_count']} ok, {c['cancelled_count']} batal)",
                format_rupiah(c["total_sales"]),
                64,
            )
        )
    lines.append(sep)
    return "\n".join(lines) + "\n"


def save_full_report_pdf(
    data: dict, output_dir: Path | str | None = None, settings: dict | None = None
) -> Path:
    folder = Path(output_dir) if output_dir else REPORTS_DIR
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{_full_slug(data)}.pdf"
    path.write_bytes(_build_pdf(render_full_report_text(data, settings=settings).splitlines(), page_width=440))
    return path


def save_full_report_csv(data: dict, output_dir: Path | str | None = None) -> Path:
    folder = Path(output_dir) if output_dir else REPORTS_DIR
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{_full_slug(data)}.csv"
    sales = data["sales"]
    os_ = data["order_stats"]
    inv = data["inventory_summary"]

    with path.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["LAPORAN LENGKAP POS", _report_period_text(sales)])
        w.writerow(["Penjualan Bersih", int(sales["total_subtotal"])])
        w.writerow(["Pajak (10%)", int(sales["total_tax"])])
        w.writerow(["Total Pendapatan", int(sales["total_revenue"])])
        w.writerow(["Pesanan Selesai", os_["completed"]["count"], int(os_["completed"]["amount"])])
        w.writerow(["Pesanan Sedang Dibuat", os_["in_progress"]["count"], int(os_["in_progress"]["amount"])])
        w.writerow(["Pesanan Dibatalkan", os_["cancelled"]["count"], int(os_["cancelled"]["amount"]), f"{os_['cancel_rate']}%"])
        w.writerow([])

        w.writerow(["METODE PEMBAYARAN", "Transaksi", "Total"])
        for p in data["payment_breakdown"]:
            w.writerow([p["method"], p["tx_count"], int(p["revenue"])])
        w.writerow([])

        w.writerow(["STOK & INVENTARIS", "Total SKU", inv["total_sku"], "Total Nilai", int(inv["total_valuation"])])
        w.writerow(["SKU", "Produk", "Kategori", "Harga", "Stok", "Nilai Stok", "Terjual di Periode"])
        for item in data["inventory_items"]:
            w.writerow([item["sku"], item["name"], item["category"], int(item["price"]), item["stock"], int(item["stock_value"]), item["period_sold"]])
        w.writerow([])

        w.writerow(["PERFORMA KASIR", "Valid", "Dibatalkan", "Tunai", "Non-Tunai", "Total"])
        for c in data["cashier_performance"]:
            w.writerow([c["cashier_name"], c["valid_count"], c["cancelled_count"], int(c["cash_total"]), int(c["non_cash_total"]), int(c["total_sales"])])
        w.writerow([])

        w.writerow(["PESANAN DIBATALKAN", "Waktu", "Kasir", "Pelanggan", "Metode", "Nominal"])
        for tx in data["cancelled_orders"]:
            w.writerow([tx["invoice_number"], _fmt_dt(tx["created_at"], "%d/%m/%Y %H:%M"), tx["cashier_name"], tx.get("customer_name") or "-", tx.get("payment_method") or "-", int(tx["total"])])
    return path


def save_full_report_docx(
    data: dict, output_dir: Path | str | None = None, settings: dict | None = None
) -> Path:
    folder = Path(output_dir) if output_dir else REPORTS_DIR
    folder.mkdir(parents=True, exist_ok=True)
    store_name, _, _, _ = _store_info(settings)
    sales = data["sales"]
    os_ = data["order_stats"]
    inv = data["inventory_summary"]

    parts = [
        _docx_paragraph(f"Laporan Lengkap POS — {store_name}", bold=True, size_half_pt=28),
        _docx_paragraph(f"Periode: {_report_period_text(sales)}", size_half_pt=20),
        _docx_paragraph("1. Ringkasan Penjualan & Status Pesanan", bold=True, size_half_pt=24),
        _docx_table(
            ["Metrik", "Nilai"],
            [
                ["Penjualan Bersih (Subtotal)", format_rupiah(sales["total_subtotal"])],
                ["Pajak Terkumpul (10%)", format_rupiah(sales["total_tax"])],
                ["Total Pendapatan", format_rupiah(sales["total_revenue"])],
                ["Pesanan Selesai / Sedang Dibuat", f"{os_['completed']['count']} selesai | {os_['in_progress']['count']} diproses"],
                ["Pesanan Dibatalkan / Dikembalikan", f"{os_['cancelled']['count']} ({os_['cancel_rate']}%) — {format_rupiah(os_['cancelled']['amount'])}"],
            ],
        ),
        _docx_paragraph("2. Rincian Metode Pembayaran", bold=True, size_half_pt=24),
        _docx_table(
            ["Metode", "Jumlah Transaksi", "Total"],
            [[p["method"], str(p["tx_count"]), format_rupiah(p["revenue"])] for p in data["payment_breakdown"]] or [["Belum ada data", "-", "-"]],
        ),
        _docx_paragraph("3. Status Stok & Valuasi Inventaris", bold=True, size_half_pt=24),
        _docx_paragraph(
            f"Total SKU: {inv['total_sku']} | Total Unit: {inv['total_units']} | Nilai Stok: {format_rupiah(inv['total_valuation'])} | Menipis: {inv['low_count']} | Habis: {inv['empty_count']}",
            size_half_pt=20,
        ),
        _docx_table(
            ["SKU", "Produk", "Stok", "Nilai Stok", "Terjual"],
            [[i["sku"], i["name"], str(i["stock"]), format_rupiah(i["stock_value"]), str(i["period_sold"])] for i in data["inventory_items"]] or [["-", "-", "-", "-", "-"]],
        ),
        _docx_paragraph("4. Performa Kasir (Z-Report)", bold=True, size_half_pt=24),
        _docx_table(
            ["Kasir", "Valid", "Batal", "Tunai", "Non-Tunai", "Total"],
            [[c["cashier_name"], str(c["valid_count"]), str(c["cancelled_count"]), format_rupiah(c["cash_total"]), format_rupiah(c["non_cash_total"]), format_rupiah(c["total_sales"])] for c in data["cashier_performance"]] or [["-", "-", "-", "-", "-", "-"]],
        ),
    ]
    path = folder / f"{_full_slug(data)}.docx"
    path.write_bytes(_build_docx("".join(parts)))
    return path
