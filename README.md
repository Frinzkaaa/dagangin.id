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
├── main.py                # Launcher window desktop pywebview (atau mode --web)
├── app.py                 # Backend Flask & routing berbasis role
├── database.py            # Data Access Layer PostgreSQL (psycopg 3)
├── logic.py               # Logika keranjang, pajak 10%, Rupiah, hash password
├── struk.py               # Generator ekspor struk (PDF, DOCX) & laporan (PDF, CSV, DOCX)
├── midtrans.py            # Integrasi Midtrans Snap API (stdlib Python)
├── schema.sql             # Schema tabel PostgreSQL & data awal
├── docker-compose.yml     # Konfigurasi PostgreSQL 16
├── requirements.txt       # Daftar dependensi Python
├── .env.example           # Contoh konfigurasi environment
├── templates/
│   ├── base.html          # Layout sidebar & Tailwind CSS
│   ├── login.html         # Halaman Login
│   ├── kasir.html         # Halaman Kasir & Keranjang
│   ├── produk.html        # Halaman Kelola Produk & Stok
│   └── laporan.html       # Halaman Laporan Penjualan Harian
└── tests/
    ├── test_logic_and_struk.py
    └── test_database_integration.py
```

## Prasyarat

- **Python 3.10+** dan Docker Compose.
- Di **Ubuntu / Linux Mint** (untuk `venv` dan window desktop `pywebview` berbasis GTK WebKit):
  ```bash
  sudo apt update && sudo apt install -y python3-venv python3-gi python3-gi-cairo gir1.2-gtk-3.0 gir1.2-webkit2-4.1
  ```

## Cara Menjalankan

1. **Jalankan PostgreSQL** (tabel & data awal otomatis dibuat dari `schema.sql`):
   ```bash
   docker compose up -d
   ```

2. **Siapkan virtual environment & pasang dependensi Python**:
   ```bash
   python3 -m venv .venv --system-site-packages
   source .venv/bin/activate
   pip install -r requirements.txt
   ```
   *(Flag `--system-site-packages` di Linux memastikan `pywebview` dapat memakai `python3-gi` sistem.)*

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
