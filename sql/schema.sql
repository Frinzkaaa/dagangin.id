-- Schema Database Dagangin POS (PostgreSQL)

CREATE TABLE IF NOT EXISTS store_settings (
    key VARCHAR(64) PRIMARY KEY,
    value TEXT NOT NULL DEFAULT '',
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS users (
    id SERIAL PRIMARY KEY,
    username VARCHAR(50) UNIQUE NOT NULL,
    password_hash VARCHAR(255) NOT NULL,
    full_name VARCHAR(100) NOT NULL,
    role VARCHAR(20) NOT NULL CHECK (role IN ('kasir', 'manager', 'admin')),
    permissions TEXT NOT NULL DEFAULT '',
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS products (
    id SERIAL PRIMARY KEY,
    sku VARCHAR(32) UNIQUE NOT NULL,
    name VARCHAR(120) NOT NULL,
    category VARCHAR(60) NOT NULL DEFAULT 'Umum',
    price NUMERIC(12, 2) NOT NULL CHECK (price >= 0),
    stock INTEGER NOT NULL DEFAULT 0 CHECK (stock >= 0),
    image_path TEXT NOT NULL DEFAULT '',
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS customers (
    id SERIAL PRIMARY KEY,
    name VARCHAR(120) NOT NULL,
    phone VARCHAR(30) UNIQUE NOT NULL,
    total_spent NUMERIC(12, 2) NOT NULL DEFAULT 0 CHECK (total_spent >= 0),
    rewards_claimed INTEGER NOT NULL DEFAULT 0 CHECK (rewards_claimed >= 0),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS transactions (
    id SERIAL PRIMARY KEY,
    invoice_number VARCHAR(40) UNIQUE NOT NULL,
    user_id INTEGER NOT NULL REFERENCES users(id),
    customer_id INTEGER REFERENCES customers(id) ON DELETE SET NULL,
    customer_name VARCHAR(120) NOT NULL DEFAULT '',
    table_number VARCHAR(20) NOT NULL DEFAULT '',
    order_type VARCHAR(30) NOT NULL DEFAULT 'Dine In',
    payment_method VARCHAR(30) NOT NULL DEFAULT 'Tunai',
    note TEXT NOT NULL DEFAULT '',
    status VARCHAR(20) NOT NULL DEFAULT 'in_progress' CHECK (status IN ('in_progress', 'completed', 'cancelled')),
    subtotal NUMERIC(12, 2) NOT NULL CHECK (subtotal >= 0),
    tax_rate NUMERIC(5, 4) NOT NULL DEFAULT 0.1000 CHECK (tax_rate >= 0),
    tax_amount NUMERIC(12, 2) NOT NULL CHECK (tax_amount >= 0),
    total NUMERIC(12, 2) NOT NULL CHECK (total >= 0),
    cash_received NUMERIC(12, 2) NOT NULL CHECK (cash_received >= total),
    change_amount NUMERIC(12, 2) NOT NULL CHECK (change_amount >= 0),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS transaction_items (
    id SERIAL PRIMARY KEY,
    transaction_id INTEGER NOT NULL REFERENCES transactions(id) ON DELETE CASCADE,
    product_id INTEGER NOT NULL REFERENCES products(id),
    product_name VARCHAR(120) NOT NULL,
    unit_price NUMERIC(12, 2) NOT NULL CHECK (unit_price >= 0),
    quantity INTEGER NOT NULL CHECK (quantity > 0),
    line_total NUMERIC(12, 2) NOT NULL CHECK (line_total >= 0)
);

CREATE INDEX IF NOT EXISTS idx_products_active_cat_name ON products (is_active, category, name);
CREATE INDEX IF NOT EXISTS idx_transactions_created_at ON transactions (created_at DESC);
CREATE INDEX IF NOT EXISTS idx_transactions_status_created ON transactions (status, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_transactions_customer_id ON transactions (customer_id);
CREATE INDEX IF NOT EXISTS idx_transaction_items_tx_id ON transaction_items (transaction_id);

-- Akun bawaan (password: admin123 dan kasir123)
INSERT INTO users (username, password_hash, full_name, role, permissions, is_active)
VALUES
    (
        'admin',
        'pbkdf2_sha256$200000$646167616e67696e5f61646d696e3031$68f657d938f81680d92d3405fcc5bfa28b2dbfc8efb6e69c82a59062f2016b95',
        'Administrator',
        'admin',
        'kasir,pesanan,pelanggan,produk,laporan,reports,karyawan,settings',
        TRUE
    ),
    (
        'kasir',
        'pbkdf2_sha256$200000$646167616e67696e5f6b617369723031$c4bcf51576d6692aa770eea6fe83daf61ccc9d96f716108b5fb28e710dde9a5f',
        'Kasir Utama',
        'kasir',
        'kasir,pesanan,pelanggan',
        TRUE
    )
ON CONFLICT (username) DO NOTHING;

-- Produk contoh F&B / UMKM
INSERT INTO products (sku, name, category, price, stock)
VALUES
    ('MKN-001', 'Nasi Goreng Spesial', 'Makanan', 25000, 18),
    ('MKN-002', 'Mie Ayam Bakso', 'Makanan', 22000, 15),
    ('MKN-003', 'Ayam Geprek', 'Makanan', 20000, 20),
    ('MNM-001', 'Es Teh Manis', 'Minuman', 6000, 40),
    ('MNM-002', 'Es Jeruk', 'Minuman', 8000, 32),
    ('CML-001', 'Pisang Goreng', 'Camilan', 12000, 12)
ON CONFLICT (sku) DO NOTHING;

-- Member contoh lintas tier
INSERT INTO customers (name, phone, total_spent, rewards_claimed)
VALUES
    ('Andi Pratama', '0812-3456-7890', 350000, 0),
    ('Siti Rahma', '0813-9876-5432', 750000, 0),
    ('Budi Santoso', '0856-1122-3344', 2100000, 1),
    ('Dewi Lestari', '0878-5566-7788', 5200000, 3)
ON CONFLICT (phone) DO NOTHING;
