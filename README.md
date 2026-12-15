# Dagangin — Aplikasi POS Desktop

Aplikasi kasir (*Point of Sale*) desktop sederhana untuk usaha F&B/UMKM menggunakan **Python 3**, **Flask + Tailwind CSS**, **pywebview**, **PostgreSQL** (`psycopg` 3), dan **Docker Compose**.

## Fitur Utama

1. **Login berbasis Role**:
   - **Kasir**: halaman transaksi kasir & cetak struk.
   - **Admin / Pemilik**: kelola produk/stok & laporan penjualan harian.
2. **Kelola Produk & Stok** (Admin):
   - Tambah, edit, hapus produk (produk yang pernah dipakai transaksi otomatis diarsipkan agar histori laporan tetap utuh).
   - Pencarian, filter kategori, dan indikator stok menipis/habis.
3. **Transaksi Kasir**:
   - Katalog produk dengan pencarian instan & filter kategori.
   - Keranjang belanja dengan validasi stok, subtotal, **pajak 10%**, total, tombol nominal cepat, dan kembalian langsung.
   - Penyimpanan transaksi atomik (*ACID*) sekaligus memotong stok di PostgreSQL.
4. **Cetak & Ekspor Struk**:
   - Otomatis menyimpan struk **PDF** ke folder `receipts/`.
   - Pratinjau struk langsung setelah bayar dengan tombol unduh **PDF** dan **DOCX**.
5. **Laporan Penjualan Harian** (Admin):
   - Ringkasan total penjualan, jumlah transaksi, dan item terjual per tanggal.
   - Daftar transaksi harian (klik baris untuk lihat/unduh struk) serta ekspor laporan ke **PDF**, **CSV**, dan **DOCX** di folder `reports/`.

## Struktur Folder

```text
dagangin.id/
├── app.py                   # Entrypoint Flask (Vercel WSGI)
├── main.py                  # Launcher desktop pywebview (atau mode --web)
├── vercel.json              # Konfigurasi Vercel (region sin1 + Python runtime)
├── docker-compose.yml       # PostgreSQL 16 lokal
├── neon.ts                  # Konfigurasi Neon PostgreSQL
├── requirements.txt         # Dependensi web / Vercel
├── requirements-desktop.txt # Dependensi tambahan desktop (pywebview, pytest)
├── tailwind.config.js       # Konfigurasi build Tailwind CSS
├── package.json             # Script build CSS (`npm run build:css`) & Neon
├── .env.example             # Contoh konfigurasi environment
├── dagangin/                # Paket inti aplikasi
│   ├── __init__.py          # App factory Flask & context processor
│   ├── config.py            # Konfigurasi path & mode lokal/Vercel
│   ├── i18n.py              # Kamus dua bahasa (ID & EN)
│   ├── logic.py             # Logika keranjang, pajak, Rupiah, loyalty, hash password
│   ├── db/                  # Data Access Layer PostgreSQL per domain
│   │   ├── connection.py    # Pool reuse per thread & migrasi schema
│   │   ├── settings.py      # Pengaturan toko + cache TTL
│   │   ├── users.py         # Autentikasi & karyawan (RBAC)
│   │   ├── products.py      # Katalog produk & kategori
│   │   ├── customers.py     # Member loyalty & klaim reward
│   │   ├── orders.py        # Transaksi ACID & monitoring pesanan
│   │   └── reports.py       # Laporan penjualan & komprehensif
│   ├── routes/              # Modular Flask routes per fitur
│   │   ├── auth.py          # Login, logout, bahasa
│   │   ├── kasir.py         # Kasir POS, checkout, Midtrans, struk
│   │   ├── produk.py        # Kelola produk & stok
│   │   ├── pelanggan.py     # Member & reward
│   │   ├── pesanan.py       # Monitoring pesanan
│   │   ├── laporan.py       # Penjualan, pusat laporan, & ekspor
│   │   ├── karyawan.py      # Kelola karyawan & hak akses
│   │   └── pengaturan.py    # Pengaturan toko & ganti password
│   └── services/            # Layanan eksternal & generator file
│       ├── media.py         # Upload foto produk (lokal / base64 Vercel)
│       ├── midtrans.py      # Midtrans Snap API (stdlib)
│       └── struk.py         # Ekspor struk & laporan (PDF, CSV, DOCX)
├── sql/
│   └── schema.sql           # Schema tabel PostgreSQL, indeks, & data awal
├── static/
│   ├── css/                 # Source (`input.css`) & bundle minified (`app.css`)
│   └── img/                 # Logo aplikasi (`logo.svg`)
├── templates/               # Template Jinja2
└── tests/                   # Unit & integration tests
```

## Prasyarat

- **Python 3.10+** dan Docker Compose.
- Di **Ubuntu / Linux Mint** (untuk `venv` dan window desktop `pywebview` berbasis GTK WebKit):
  ```bash
  sudo apt update && sudo apt install -y python3-venv python3-gi python3-gi-cairo gir1.2-gtk-3.0 gir1.2-webkit2-4.1
  ```

## Cara Menjalankan

1. **Jalankan PostgreSQL** (tabel & data awal otomatis dibuat dari `sql/schema.sql`):
   ```bash
   docker compose up -d
   ```

2. **Siapkan virtual environment & pasang dependensi Python**:
   ```bash
   python3 -m venv .venv --system-site-packages
   source .venv/bin/activate
   pip install -r requirements-desktop.txt
   ```
   *(Untuk rebuild CSS Tailwind setelah mengubah class di `templates/`, jalankan `npm run build:css`.)*

3. **Jalankan aplikasi desktop**:
   ```bash
   python3 main.py
   ```
   Untuk membuka di browser lokal (tanpa `pywebview`), jalankan:
   ```bash
   python3 main.py --web
   ```

## Akun Demo Bawaan

| Role | Username | Password |
|---|---|---|
| Admin / Pemilik | `admin` | `admin123` |
| Kasir | `kasir` | `kasir123` |

## Pengujian

```bash
python3 -m unittest discover -s tests -v
```
