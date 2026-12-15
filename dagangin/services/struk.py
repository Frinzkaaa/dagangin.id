"""Generator struk thermal (teks, PDF, & DOCX) untuk Dagangin POS."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from dagangin.config import RECEIPTS_DIR
from dagangin.logic import format_rupiah
from dagangin.services.laporan_export import (
    _docx_p,
    _docx_styled_table,
    _pack_docx,
    _report_period_text,
    _store_info,
    save_daily_report_csv,
    save_daily_report_docx,
    save_daily_report_pdf,
    save_full_report_csv,
    save_full_report_docx,
    save_full_report_pdf,
)

RECEIPT_WIDTH = 42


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
    ]
    for tx in report.get("transactions", []):
        jam = _fmt_dt(tx["created_at"], "%H:%M")
        left = f"  #{tx['invoice_number']} | {jam} | {tx['cashier_name']} ({tx.get('item_count', '-')} item)"
        lines.append(_row(left, format_rupiah(tx["total"]), 62))
    lines.append(sep)
    return "\n".join(lines) + "\n"


def _build_receipt_pdf(lines: list[str], page_width: int = 270) -> bytes:
    """Bangun PDF 1.4 struk thermal monospace (Courier) tanpa dependensi eksternal."""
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


def save_receipt_pdf(
    tx: dict, output_dir: Path | str | None = None, settings: dict | None = None
) -> Path:
    folder = Path(output_dir) if output_dir else RECEIPTS_DIR
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{tx['invoice_number']}.pdf"
    path.write_bytes(_build_receipt_pdf(render_receipt_text(tx, settings=settings).splitlines(), page_width=270))
    return path


def save_receipt_docx(
    tx: dict, output_dir: Path | str | None = None, settings: dict | None = None
) -> Path:
    folder = Path(output_dir) if output_dir else RECEIPTS_DIR
    folder.mkdir(parents=True, exist_ok=True)
    store_name, store_addr, store_phone, _ = _store_info(settings)
    tax_pct = int(round(float(tx.get("tax_rate", 0.10)) * 100))
    pay_label = str(tx.get("payment_method") or "Tunai")

    parts = [
        _docx_p(store_name, bold=True, size_half_pt=28, space_after=30),
        _docx_p(" | ".join(p for p in (store_addr, store_phone) if p), size_half_pt=18, color="64748B", space_after=80),
        _docx_p(
            f"No. Struk: {tx['invoice_number']}  |  Tanggal: {_fmt_dt(tx['created_at'])}  |  Kasir: {tx.get('cashier_name', '-')}",
            size_half_pt=19,
            space_after=100,
        ),
        _docx_styled_table(
            headers=["Menu", "Qty", "Harga", "Subtotal"],
            rows=[
                [
                    str(i["product_name"]),
                    str(int(i["quantity"])),
                    format_rupiah(i["unit_price"]),
                    format_rupiah(i["line_total"]),
                ]
                for i in tx.get("items", [])
            ],
            aligns=["left", "center", "right", "right"],
            col_pcts=[2400, 500, 1050, 1050],
            total_row=["TOTAL", "", f"Pajak {tax_pct}%: {format_rupiah(tx['tax_amount'])}", format_rupiah(tx["total"])],
        ),
        _docx_p(
            f"Subtotal: {format_rupiah(tx['subtotal'])}  |  {pay_label}: {format_rupiah(tx['cash_received'])}  |  Kembalian: {format_rupiah(tx['change_amount'])}",
            size_half_pt=19,
            space_before=100,
        ),
    ]
    path = folder / f"{tx['invoice_number']}.docx"
    path.write_bytes(_pack_docx("".join(parts)))
    return path


__all__ = [
    "render_daily_report_text",
    "render_receipt_text",
    "save_daily_report_csv",
    "save_daily_report_docx",
    "save_daily_report_pdf",
    "save_full_report_csv",
    "save_full_report_docx",
    "save_full_report_pdf",
    "save_receipt_docx",
    "save_receipt_pdf",
]
