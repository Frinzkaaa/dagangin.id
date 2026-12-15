"""Generator laporan bisnis (PDF A4, Word DOCX, & Excel CSV) tanpa dependensi eksternal."""

from __future__ import annotations

import csv
from datetime import datetime
import io
import os
from pathlib import Path
from xml.sax.saxutils import escape as xml_escape
import zipfile

from dagangin.config import REPORTS_DIR
from dagangin.logic import format_rupiah

# --- Warna & Palet Brand Dagangin ---
BRAND_BLUE_RGB = (0.114, 0.357, 0.949)       # #1D5BF2
BRAND_LIGHT_RGB = (0.937, 0.965, 1.000)      # #EFF6FF
SLATE_900_RGB = (0.059, 0.090, 0.165)        # #0F172A
SLATE_600_RGB = (0.278, 0.333, 0.412)        # #475569
SLATE_500_RGB = (0.392, 0.455, 0.545)        # #64748B
ZEBRA_RGB = (0.973, 0.980, 0.988)            # #F8FAFC
BORDER_RGB = (0.886, 0.910, 0.941)           # #E2E8F0
WHITE_RGB = (1.0, 1.0, 1.0)
RED_RGB = (0.863, 0.149, 0.149)              # #DC2626
GREEN_RGB = (0.020, 0.588, 0.412)            # #059669
AMBER_RGB = (0.851, 0.467, 0.024)            # #D97706

HEX_BLUE = "1D5BF2"
HEX_BLUE_LIGHT = "EFF6FF"
HEX_SLATE_900 = "0F172A"
HEX_SLATE_500 = "64748B"
HEX_ZEBRA = "F8FAFC"
HEX_BORDER = "E2E8F0"
HEX_WHITE = "FFFFFF"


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
        os.getenv("STORE_PHONE", "0812-0000-0000"),
        "",
    )


def _fmt_dt(value: datetime | str, fmt: str = "%d/%m/%Y %H:%M") -> str:
    if isinstance(value, datetime):
        return (value.astimezone() if value.tzinfo else value).strftime(fmt)
    return str(value)


def _report_slug(report: dict) -> str:
    period = report.get("period", "day")
    date_part = report["date"].strftime("%Y-%m-%d")
    return f"laporan-{date_part}" if period == "day" else f"laporan-{period}-{date_part}"


def _full_slug(data: dict) -> str:
    sales = data["sales"]
    period = sales.get("period", "day")
    date_part = sales["date"].strftime("%Y-%m-%d")
    return f"laporan-lengkap-{period}-{date_part}"


def _report_period_text(report: dict) -> str:
    return str(report.get("range_label") or report["date"].strftime("%d/%m/%Y"))


def _period_title(period: str) -> str:
    return {
        "day": "Harian",
        "7d": "7 Hari Terakhir",
        "1m": "30 Hari Terakhir",
        "1y": "12 Bulan Terakhir",
    }.get(period, "Periode")


def _status_label(status: str | None) -> str:
    return {
        "completed": "Selesai",
        "in_progress": "Diproses",
        "cancelled": "Dibatalkan",
    }.get(status or "completed", "Selesai")


def _stock_status_label(stock: int, low_threshold: int) -> str:
    if stock <= 0:
        return "Habis"
    if stock <= low_threshold:
        return "Menipis"
    return "Aman"


def _printed_now() -> str:
    return datetime.now().astimezone().strftime("%d/%m/%Y %H:%M")


# =============================================================================
# 1. PDF A4 MULTI-HALAMAN (Helvetica / Helvetica-Bold, KPI Cards, Tabel Rapi)
# =============================================================================


def _pdf_escape(text: str) -> str:
    safe = (
        str(text)
        .replace("\u2014", "-")
        .replace("\u2013", "-")
        .replace("\u2022", "*")
        .encode("latin-1", "replace")
        .decode("latin-1")
    )
    return safe.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _char_width_factor(ch: str) -> float:
    if ch in "iljI.,:;|!'` ":
        return 0.27
    if ch in "ftr()[]-/\\":
        return 0.32
    if ch in "mwMW@#%":
        return 0.83
    if ch.isupper():
        return 0.67
    if ch.isdigit():
        return 0.555
    return 0.52


def _text_width(text: str, size: float, bold: bool = False) -> float:
    scale = 1.02 if bold else 1.0
    return sum(_char_width_factor(c) for c in text) * size * scale


def _fit_text(text: str, max_w: float, size: float, bold: bool = False) -> str:
    s = str(text)
    if _text_width(s, size, bold) <= max_w:
        return s
    ell = "..."
    ell_w = _text_width(ell, size, bold)
    out = []
    cur = 0.0
    scale = 1.05 if bold else 1.0
    for ch in s:
        cw = _char_width_factor(ch) * size * scale
        if cur + cw + ell_w > max_w:
            break
        out.append(ch)
        cur += cw
    return "".join(out).rstrip() + ell


def _rgb(color: tuple[float, float, float]) -> str:
    return f"{color[0]:.3f} {color[1]:.3f} {color[2]:.3f}"


class _ReportPDFBuilder:
    """Generator PDF A4 bisnis (multi-halaman, header berulang, KPI card, & tabel)."""

    PAGE_W = 595.0
    PAGE_H = 842.0
    MARGIN_X = 40.0
    MARGIN_TOP = 38.0
    MARGIN_BOTTOM = 46.0
    CONTENT_W = PAGE_W - 2 * MARGIN_X  # 515 pt

    def __init__(self, footer_left: str) -> None:
        self.footer_left = footer_left
        self.pages: list[list[str]] = []
        self.y = self.MARGIN_TOP
        self._new_page()

    def _new_page(self) -> None:
        self.pages.append([])
        self.y = self.MARGIN_TOP

    @property
    def _ops(self) -> list[str]:
        return self.pages[-1]

    def _py(self, top_y: float) -> float:
        return self.PAGE_H - top_y

    def _ensure_space(self, needed: float) -> bool:
        if self.y + needed > self.PAGE_H - self.MARGIN_BOTTOM:
            self._new_page()
            return True
        return False

    def _rect(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        fill: tuple[float, float, float] | None = None,
        stroke: tuple[float, float, float] | None = None,
        lw: float = 0.5,
    ) -> None:
        py = self.PAGE_H - y - h
        parts = ["q"]
        if fill is not None:
            parts.append(f"{_rgb(fill)} rg")
        if stroke is not None:
            parts.append(f"{_rgb(stroke)} RG {lw:.2f} w")
        op = "B" if (fill and stroke) else ("f" if fill else "S")
        parts.append(f"{x:.2f} {py:.2f} {w:.2f} {h:.2f} re {op}")
        parts.append("Q")
        self._ops.append(" ".join(parts))

    def _line(
        self,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        color: tuple[float, float, float] = BORDER_RGB,
        lw: float = 0.6,
    ) -> None:
        self._ops.append(
            f"q {_rgb(color)} RG {lw:.2f} w "
            f"{x1:.2f} {self._py(y1):.2f} m {x2:.2f} {self._py(y2):.2f} l S Q"
        )

    def _text(
        self,
        x: float,
        y: float,
        text: str,
        size: float = 9.0,
        bold: bool = False,
        color: tuple[float, float, float] = SLATE_900_RGB,
        align: str = "left",
        max_w: float | None = None,
    ) -> None:
        txt = _fit_text(text, max_w, size, bold) if max_w else str(text)
        tw = _text_width(txt, size, bold)
        draw_x = x
        if align == "right" and max_w is not None:
            draw_x = x + max(0.0, max_w - tw)
        elif align == "right":
            draw_x = x - tw
        elif align == "center" and max_w is not None:
            draw_x = x + max(0.0, (max_w - tw) / 2.0)

        font = "/F2" if bold else "/F1"
        self._ops.append(
            f"BT {font} {size:.1f} Tf {_rgb(color)} rg "
            f"1 0 0 1 {draw_x:.2f} {self._py(y):.2f} Tm ({_pdf_escape(txt)}) Tj ET"
        )

    def add_header(
        self,
        store_name: str,
        store_meta: str,
        title: str,
        period_label: str,
        printed_at: str,
    ) -> None:
        # Banner biru atas
        banner_h = 68.0
        self._rect(self.MARGIN_X, self.y, self.CONTENT_W, banner_h, fill=BRAND_BLUE_RGB)
        self._text(
            self.MARGIN_X + 16,
            self.y + 24,
            title.upper(),
            size=13.0,
            bold=True,
            color=WHITE_RGB,
            max_w=310,
        )
        self._text(
            self.MARGIN_X + 16,
            self.y + 41,
            store_name,
            size=10.0,
            bold=True,
            color=(0.86, 0.92, 1.0),
            max_w=310,
        )
        if store_meta:
            self._text(
                self.MARGIN_X + 16,
                self.y + 54,
                store_meta,
                size=8.0,
                color=(0.78, 0.87, 1.0),
                max_w=310,
            )

        # Metadata kanan (periode & waktu cetak)
        right_x = self.MARGIN_X + self.CONTENT_W - 16
        self._text(right_x, self.y + 24, "PERIODE LAPORAN", size=7.2, bold=True, color=(0.78, 0.87, 1.0), align="right")
        self._text(right_x, self.y + 37, period_label, size=9.5, bold=True, color=WHITE_RGB, align="right")
        self._text(right_x, self.y + 54, f"Dicetak: {printed_at}", size=7.5, color=(0.78, 0.87, 1.0), align="right")
        self.y += banner_h + 16

    def add_kpi_cards(self, cards: list[tuple[str, str, str]]) -> None:
        if not cards:
            return
        card_h = 54.0
        self._ensure_space(card_h + 14)
        gap = 9.0
        n = len(cards)
        w = (self.CONTENT_W - gap * (n - 1)) / n

        for idx, (label, value, sub) in enumerate(cards):
            cx = self.MARGIN_X + idx * (w + gap)
            self._rect(cx, self.y, w, card_h, fill=ZEBRA_RGB, stroke=BORDER_RGB, lw=0.6)
            self._rect(cx, self.y, w, 2.5, fill=BRAND_BLUE_RGB)
            self._text(cx + 10, self.y + 16, label.upper(), size=7.0, bold=True, color=SLATE_500_RGB, max_w=w - 20)
            self._text(cx + 10, self.y + 33, value, size=11.5, bold=True, color=SLATE_900_RGB, max_w=w - 20)
            if sub:
                self._text(cx + 10, self.y + 45, sub, size=7.2, color=SLATE_500_RGB, max_w=w - 20)
        self.y += card_h + 16

    def add_section_title(self, title: str, subtitle: str = "") -> None:
        # Pastikan judul tidak yatim di bawah halaman tanpa header tabel + minimal 2 baris data.
        needed = 84.0 if not subtitle else 96.0
        self._ensure_space(needed)
        self._rect(self.MARGIN_X, self.y, 3.5, 13.0, fill=BRAND_BLUE_RGB)
        self._text(self.MARGIN_X + 10, self.y + 10.5, title, size=10.5, bold=True, color=SLATE_900_RGB)
        self.y += 16
        if subtitle:
            self._text(self.MARGIN_X + 10, self.y + 8, subtitle, size=8.0, color=SLATE_500_RGB)
            self.y += 12
        self.y += 4

    def _draw_table_header(
        self, headers: list[str], col_widths: list[float], aligns: list[str]
    ) -> None:
        hdr_h = 22.0
        self._rect(self.MARGIN_X, self.y, self.CONTENT_W, hdr_h, fill=BRAND_BLUE_RGB)
        cx = self.MARGIN_X
        for h, w, align in zip(headers, col_widths, aligns):
            self._text(
                cx + 6,
                self.y + 14.5,
                h,
                size=8.0,
                bold=True,
                color=WHITE_RGB,
                align=align,
                max_w=w - 12,
            )
            cx += w
        self.y += hdr_h

    def add_table(
        self,
        headers: list[str],
        rows: list[list[str]],
        col_widths: list[float],
        aligns: list[str],
        total_row: list[str] | None = None,
        empty_text: str = "Belum ada data pada periode ini.",
    ) -> None:
        row_h = 19.0
        self._ensure_space(22.0 + row_h + 6)
        self._draw_table_header(headers, col_widths, aligns)

        if not rows:
            self._rect(self.MARGIN_X, self.y, self.CONTENT_W, 24.0, fill=ZEBRA_RGB, stroke=BORDER_RGB, lw=0.4)
            self._text(
                self.MARGIN_X + 10,
                self.y + 15,
                empty_text,
                size=8.5,
                color=SLATE_500_RGB,
                align="center",
                max_w=self.CONTENT_W - 20,
            )
            self.y += 34.0
            return

        for idx, row in enumerate(rows):
            if self._ensure_space(row_h + 4):
                self._draw_table_header(headers, col_widths, aligns)
            if idx % 2 == 1:
                self._rect(self.MARGIN_X, self.y, self.CONTENT_W, row_h, fill=ZEBRA_RGB)
            cx = self.MARGIN_X
            for val, w, align in zip(row, col_widths, aligns):
                txt = str(val)
                color = SLATE_900_RGB
                bold = False
                if txt in ("Dibatalkan", "Habis"):
                    color, bold = RED_RGB, True
                elif txt == "Menipis":
                    color, bold = AMBER_RGB, True
                elif txt in ("Selesai", "Aman"):
                    color = GREEN_RGB
                self._text(
                    cx + 6,
                    self.y + 12.8,
                    txt,
                    size=8.2,
                    bold=bold,
                    color=color,
                    align=align,
                    max_w=w - 12,
                )
                cx += w
            self._line(self.MARGIN_X, self.y + row_h, self.MARGIN_X + self.CONTENT_W, self.y + row_h, BORDER_RGB, 0.4)
            self.y += row_h

        if total_row:
            if self._ensure_space(row_h + 6):
                self._draw_table_header(headers, col_widths, aligns)
            self._rect(self.MARGIN_X, self.y, self.CONTENT_W, row_h + 2, fill=BRAND_LIGHT_RGB, stroke=BORDER_RGB, lw=0.5)
            cx = self.MARGIN_X
            for val, w, align in zip(total_row, col_widths, aligns):
                self._text(
                    cx + 6,
                    self.y + 14.0,
                    str(val),
                    size=8.4,
                    bold=True,
                    color=BRAND_BLUE_RGB if align == "right" else SLATE_900_RGB,
                    align=align,
                    max_w=w - 12,
                )
                cx += w
            self.y += row_h + 2

        self.y += 14.0

    def build(self) -> bytes:
        total_pages = len(self.pages)
        # Tambahkan footer nomor halaman pada setiap halaman
        footer_y = self.PAGE_H - 24.0
        for pno, ops in enumerate(self.pages, 1):
            ops.append(
                f"q {_rgb(BORDER_RGB)} RG 0.50 w "
                f"{self.MARGIN_X:.2f} {self._py(footer_y - 11):.2f} m "
                f"{self.MARGIN_X + self.CONTENT_W:.2f} {self._py(footer_y - 11):.2f} l S Q"
            )
            ops.append(
                f"BT /F1 7.5 Tf {_rgb(SLATE_500_RGB)} rg "
                f"1 0 0 1 {self.MARGIN_X:.2f} {self._py(footer_y):.2f} Tm ({_pdf_escape(self.footer_left)}) Tj ET"
            )
            page_txt = f"Halaman {pno} dari {total_pages}"
            pw = _text_width(page_txt, 7.5, False)
            ops.append(
                f"BT /F1 7.5 Tf {_rgb(SLATE_500_RGB)} rg "
                f"1 0 0 1 {self.MARGIN_X + self.CONTENT_W - pw:.2f} {self._py(footer_y):.2f} Tm ({_pdf_escape(page_txt)}) Tj ET"
            )

        # Susun objek PDF 1.4:
        # 1=Catalog, 2=Pages, 3=Helvetica (/F1), 4=Helvetica-Bold (/F2), lalu pasangan Page + Content
        objs: list[bytes] = [
            b"<< /Type /Catalog /Pages 2 0 R >>",
            b"",  # placeholder Pages
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>",
        ]
        page_refs: list[str] = []
        for ops in self.pages:
            page_obj_num = len(objs) + 1
            content_obj_num = page_obj_num + 1
            page_refs.append(f"{page_obj_num} 0 R")
            stream = ("\n".join(ops) + "\n").encode("latin-1")
            objs.append(
                f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {int(self.PAGE_W)} {int(self.PAGE_H)}] "
                f"/Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> /Contents {content_obj_num} 0 R >>".encode()
            )
            objs.append(f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"endstream")

        objs[1] = f"<< /Type /Pages /Kids [{' '.join(page_refs)}] /Count {total_pages} >>".encode()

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


# =============================================================================
# 2. DOCX MODERN (OpenXML valid untuk Microsoft Word, Google Docs, LibreOffice)
# =============================================================================


def _docx_p(
    text: str,
    bold: bool = False,
    size_half_pt: int = 20,
    color: str = HEX_SLATE_900,
    align: str = "left",
    space_before: int = 0,
    space_after: int = 60,
) -> str:
    jc = f'<w:jc w:val="{align}"/>' if align != "left" else ""
    ppr = f'<w:pPr><w:spacing w:before="{space_before}" w:after="{space_after}"/>{jc}</w:pPr>'
    rpr = (
        '<w:rPr><w:rFonts w:ascii="Calibri" w:hAnsi="Calibri"/>'
        f'{"<w:b/>" if bold else ""}<w:color w:val="{color}"/>'
        f'<w:sz w:val="{size_half_pt}"/><w:szCs w:val="{size_half_pt}"/></w:rPr>'
    )
    return f'<w:p>{ppr}<w:r>{rpr}<w:t xml:space="preserve">{xml_escape(str(text))}</w:t></w:r></w:p>'


def _docx_banner(title: str, store_name: str, store_meta: str, period_label: str, printed_at: str) -> str:
    left = (
        _docx_p(title.upper(), bold=True, size_half_pt=28, color=HEX_WHITE, space_after=40)
        + _docx_p(store_name, bold=True, size_half_pt=22, color="DCEBFF", space_after=20)
        + (_docx_p(store_meta, size_half_pt=17, color="C7DFFF", space_after=0) if store_meta else "")
    )
    right = (
        _docx_p("PERIODE LAPORAN", bold=True, size_half_pt=15, color="C7DFFF", align="right", space_after=20)
        + _docx_p(period_label, bold=True, size_half_pt=21, color=HEX_WHITE, align="right", space_after=40)
        + _docx_p(f"Dicetak: {printed_at}", size_half_pt=16, color="C7DFFF", align="right", space_after=0)
    )
    cell_mar = (
        '<w:tblCellMar><w:top w:w="160" w:type="dxa"/><w:bottom w:w="160" w:type="dxa"/>'
        '<w:left w:w="220" w:type="dxa"/><w:right w:w="220" w:type="dxa"/></w:tblCellMar>'
    )
    return (
        f'<w:tbl><w:tblPr><w:tblW w:w="5000" w:type="pct"/>'
        f'<w:tblBorders><w:top w:val="none"/><w:bottom w:val="none"/><w:left w:val="none"/>'
        f'<w:right w:val="none"/><w:insideH w:val="none"/><w:insideV w:val="none"/></w:tblBorders>'
        f'{cell_mar}</w:tblPr><w:tr>'
        f'<w:tc><w:tcPr><w:tcW w:w="3100" w:type="pct"/><w:shd w:val="clear" w:fill="{HEX_BLUE}"/></w:tcPr>{left}</w:tc>'
        f'<w:tc><w:tcPr><w:tcW w:w="1900" w:type="pct"/><w:shd w:val="clear" w:fill="{HEX_BLUE}"/></w:tcPr>{right}</w:tc>'
        f'</w:tr></w:tbl>'
    )


def _docx_kpi_cards(cards: list[tuple[str, str, str]]) -> str:
    if not cards:
        return ""
    pct = int(5000 / len(cards))
    cell_mar = (
        '<w:tblCellMar><w:top w:w="120" w:type="dxa"/><w:bottom w:w="120" w:type="dxa"/>'
        '<w:left w:w="140" w:type="dxa"/><w:right w:w="140" w:type="dxa"/></w:tblCellMar>'
    )
    borders = (
        f'<w:tblBorders><w:top w:val="single" w:sz="12" w:color="{HEX_BLUE}"/>'
        f'<w:bottom w:val="single" w:sz="4" w:color="{HEX_BORDER}"/>'
        f'<w:left w:val="single" w:sz="4" w:color="{HEX_BORDER}"/>'
        f'<w:right w:val="single" w:sz="4" w:color="{HEX_BORDER}"/>'
        f'<w:insideV w:val="single" w:sz="4" w:color="{HEX_BORDER}"/></w:tblBorders>'
    )
    cells = []
    for label, value, sub in cards:
        inner = (
            _docx_p(label.upper(), bold=True, size_half_pt=15, color=HEX_SLATE_500, space_after=30)
            + _docx_p(value, bold=True, size_half_pt=24, color=HEX_SLATE_900, space_after=20)
            + (_docx_p(sub, size_half_pt=15, color=HEX_SLATE_500, space_after=0) if sub else "")
        )
        cells.append(
            f'<w:tc><w:tcPr><w:tcW w:w="{pct}" w:type="pct"/><w:shd w:val="clear" w:fill="{HEX_ZEBRA}"/></w:tcPr>{inner}</w:tc>'
        )
    return (
        _docx_p("", size_half_pt=8, space_after=40)
        + f'<w:tbl><w:tblPr><w:tblW w:w="5000" w:type="pct"/>{borders}{cell_mar}</w:tblPr>'
        + f'<w:tr>{"".join(cells)}</w:tr></w:tbl>'
    )


def _docx_section_title(title: str) -> str:
    ppr = (
        '<w:pPr><w:spacing w:before="220" w:after="90"/>'
        f'<w:pBdr><w:bottom w:val="single" w:sz="8" w:space="4" w:color="{HEX_BLUE}"/></w:pBdr></w:pPr>'
    )
    rpr = (
        '<w:rPr><w:rFonts w:ascii="Calibri" w:hAnsi="Calibri"/>'
        f'<w:b/><w:color w:val="{HEX_BLUE}"/><w:sz w:val="23"/><w:szCs w:val="23"/></w:rPr>'
    )
    return f'<w:p>{ppr}<w:r>{rpr}<w:t xml:space="preserve">{xml_escape(title)}</w:t></w:r></w:p>'


def _docx_styled_table(
    headers: list[str],
    rows: list[list[str]],
    aligns: list[str],
    col_pcts: list[int] | None = None,
    total_row: list[str] | None = None,
    empty_text: str = "Belum ada data pada periode ini.",
) -> str:
    pcts = col_pcts or [int(5000 / len(headers))] * len(headers)
    cell_mar = (
        '<w:tblCellMar><w:top w:w="90" w:type="dxa"/><w:bottom w:w="90" w:type="dxa"/>'
        '<w:left w:w="120" w:type="dxa"/><w:right w:w="120" w:type="dxa"/></w:tblCellMar>'
    )
    borders = (
        f'<w:tblBorders><w:top w:val="single" w:sz="4" w:color="{HEX_BORDER}"/>'
        f'<w:bottom w:val="single" w:sz="6" w:color="{HEX_BORDER}"/>'
        f'<w:left w:val="single" w:sz="4" w:color="{HEX_BORDER}"/>'
        f'<w:right w:val="single" w:sz="4" w:color="{HEX_BORDER}"/>'
        f'<w:insideH w:val="single" w:sz="4" w:color="{HEX_BORDER}"/>'
        f'<w:insideV w:val="none"/></w:tblBorders>'
    )

    def make_cell(text: str, pct: int, align: str, fill: str | None, bold: bool, color: str) -> str:
        shd = f'<w:shd w:val="clear" w:fill="{fill}"/>' if fill else ""
        return (
            f'<w:tc><w:tcPr><w:tcW w:w="{pct}" w:type="pct"/>{shd}</w:tcPr>'
            f'{_docx_p(text, bold=bold, size_half_pt=18, color=color, align=align, space_after=0)}</w:tc>'
        )

    head_cells = "".join(
        make_cell(h, pct, al, HEX_BLUE, True, HEX_WHITE) for h, pct, al in zip(headers, pcts, aligns)
    )
    tr_head = f'<w:tr><w:trPr><w:tblHeader/></w:trPr>{head_cells}</w:tr>'

    body_trs = []
    if not rows:
        body_trs.append(
            f'<w:tr><w:tc><w:tcPr><w:gridSpan w:val="{len(headers)}"/><w:shd w:val="clear" w:fill="{HEX_ZEBRA}"/></w:tcPr>'
            f'{_docx_p(empty_text, size_half_pt=18, color=HEX_SLATE_500, align="center", space_after=0)}</w:tc></w:tr>'
        )
    else:
        for idx, row in enumerate(rows):
            fill = HEX_ZEBRA if idx % 2 == 1 else None
            cells = []
            for val, pct, al in zip(row, pcts, aligns):
                s = str(val)
                color, bold = HEX_SLATE_900, False
                if s in ("Dibatalkan", "Habis"):
                    color, bold = "DC2626", True
                elif s == "Menipis":
                    color, bold = "D97706", True
                elif s in ("Selesai", "Aman"):
                    color = "059669"
                cells.append(make_cell(s, pct, al, fill, bold, color))
            body_trs.append(f'<w:tr>{"".join(cells)}</w:tr>')

    if total_row:
        tot_cells = "".join(
            make_cell(
                str(v), pct, al, HEX_BLUE_LIGHT, True, HEX_BLUE if al == "right" else HEX_SLATE_900
            )
            for v, pct, al in zip(total_row, pcts, aligns)
        )
        body_trs.append(f'<w:tr>{tot_cells}</w:tr>')

    return (
        f'<w:tbl><w:tblPr><w:tblW w:w="5000" w:type="pct"/>{borders}{cell_mar}</w:tblPr>'
        f'{tr_head}{"".join(body_trs)}</w:tbl>'
    )


def _pack_docx(body_xml: str) -> bytes:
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
    # Halaman A4 (11906 x 16838 twips) dengan margin 1.5 cm (850 twips)
    sect_pr = (
        '<w:sectPr>'
        '<w:pgSz w:w="11906" w:h="16838"/>'
        '<w:pgMar w:top="850" w:right="850" w:bottom="850" w:left="850" w:header="450" w:footer="450" w:gutter="0"/>'
        '</w:sectPr>'
    )
    document = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{body_xml}{sect_pr}</w:body></w:document>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", rels)
        zf.writestr("word/document.xml", document)
    return buf.getvalue()


# =============================================================================
# 3. EKSPOR LAPORAN PENJUALAN (/laporan) — PDF, DOCX, CSV
# =============================================================================


def save_daily_report_pdf(
    report: dict, output_dir: Path | str | None = None, settings: dict | None = None
) -> Path:
    folder = Path(output_dir) if output_dir else REPORTS_DIR
    folder.mkdir(parents=True, exist_ok=True)
    store_name, store_addr, store_phone, _ = _store_info(settings)
    store_meta = " | ".join(p for p in (store_addr, store_phone) if p)
    period_label = _report_period_text(report)
    tx_count = int(report["transaction_count"])
    avg_order = int(report["total_revenue"] / tx_count) if tx_count else 0

    pdf = _ReportPDFBuilder(footer_left=f"{store_name} - Laporan Penjualan ({period_label})")
    pdf.add_header(
        store_name=store_name,
        store_meta=store_meta,
        title=f"Laporan Penjualan ({_period_title(report.get('period', 'day'))})",
        period_label=period_label,
        printed_at=_printed_now(),
    )
    pdf.add_kpi_cards([
        ("Total Pendapatan", format_rupiah(report["total_revenue"]), f"Subtotal {format_rupiah(report['total_subtotal'])}"),
        ("Transaksi Valid", f"{tx_count} transaksi", f"Pajak {format_rupiah(report['total_tax'])}"),
        ("Item Terjual", f"{report['total_items_sold']} pcs", "Total kuantitas produk"),
        ("Rata-rata Struk", format_rupiah(avg_order), "Nilai rata-rata per transaksi"),
    ])

    pdf.add_section_title("1. Produk Terlaris")
    top_rows = [
        [str(i), str(p["product_name"]), f"{p['qty_sold']} pcs", format_rupiah(p["revenue"])]
        for i, p in enumerate(report.get("top_products", []), 1)
    ]
    top_total = (
        ["", "TOTAL PRODUK TERJUAL", f"{report['total_items_sold']} pcs", format_rupiah(report["total_subtotal"])]
        if top_rows
        else None
    )
    pdf.add_table(
        headers=["No", "Nama Produk", "Qty", "Pendapatan"],
        rows=top_rows,
        col_widths=[32, 293, 70, 120],
        aligns=["center", "left", "right", "right"],
        total_row=top_total,
    )

    pdf.add_section_title("2. Daftar Transaksi")
    tx_rows = [
        [
            str(tx["invoice_number"]),
            _fmt_dt(tx["created_at"], "%d/%m %H:%M"),
            str(tx["cashier_name"]),
            str(tx.get("payment_method") or "Tunai"),
            _status_label(tx.get("status")),
            str(tx.get("item_count", 0)),
            format_rupiah(tx["total"]),
        ]
        for tx in report.get("transactions", [])
    ]
    tx_total = (
        ["TOTAL VALID", f"{tx_count} trx", "", "", "", str(report["total_items_sold"]), format_rupiah(report["total_revenue"])]
        if tx_rows
        else None
    )
    pdf.add_table(
        headers=["No. Transaksi", "Waktu", "Kasir", "Bayar", "Status", "Item", "Total"],
        rows=tx_rows,
        col_widths=[108, 70, 96, 56, 62, 35, 88],
        aligns=["left", "center", "left", "center", "center", "right", "right"],
        total_row=tx_total,
    )

    path = folder / f"{_report_slug(report)}.pdf"
    path.write_bytes(pdf.build())
    return path


def save_daily_report_docx(
    report: dict, output_dir: Path | str | None = None, settings: dict | None = None
) -> Path:
    folder = Path(output_dir) if output_dir else REPORTS_DIR
    folder.mkdir(parents=True, exist_ok=True)
    store_name, store_addr, store_phone, _ = _store_info(settings)
    store_meta = " | ".join(p for p in (store_addr, store_phone) if p)
    period_label = _report_period_text(report)
    tx_count = int(report["transaction_count"])
    avg_order = int(report["total_revenue"] / tx_count) if tx_count else 0

    top_rows = [
        [str(i), str(p["product_name"]), f"{p['qty_sold']} pcs", format_rupiah(p["revenue"])]
        for i, p in enumerate(report.get("top_products", []), 1)
    ]
    tx_rows = [
        [
            str(tx["invoice_number"]),
            _fmt_dt(tx["created_at"], "%d/%m/%Y %H:%M"),
            str(tx["cashier_name"]),
            str(tx.get("payment_method") or "Tunai"),
            _status_label(tx.get("status")),
            str(tx.get("item_count", 0)),
            format_rupiah(tx["total"]),
        ]
        for tx in report.get("transactions", [])
    ]

    parts = [
        _docx_banner(
            title=f"Laporan Penjualan ({_period_title(report.get('period', 'day'))})",
            store_name=store_name,
            store_meta=store_meta,
            period_label=period_label,
            printed_at=_printed_now(),
        ),
        _docx_kpi_cards([
            ("Total Pendapatan", format_rupiah(report["total_revenue"]), f"Subtotal {format_rupiah(report['total_subtotal'])}"),
            ("Transaksi Valid", f"{tx_count} transaksi", f"Pajak {format_rupiah(report['total_tax'])}"),
            ("Item Terjual", f"{report['total_items_sold']} pcs", "Total kuantitas"),
            ("Rata-rata Struk", format_rupiah(avg_order), "Per transaksi valid"),
        ]),
        _docx_section_title("1. Produk Terlaris"),
        _docx_styled_table(
            headers=["No", "Nama Produk", "Qty Terjual", "Pendapatan"],
            rows=top_rows,
            aligns=["center", "left", "right", "right"],
            col_pcts=[450, 2650, 800, 1100],
            total_row=["", "TOTAL", f"{report['total_items_sold']} pcs", format_rupiah(report["total_subtotal"])] if top_rows else None,
        ),
        _docx_section_title("2. Daftar Transaksi"),
        _docx_styled_table(
            headers=["No. Transaksi", "Tanggal & Jam", "Kasir", "Pembayaran", "Status", "Item", "Total"],
            rows=tx_rows,
            aligns=["left", "center", "left", "center", "center", "right", "right"],
            col_pcts=[1050, 850, 850, 600, 550, 350, 750],
            total_row=["TOTAL VALID", f"{tx_count} trx", "", "", "", str(report["total_items_sold"]), format_rupiah(report["total_revenue"])] if tx_rows else None,
        ),
    ]
    path = folder / f"{_report_slug(report)}.docx"
    path.write_bytes(_pack_docx("".join(parts)))
    return path


def save_daily_report_csv(
    report: dict, output_dir: Path | str | None = None, settings: dict | None = None
) -> Path:
    folder = Path(output_dir) if output_dir else REPORTS_DIR
    folder.mkdir(parents=True, exist_ok=True)
    store_name, _, _, _ = _store_info(settings)
    path = folder / f"{_report_slug(report)}.csv"
    tx_count = int(report["transaction_count"])
    avg_order = int(report["total_revenue"] / tx_count) if tx_count else 0

    with path.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["LAPORAN PENJUALAN", store_name])
        w.writerow(["Periode", _report_period_text(report)])
        w.writerow(["Dicetak", _printed_now()])
        w.writerow([])

        w.writerow(["RINGKASAN", "Nilai (Angka)", "Format Rupiah"])
        w.writerow(["Total Pendapatan", int(report["total_revenue"]), format_rupiah(report["total_revenue"])])
        w.writerow(["Penjualan Bersih (Subtotal)", int(report["total_subtotal"]), format_rupiah(report["total_subtotal"])])
        w.writerow(["Total Pajak", int(report["total_tax"]), format_rupiah(report["total_tax"])])
        w.writerow(["Transaksi Valid", tx_count, ""])
        w.writerow(["Total Item Terjual", report["total_items_sold"], ""])
        w.writerow(["Rata-rata per Transaksi", avg_order, format_rupiah(avg_order)])
        w.writerow([])

        w.writerow(["DAFTAR TRANSAKSI"])
        w.writerow(["No", "No. Transaksi", "Tanggal", "Jam", "Kasir", "Metode Pembayaran", "Status", "Item", "Total (Rp)"])
        for idx, tx in enumerate(report.get("transactions", []), 1):
            w.writerow([
                idx,
                tx["invoice_number"],
                _fmt_dt(tx["created_at"], "%d/%m/%Y"),
                _fmt_dt(tx["created_at"], "%H:%M"),
                tx["cashier_name"],
                tx.get("payment_method") or "Tunai",
                _status_label(tx.get("status")),
                int(tx.get("item_count", 0)),
                int(tx["total"]),
            ])
        w.writerow(["", "TOTAL VALID", "", "", "", "", "", report["total_items_sold"], int(report["total_revenue"])])
        w.writerow([])

        w.writerow(["PRODUK TERLARIS"])
        w.writerow(["Peringkat", "Nama Produk", "Qty Terjual", "Pendapatan (Rp)"])
        for idx, prod in enumerate(report.get("top_products", []), 1):
            w.writerow([idx, prod["product_name"], int(prod["qty_sold"]), int(prod["revenue"])])
        w.writerow(["", "TOTAL", report["total_items_sold"], int(report["total_subtotal"])])
    return path


# =============================================================================
# 4. EKSPOR LAPORAN LENGKAP (/reports) — PDF, DOCX, CSV
# =============================================================================


def save_full_report_pdf(
    data: dict, output_dir: Path | str | None = None, settings: dict | None = None
) -> Path:
    folder = Path(output_dir) if output_dir else REPORTS_DIR
    folder.mkdir(parents=True, exist_ok=True)
    store_name, store_addr, store_phone, _ = _store_info(settings)
    store_meta = " | ".join(p for p in (store_addr, store_phone) if p)
    sales = data["sales"]
    os_ = data["order_stats"]
    inv = data["inventory_summary"]
    mem = data.get("member_summary", {})
    period_label = _report_period_text(sales)

    pdf = _ReportPDFBuilder(footer_left=f"{store_name} - Laporan Lengkap POS ({period_label})")
    pdf.add_header(
        store_name=store_name,
        store_meta=store_meta,
        title=f"Laporan Lengkap POS ({_period_title(sales.get('period', 'day'))})",
        period_label=period_label,
        printed_at=_printed_now(),
    )
    pdf.add_kpi_cards([
        ("Total Pendapatan", format_rupiah(sales["total_revenue"]), f"Pajak {format_rupiah(sales['total_tax'])}"),
        ("Pesanan Valid", f"{sales['transaction_count']} trx", f"{sales['total_items_sold']} item terjual"),
        ("Pembatalan", f"{os_['cancelled']['count']} ({os_['cancel_rate']}%)", format_rupiah(os_["cancelled"]["amount"])),
        ("Nilai Aset Stok", format_rupiah(inv["total_valuation"]), f"{inv['low_count']} menipis | {inv['empty_count']} habis"),
    ])

    # 1. Ringkasan Keuangan & Status Pesanan
    pdf.add_section_title("1. Ringkasan Keuangan & Status Pesanan")
    pdf.add_table(
        headers=["Komponen", "Keterangan", "Nominal"],
        rows=[
            ["Penjualan Bersih (Subtotal)", f"{sales['transaction_count']} transaksi valid", format_rupiah(sales["total_subtotal"])],
            ["Pajak Terkumpul", "Pajak transaksi valid", format_rupiah(sales["total_tax"])],
            ["Pesanan Selesai", f"{os_['completed']['count']} pesanan", format_rupiah(os_["completed"]["amount"])],
            ["Pesanan Sedang Dibuat", f"{os_['in_progress']['count']} pesanan", format_rupiah(os_["in_progress"]["amount"])],
            ["Pesanan Dibatalkan / Void", f"{os_['cancelled']['count']} pesanan ({os_['cancel_rate']}%)", format_rupiah(os_["cancelled"]["amount"])],
        ],
        col_widths=[195, 190, 130],
        aligns=["left", "left", "right"],
        total_row=["TOTAL PENDAPATAN BERSIH + PAJAK", f"{os_['total_all']} total pesanan", format_rupiah(sales["total_revenue"])],
    )

    # 2. Metode Pembayaran & Tipe Layanan
    pdf.add_section_title("2. Rincian Metode Pembayaran")
    pay_rows = [
        [str(p["method"]), f"{p['tx_count']} transaksi", format_rupiah(p["revenue"])]
        for p in data.get("payment_breakdown", [])
    ]
    pdf.add_table(
        headers=["Metode Pembayaran", "Jumlah Transaksi", "Total Pendapatan"],
        rows=pay_rows,
        col_widths=[225, 140, 150],
        aligns=["left", "right", "right"],
        total_row=["TOTAL", f"{sales['transaction_count']} transaksi", format_rupiah(sales["total_revenue"])] if pay_rows else None,
    )

    if data.get("order_type_breakdown"):
        pdf.add_section_title("3. Rincian Tipe Layanan & Kategori Menu")
        pdf.add_table(
            headers=["Tipe Layanan", "Jumlah Transaksi", "Total Pendapatan"],
            rows=[
                [str(o["order_type"]), f"{o['tx_count']} transaksi", format_rupiah(o["revenue"])]
                for o in data["order_type_breakdown"]
            ],
            col_widths=[225, 140, 150],
            aligns=["left", "right", "right"],
        )

    if data.get("category_sales"):
        pdf.add_table(
            headers=["Kategori Menu", "Qty Terjual", "Pendapatan"],
            rows=[
                [str(c["category"]), f"{c['qty_sold']} pcs", format_rupiah(c["revenue"])]
                for c in data["category_sales"]
            ],
            col_widths=[225, 140, 150],
            aligns=["left", "right", "right"],
        )

    # 4. Stok & Valuasi Inventaris
    low_limit = int(inv.get("low_threshold", 10))
    pdf.add_section_title(
        "4. Laporan Stok & Valuasi Inventaris",
        subtitle=f"Total SKU: {inv['total_sku']} | Total Unit: {inv['total_units']} | Ambang Stok Menipis: <= {low_limit}",
    )
    inv_rows = [
        [
            str(i["sku"]),
            str(i["name"]),
            str(i["category"]),
            format_rupiah(i["price"]),
            str(i["stock"]),
            str(i["period_sold"]),
            _stock_status_label(int(i["stock"]), low_limit),
            format_rupiah(i["stock_value"]),
        ]
        for i in data.get("inventory_items", [])
    ]
    pdf.add_table(
        headers=["SKU", "Produk", "Kategori", "Harga", "Stok", "Terjual", "Status", "Nilai Stok"],
        rows=inv_rows,
        col_widths=[54, 134, 62, 64, 34, 42, 47, 78],
        aligns=["left", "left", "left", "right", "right", "right", "center", "right"],
        total_row=["TOTAL", f"{inv['total_sku']} SKU", "", "", str(inv["total_units"]), "", "", format_rupiah(inv["total_valuation"])] if inv_rows else None,
    )

    # 5. Performa Kasir (Z-Report)
    pdf.add_section_title("5. Performa Kasir (Z-Report)")
    cashier_rows = [
        [
            str(c["cashier_name"]),
            str(c["valid_count"]),
            str(c["cancelled_count"]),
            format_rupiah(c["cash_total"]),
            format_rupiah(c["non_cash_total"]),
            format_rupiah(c["total_sales"]),
        ]
        for c in data.get("cashier_performance", [])
    ]
    pdf.add_table(
        headers=["Nama Kasir", "Valid", "Batal", "Tunai", "Non-Tunai", "Total Penjualan"],
        rows=cashier_rows,
        col_widths=[145, 42, 42, 92, 92, 102],
        aligns=["left", "right", "right", "right", "right", "right"],
    )

    # 6. Audit Pesanan Dibatalkan (bila ada)
    if data.get("cancelled_orders"):
        pdf.add_section_title("6. Daftar Pesanan Dibatalkan / Dikembalikan")
        pdf.add_table(
            headers=["No. Transaksi", "Waktu", "Kasir", "Pelanggan", "Bayar", "Nominal"],
            rows=[
                [
                    str(tx["invoice_number"]),
                    _fmt_dt(tx["created_at"], "%d/%m %H:%M"),
                    str(tx["cashier_name"]),
                    str(tx.get("customer_name") or "-"),
                    str(tx.get("payment_method") or "-"),
                    format_rupiah(tx["total"]),
                ]
                for tx in data["cancelled_orders"]
            ],
            col_widths=[108, 72, 98, 95, 54, 88],
            aligns=["left", "center", "left", "left", "center", "right"],
            total_row=["TOTAL VOID", f"{os_['cancelled']['count']} trx", "", "", "", format_rupiah(os_["cancelled"]["amount"])],
        )

    # 7. Ringkasan Loyalitas Member
    if data.get("members"):
        pdf.add_section_title(
            "7. Ringkasan Loyalitas Member",
            subtitle=f"Total Member: {mem.get('total_members', 0)} | Kontribusi Transaksi: {mem.get('member_tx_share', 0)}% | Reward Siap Klaim: {mem.get('rewards_ready', 0)}",
        )
        pdf.add_table(
            headers=["Nama Member", "Telepon", "Trx Periode", "Belanja Periode", "Total Akumulasi", "Reward"],
            rows=[
                [
                    str(m["name"]),
                    str(m["phone"]),
                    str(m["period_tx"]),
                    format_rupiah(m["period_spent"]),
                    format_rupiah(m["total_spent"]),
                    f"{m['progress']['rewards_available']} siap",
                ]
                for m in data["members"][:15]
            ],
            col_widths=[125, 95, 58, 90, 95, 52],
            aligns=["left", "left", "right", "right", "right", "center"],
        )

    path = folder / f"{_full_slug(data)}.pdf"
    path.write_bytes(pdf.build())
    return path


def save_full_report_docx(
    data: dict, output_dir: Path | str | None = None, settings: dict | None = None
) -> Path:
    folder = Path(output_dir) if output_dir else REPORTS_DIR
    folder.mkdir(parents=True, exist_ok=True)
    store_name, store_addr, store_phone, _ = _store_info(settings)
    store_meta = " | ".join(p for p in (store_addr, store_phone) if p)
    sales = data["sales"]
    os_ = data["order_stats"]
    inv = data["inventory_summary"]
    low_limit = int(inv.get("low_threshold", 10))
    period_label = _report_period_text(sales)

    parts = [
        _docx_banner(
            title=f"Laporan Lengkap POS ({_period_title(sales.get('period', 'day'))})",
            store_name=store_name,
            store_meta=store_meta,
            period_label=period_label,
            printed_at=_printed_now(),
        ),
        _docx_kpi_cards([
            ("Total Pendapatan", format_rupiah(sales["total_revenue"]), f"Pajak {format_rupiah(sales['total_tax'])}"),
            ("Transaksi Valid", f"{sales['transaction_count']} trx", f"{sales['total_items_sold']} item terjual"),
            ("Dibatalkan", f"{os_['cancelled']['count']} ({os_['cancel_rate']}%)", format_rupiah(os_["cancelled"]["amount"])),
            ("Nilai Aset Stok", format_rupiah(inv["total_valuation"]), f"{inv['low_count']} menipis | {inv['empty_count']} habis"),
        ]),
        _docx_section_title("1. Ringkasan Keuangan & Status Pesanan"),
        _docx_styled_table(
            headers=["Komponen", "Keterangan", "Nominal"],
            rows=[
                ["Penjualan Bersih (Subtotal)", f"{sales['transaction_count']} transaksi valid", format_rupiah(sales["total_subtotal"])],
                ["Pajak Terkumpul", "Pajak transaksi valid", format_rupiah(sales["total_tax"])],
                ["Pesanan Selesai", f"{os_['completed']['count']} pesanan", format_rupiah(os_["completed"]["amount"])],
                ["Pesanan Sedang Dibuat", f"{os_['in_progress']['count']} pesanan", format_rupiah(os_["in_progress"]["amount"])],
                ["Pesanan Dibatalkan / Void", f"{os_['cancelled']['count']} pesanan ({os_['cancel_rate']}%)", format_rupiah(os_["cancelled"]["amount"])],
            ],
            aligns=["left", "left", "right"],
            col_pcts=[2000, 1750, 1250],
            total_row=["TOTAL PENDAPATAN", f"{os_['total_all']} total pesanan", format_rupiah(sales["total_revenue"])],
        ),
        _docx_section_title("2. Metode Pembayaran & Tipe Layanan"),
        _docx_styled_table(
            headers=["Metode Pembayaran", "Jumlah Transaksi", "Total Pendapatan"],
            rows=[[p["method"], f"{p['tx_count']} trx", format_rupiah(p["revenue"])] for p in data.get("payment_breakdown", [])],
            aligns=["left", "right", "right"],
            col_pcts=[2400, 1200, 1400],
            total_row=["TOTAL", f"{sales['transaction_count']} trx", format_rupiah(sales["total_revenue"])] if data.get("payment_breakdown") else None,
        ),
        _docx_p("", size_half_pt=8, space_after=40),
        _docx_styled_table(
            headers=["Tipe Layanan", "Jumlah Transaksi", "Total Pendapatan"],
            rows=[[o["order_type"], f"{o['tx_count']} trx", format_rupiah(o["revenue"])] for o in data.get("order_type_breakdown", [])],
            aligns=["left", "right", "right"],
            col_pcts=[2400, 1200, 1400],
        ),
        _docx_section_title("3. Status Stok & Valuasi Inventaris"),
        _docx_styled_table(
            headers=["SKU", "Produk", "Kategori", "Harga", "Stok", "Terjual", "Status", "Nilai Stok"],
            rows=[
                [
                    str(i["sku"]),
                    str(i["name"]),
                    str(i["category"]),
                    format_rupiah(i["price"]),
                    str(i["stock"]),
                    str(i["period_sold"]),
                    _stock_status_label(int(i["stock"]), low_limit),
                    format_rupiah(i["stock_value"]),
                ]
                for i in data.get("inventory_items", [])
            ],
            aligns=["left", "left", "left", "right", "right", "right", "center", "right"],
            col_pcts=[550, 1300, 600, 620, 350, 400, 480, 700],
            total_row=["TOTAL", f"{inv['total_sku']} SKU", "", "", str(inv["total_units"]), "", "", format_rupiah(inv["total_valuation"])] if data.get("inventory_items") else None,
        ),
        _docx_section_title("4. Performa Kasir (Z-Report)"),
        _docx_styled_table(
            headers=["Nama Kasir", "Valid", "Batal", "Tunai", "Non-Tunai", "Total Penjualan"],
            rows=[
                [
                    str(c["cashier_name"]),
                    str(c["valid_count"]),
                    str(c["cancelled_count"]),
                    format_rupiah(c["cash_total"]),
                    format_rupiah(c["non_cash_total"]),
                    format_rupiah(c["total_sales"]),
                ]
                for c in data.get("cashier_performance", [])
            ],
            aligns=["left", "right", "right", "right", "right", "right"],
            col_pcts=[1400, 450, 450, 900, 900, 900],
        ),
    ]

    if data.get("cancelled_orders"):
        parts.append(_docx_section_title("5. Daftar Pesanan Dibatalkan"))
        parts.append(
            _docx_styled_table(
                headers=["No. Transaksi", "Tanggal & Jam", "Kasir", "Pelanggan", "Pembayaran", "Nominal"],
                rows=[
                    [
                        str(tx["invoice_number"]),
                        _fmt_dt(tx["created_at"], "%d/%m/%Y %H:%M"),
                        str(tx["cashier_name"]),
                        str(tx.get("customer_name") or "-"),
                        str(tx.get("payment_method") or "-"),
                        format_rupiah(tx["total"]),
                    ]
                    for tx in data["cancelled_orders"]
                ],
                aligns=["left", "center", "left", "left", "center", "right"],
                col_pcts=[1050, 850, 850, 850, 600, 800],
                total_row=["TOTAL VOID", f"{os_['cancelled']['count']} trx", "", "", "", format_rupiah(os_["cancelled"]["amount"])],
            )
        )

    if data.get("members"):
        parts.append(_docx_section_title("6. Ringkasan Loyalitas Member"))
        parts.append(
            _docx_styled_table(
                headers=["Nama Member", "Telepon", "Trx Periode", "Belanja Periode", "Total Akumulasi", "Reward Siap"],
                rows=[
                    [
                        str(m["name"]),
                        str(m["phone"]),
                        str(m["period_tx"]),
                        format_rupiah(m["period_spent"]),
                        format_rupiah(m["total_spent"]),
                        f"{m['progress']['rewards_available']} reward",
                    ]
                    for m in data["members"]
                ],
                aligns=["left", "left", "right", "right", "right", "center"],
                col_pcts=[1200, 900, 550, 850, 900, 600],
            )
        )

    path = folder / f"{_full_slug(data)}.docx"
    path.write_bytes(_pack_docx("".join(parts)))
    return path


def save_full_report_csv(
    data: dict, output_dir: Path | str | None = None, settings: dict | None = None
) -> Path:
    folder = Path(output_dir) if output_dir else REPORTS_DIR
    folder.mkdir(parents=True, exist_ok=True)
    store_name, _, _, _ = _store_info(settings)
    path = folder / f"{_full_slug(data)}.csv"
    sales = data["sales"]
    os_ = data["order_stats"]
    inv = data["inventory_summary"]
    low_limit = int(inv.get("low_threshold", 10))

    with path.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["LAPORAN LENGKAP POS", store_name])
        w.writerow(["Periode", _report_period_text(sales)])
        w.writerow(["Dicetak", _printed_now()])
        w.writerow([])

        w.writerow(["1. RINGKASAN PENJUALAN & STATUS PESANAN"])
        w.writerow(["Metrik", "Jumlah", "Nominal (Rp)", "Keterangan"])
        w.writerow(["Penjualan Bersih (Subtotal)", sales["transaction_count"], int(sales["total_subtotal"]), "Transaksi valid"])
        w.writerow(["Pajak Terkumpul", "", int(sales["total_tax"]), ""])
        w.writerow(["Total Pendapatan", sales["transaction_count"], int(sales["total_revenue"]), f"{sales['total_items_sold']} item terjual"])
        w.writerow(["Pesanan Selesai", os_["completed"]["count"], int(os_["completed"]["amount"]), ""])
        w.writerow(["Pesanan Sedang Dibuat", os_["in_progress"]["count"], int(os_["in_progress"]["amount"]), ""])
        w.writerow(["Pesanan Dibatalkan", os_["cancelled"]["count"], int(os_["cancelled"]["amount"]), f"Rasio batal {os_['cancel_rate']}%"])
        w.writerow([])

        w.writerow(["2. METODE PEMBAYARAN"])
        w.writerow(["Metode", "Jumlah Transaksi", "Pendapatan (Rp)"])
        for p in data.get("payment_breakdown", []):
            w.writerow([p["method"], p["tx_count"], int(p["revenue"])])
        w.writerow(["TOTAL", sales["transaction_count"], int(sales["total_revenue"])])
        w.writerow([])

        w.writerow(["3. TIPE LAYANAN"])
        w.writerow(["Tipe Layanan", "Jumlah Transaksi", "Pendapatan (Rp)"])
        for o in data.get("order_type_breakdown", []):
            w.writerow([o["order_type"], o["tx_count"], int(o["revenue"])])
        w.writerow([])

        w.writerow(["4. PENJUALAN PER KATEGORI"])
        w.writerow(["Kategori", "Qty Terjual", "Pendapatan (Rp)"])
        for c in data.get("category_sales", []):
            w.writerow([c["category"], c["qty_sold"], int(c["revenue"])])
        w.writerow([])

        w.writerow(["5. STOK & VALUASI INVENTARIS"])
        w.writerow(["SKU", "Nama Produk", "Kategori", "Harga (Rp)", "Stok", "Status Stok", "Nilai Stok (Rp)", "Terjual di Periode"])
        for item in data.get("inventory_items", []):
            w.writerow([
                item["sku"],
                item["name"],
                item["category"],
                int(item["price"]),
                item["stock"],
                _stock_status_label(int(item["stock"]), low_limit),
                int(item["stock_value"]),
                item["period_sold"],
            ])
        w.writerow(["TOTAL", f"{inv['total_sku']} SKU", "", "", inv["total_units"], "", int(inv["total_valuation"]), ""])
        w.writerow([])

        w.writerow(["6. PERFORMA KASIR (Z-REPORT)"])
        w.writerow(["Nama Kasir", "Role", "Transaksi Valid", "Dibatalkan", "Tunai (Rp)", "Non-Tunai (Rp)", "Total Penjualan (Rp)", "Rata-rata Struk (Rp)"])
        for c in data.get("cashier_performance", []):
            w.writerow([
                c["cashier_name"],
                c.get("role", ""),
                c["valid_count"],
                c["cancelled_count"],
                int(c["cash_total"]),
                int(c["non_cash_total"]),
                int(c["total_sales"]),
                int(c.get("avg_ticket", 0)),
            ])
        w.writerow([])

        w.writerow(["7. LOYALITAS MEMBER"])
        w.writerow(["Nama Member", "Telepon", "Trx Periode", "Belanja Periode (Rp)", "Total Akumulasi (Rp)", "Reward Siap Klaim", "Reward Diklaim"])
        for m in data.get("members", []):
            w.writerow([
                m["name"],
                m["phone"],
                m["period_tx"],
                int(m["period_spent"]),
                int(m["total_spent"]),
                m["progress"]["rewards_available"],
                m["progress"]["rewards_claimed"],
            ])
        w.writerow([])

        w.writerow(["8. DAFTAR PESANAN DIBATALKAN"])
        w.writerow(["No. Transaksi", "Tanggal", "Jam", "Kasir", "Pelanggan", "Metode Pembayaran", "Nominal (Rp)"])
        for tx in data.get("cancelled_orders", []):
            w.writerow([
                tx["invoice_number"],
                _fmt_dt(tx["created_at"], "%d/%m/%Y"),
                _fmt_dt(tx["created_at"], "%H:%M"),
                tx["cashier_name"],
                tx.get("customer_name") or "-",
                tx.get("payment_method") or "-",
                int(tx["total"]),
            ])
    return path
