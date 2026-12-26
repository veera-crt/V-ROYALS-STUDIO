import os
from contextlib import contextmanager
import threading
import psycopg2
from psycopg2 import pool as pg_pool
from psycopg2.extras import RealDictCursor, execute_values
from dotenv import load_dotenv

load_dotenv()

_pool_lock = threading.Lock()
_connection_pool = None
_pool_maxconn = 12
_pool_sem = threading.Semaphore(_pool_maxconn)


def get_database_url():
    return os.getenv("DATABASE_URL")


def _get_pool():
    """Lazily initialize a process-wide PostgreSQL connection pool."""
    global _connection_pool
    if _connection_pool is not None:
        return _connection_pool
    db_url = get_database_url()
    if not db_url:
        return None
    with _pool_lock:
        if _connection_pool is None:
            try:
                _connection_pool = pg_pool.ThreadedConnectionPool(
                    minconn=1,
                    maxconn=_pool_maxconn,
                    dsn=db_url,
                    connect_timeout=10,
                )
            except Exception as e:
                print(f"Error initializing database pool: {e}")
                return None
    return _connection_pool


def _borrow_connection():
    pool = _get_pool()
    if pool is None:
        return None, False
    acquired = _pool_sem.acquire(timeout=12)
    if not acquired:
        print("Database pool wait timed out")
        return None, False
    try:
        conn = pool.getconn()
        if conn.closed:
            pool.putconn(conn, close=True)
            conn = pool.getconn()
        return conn, True
    except Exception as e:
        _pool_sem.release()
        print(f"Error borrowing DB connection: {e}")
        return None, False


def _return_connection(conn, discard=False):
    if conn is None:
        return
    pool = _connection_pool
    if pool is not None:
        try:
            pool.putconn(conn, close=discard or bool(conn.closed))
            return
        except Exception:
            pass
        finally:
            _pool_sem.release()
    try:
        conn.close()
    except Exception:
        pass


def get_db_connection():
    """Establish and return a direct PostgreSQL connection (for health checks/init)."""
    db_url = get_database_url()
    if not db_url:
        return None
    try:
        return psycopg2.connect(db_url, connect_timeout=10)
    except Exception as e:
        print(f"Error connecting to database: {e}")
        return None


@contextmanager
def db_cursor(commit=False):
    """Context manager for pooled PostgreSQL cursor handling with safe retry."""
    conn, pooled = _borrow_connection()
    if conn is None:
        raise RuntimeError("Database connection unavailable")
    discard = False
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            yield cur
        if commit:
            conn.commit()
    except (psycopg2.InterfaceError, psycopg2.OperationalError):
        discard = True
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    finally:
        if pooled:
            _return_connection(conn, discard=discard)
        else:
            try:
                conn.close()
            except Exception:
                pass


def execute_query(query, params=None, fetch=False, fetch_one=False):
    """Execute a parameterized SQL query using the warm connection pool."""
    for attempt in range(2):
        conn, pooled = _borrow_connection()
        if conn is None:
            return None
        discard = False
        try:
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute(query, params)
                if fetch_one:
                    result = cur.fetchone()
                    return dict(result) if result is not None else None
                if fetch:
                    rows = cur.fetchall()
                    return [dict(r) for r in rows]
                conn.commit()
                return True
        except (psycopg2.InterfaceError, psycopg2.OperationalError) as net_err:
            discard = True
            if attempt == 0:
                continue
            print(f"Query Connection Error: {net_err}")
            return None
        except Exception as e:
            print(f"Query Error: {e}")
            try:
                conn.rollback()
            except Exception:
                discard = True
            return None
        finally:
            if pooled:
                _return_connection(conn, discard=discard)
            else:
                try:
                    conn.close()
                except Exception:
                    pass
    return None


def execute_returning(query, params=None):
    """Execute an INSERT/UPDATE/DELETE ... RETURNING query and return one dict row."""
    for attempt in range(2):
        conn, pooled = _borrow_connection()
        if conn is None:
            return None
        discard = False
        try:
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute(query, params)
                row = cur.fetchone()
                conn.commit()
                return dict(row) if row is not None else None
        except (psycopg2.InterfaceError, psycopg2.OperationalError) as net_err:
            discard = True
            if attempt == 0:
                continue
            print(f"Query Returning Connection Error: {net_err}")
            return None
        except Exception as e:
            print(f"Query Returning Error: {e}")
            try:
                conn.rollback()
            except Exception:
                discard = True
            return None
        finally:
            if pooled:
                _return_connection(conn, discard=discard)
            else:
                try:
                    conn.close()
                except Exception:
                    pass
    return None


DEFAULT_SITE_CONFIGS = [
    ("studio_name", "V Royals Studio", "string", "general", "Studio Brand Name", "Primary studio title across navbar, metadata, and emails.", True),
    ("studio_tagline", "Engineering Excellence & Cyber Precision", "string", "general", "Brand Tagline", "Short brand statement used in hero and footer.", True),
    ("availability_status", "Available for new projects", "string", "hero", "Availability Label", "Live availability pill displayed in the hero section.", True),
    ("availability_active", "true", "boolean", "hero", "Accepting New Clients", "Controls the pulsing status indicator on the homepage.", True),
    ("hero_headline", "Premium Web, Project & Security Services", "string", "hero", "Hero Headline", "Main editorial headline on the landing page.", True),
    ("hero_subheadline", "Building secure, high-performance digital products and scalable systems — through engineering excellence and technical precision.", "string", "hero", "Hero Subheadline", "Subtitle copy displayed beneath the hero headline.", True),
    ("founder_name", "Veerapandi", "string", "about", "Founder Name", "Displayed on the About page and studio profile.", True),
    ("founder_bio", "Hi, I'm Veerapandi — the engineer behind V Royals Studio. I bridge custom full-stack architecture and offensive cybersecurity testing to keep modern products resilient from day one.", "string", "about", "Founder Bio", "Biography copy shown on the About page.", True),
    ("years_experience", "1", "number", "about", "Years Experience", "Shown in homepage and About KPI counters.", True),
    ("tax_rate_percent", "12", "number", "commerce", "Tax / GST Rate (%)", "Applied automatically at Razorpay checkout and invoices.", True),
    ("currency_symbol", "₹", "string", "commerce", "Currency Symbol", "Currency prefix rendered across store, services, and analytics.", True),
    ("contact_email", "veeranpandian62@gmail.com", "string", "contact", "Primary Notification Email", "Receives verified contact form alerts.", False),
    ("instagram_handle", "@veerapandi_cybersecurity", "string", "social", "Support Instagram ID", "Displayed as the official support channel across Contact and legal pages.", True),
    ("instagram_url", "https://www.instagram.com/veerapandi_cybersecurity/", "string", "social", "Instagram URL", "Featured direct scoping link on Contact and Footer.", True),
    ("youtube_channel_name", "Cybersecurity with Veera", "string", "social", "YouTube Channel Name", "Official channel name displayed across Homepage, Contact, and YouTube Hub.", True),
    ("youtube_url", "https://www.youtube.com/channel/UCPUS-XlXHCF4PntvyV-WVKg", "string", "social", "YouTube Channel URL", "Official channel link across YouTube Hub and Footer.", True),
    ("github_url", "https://github.com/veera-crt", "string", "social", "GitHub URL", "Official GitHub profile link.", True),
    ("twitter_url", "https://x.com", "string", "social", "X / Twitter URL", "Optional X / Twitter profile link.", True),
    ("youtube_channel_id", "UCPUS-XlXHCF4PntvyV-WVKg", "string", "integrations", "YouTube Channel ID", "Channel ID used for live statistics and video feeds.", True),
    ("announcement_enabled", "false", "boolean", "banner", "Enable Top Announcement", "Show a sleek top announcement pill across public pages.", True),
    ("announcement_text", "New Security Audits & Full-Stack Kits Released — Instant Vault Access", "string", "banner", "Announcement Copy", "Short message displayed in the announcement bar.", True),
    ("announcement_link", "projects.html", "string", "banner", "Announcement Target Link", "Destination URL when clicking the announcement.", True),
    ("maintenance_mode", "false", "boolean", "system", "Maintenance Mode", "Displays maintenance notice to public visitors while keeping Admin/Manager consoles active.", True),
    ("contact_otp_required", "true", "boolean", "security", "Require Contact Email OTP", "Require 6-digit OTP verification before contact submission.", True),
    ("auto_invoice_email", "true", "boolean", "email", "Auto-Send Payment Invoices", "Automatically email branded PDF-style HTML receipts on checkout completion.", False),
    ("notify_admin_on_sale", "true", "boolean", "email", "Notify Admin on New Sale", "Send instant revenue alert to the primary notification email on every purchase.", False),
    ("footer_copyright", "V Royals Studio. All rights reserved.", "string", "general", "Footer Copyright Text", "Displayed in the bottom bar across pages.", True),
]


DEFAULT_PRICING_SEED = [
    ("Web Development", "web", 9999, 8499, "Fast, scalable full-stack web apps, SaaS dashboards, and custom APIs.", "Next.js / React / Flask architecture|Custom PostgreSQL & REST APIs|Auth, payments & admin console|SEO & Core Web Vitals tuned", "7–14 Days", True, 1),
    ("Project Development", "project", 24999, 19999, "End-to-end custom software engineering from architecture to deployment.", "System requirements & schema design|Scalable backend business logic|Automated CI/CD deployment|Complete developer handoff docs", "14–30 Days", True, 2),
    ("Vulnerability Testing", "cybersecurity", 1499, 1299, "Targeted website vulnerability scanning and security risk triage.", "Automated + manual recon scan|Critical exposure validation|Priority remediation summary", "48 Hours", False, 3),
    ("Bug Fixing & Reports", "cybersecurity", 2999, 2499, "Direct patching of security flaws with verification re-testing.", "Code-level security patching|Auth & SQLi/XSS hardening|Verification re-test report", "3–5 Days", False, 4),
    ("Security Auditing", "cybersecurity", 4999, 3999, "Comprehensive application, API, and database security audit.", "OWASP Top 10 full coverage|Access control & session audit|Detailed actionable PDF report", "5–7 Days", True, 5),
    ("Full Pentesting Report", "cybersecurity", 9999, 7999, "Deep-dive black/grey-box penetration test with executive + dev report.", "Full attack-surface simulation|API & business-logic exploitation|Executive + PoC technical dossier|30-day fix verification included", "7–10 Days", True, 6),
]


DEFAULT_STORE_SEED = [
    ("CipherKeep Pro", "Secure vault with AES-256 encryption. Full source code.", 499, 399, "/assets/images/store/cipherkeep.png", "python,html,css,js,cloud", "cybersecurity", "https://github.com/veera-crt/V-ROYALS-STUDIO", True, "https://github.com/veera-crt/V-ROYALS-STUDIO/blob/main/README.md", "Bestseller"),
    ("Secure Voting Platform", "Tamper-proof digital voting system with verifiable ledger.", 1499, 999, "/assets/images/store/voting.png", "python,flask,postgresql,js,security", "web", "https://github.com/veera-crt/V-ROYALS-STUDIO", True, "https://github.com/veera-crt/V-ROYALS-STUDIO/blob/main/README.md", "Popular"),
    ("Phishing Detector AI", "Advanced email forensic analyzer with ML-assisted threat detection.", 899, 699, "/assets/images/store/phishing.png", "python,flask,postgresql,security", "cybersecurity", "https://github.com/veera-crt/V-ROYALS-STUDIO", True, "https://github.com/veera-crt/V-ROYALS-STUDIO/blob/main/README.md", "AI Security"),
    ("Crop & Carry Platform", "Full farm-to-table marketplace source with logistics dashboard.", 1999, 1499, "/assets/images/store/marketplace.png", "python,flask,html,css,js,cloud", "project", "https://github.com/veera-crt/V-ROYALS-STUDIO", False, "https://github.com/veera-crt/V-ROYALS-STUDIO/blob/main/README.md", "Enterprise"),
    ("VG Messenger Source", "Real-time encrypted chat app with Socket.io integration.", 999, 799, "/assets/images/store/messenger.png", "html,css,js,nodejs,express", "web", "https://github.com/veera-crt/V-ROYALS-STUDIO", True, "https://github.com/veera-crt/V-ROYALS-STUDIO/blob/main/README.md", "Realtime"),
    ("Face Attendance Pro", "Facial recognition attendance system with automated PDF reports.", 1299, 899, "/assets/images/store/attendance.png", "python,opencv,user,database,pdf", "project", "https://github.com/veera-crt/V-ROYALS-STUDIO", True, "https://github.com/veera-crt/V-ROYALS-STUDIO/blob/main/README.md", "Vision AI"),
]

DEFAULT_SERVICE_CARDS_SEED = [
    ("cybersecurity", "Cybersecurity Services", "Website testing, vulnerability scanning, penetration testing, and bug fixing with actionable security dossiers.", "Explore Service →", "services.html#cybersecurity", "Security", 1),
    ("web", "Web Development", "Fast, responsive web applications and SaaS platforms. Custom dashboards, billing flows, and secure full-stack APIs.", "Explore Service →", "services.html#web", "Web Stack", 2),
    ("project", "Project Development", "End-to-end custom software builds, database scaling, requirements architecture, and automated production deployment.", "Explore Service →", "services.html#project", "Full Build", 3),
]

DEFAULT_MEDIA_SEED = [
    ("hero_slide", 0, "image", "Cyber Operations Hero 1", "/assets/images/hero_bg.png", 1),
    ("hero_slide", 0, "image", "Engineering Lab Hero 2", "/assets/images/hero_bg_2.jpg", 2),
    ("hero_slide", 0, "image", "Security Architecture Hero 3", "/assets/images/hero_bg_3.jpg", 3),
    ("hero_slide", 0, "image", "Terminal Studio Hero 4", "/assets/images/hero_bg.jpg", 4),
    ("standard_01", 0, "image", "OWASP Security Audits", "/assets/images/work_security_audit.png", 1),
    ("standard_02", 0, "image", "Instant Vault Delivery", "/assets/images/work_saas.png", 1),
    ("standard_03", 0, "image", "Multi-Device Precision", "/assets/images/service_web.png", 1),
    ("standard_04", 0, "image", "PostgreSQL Architecture", "/assets/images/service_project_dev.png", 1),
    ("standard_05", 0, "image", "Direct Engineering SLA", "/assets/images/work_commercial.png", 1),
]


DDL_MIGRATION_SQL = """
CREATE TABLE IF NOT EXISTS users (
    id SERIAL PRIMARY KEY,
    email VARCHAR(255) UNIQUE NOT NULL,
    password_hash TEXT,
    google_id VARCHAR(255) UNIQUE,
    full_name VARCHAR(255),
    avatar_url TEXT,
    is_admin BOOLEAN DEFAULT FALSE,
    role VARCHAR(20) NOT NULL DEFAULT 'user',
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    email_subscribed BOOLEAN NOT NULL DEFAULT TRUE,
    email_unsubscribed_at TIMESTAMP,
    session_version INTEGER NOT NULL DEFAULT 1,
    last_login_at TIMESTAMP,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
ALTER TABLE users
    ADD COLUMN IF NOT EXISTS role VARCHAR(20) NOT NULL DEFAULT 'user',
    ADD COLUMN IF NOT EXISTS is_active BOOLEAN NOT NULL DEFAULT TRUE,
    ADD COLUMN IF NOT EXISTS email_subscribed BOOLEAN NOT NULL DEFAULT TRUE,
    ADD COLUMN IF NOT EXISTS email_unsubscribed_at TIMESTAMP,
    ADD COLUMN IF NOT EXISTS session_version INTEGER NOT NULL DEFAULT 1,
    ADD COLUMN IF NOT EXISTS last_login_at TIMESTAMP;
UPDATE users SET role = 'admin' WHERE is_admin = TRUE AND (role IS NULL OR role = 'user');

CREATE TABLE IF NOT EXISTS service_pricing (
    id SERIAL PRIMARY KEY,
    service_name VARCHAR(255) UNIQUE NOT NULL,
    category VARCHAR(50) NOT NULL,
    base_price DECIMAL(10, 2) NOT NULL,
    sale_price DECIMAL(10, 2),
    description TEXT,
    features TEXT,
    delivery_time VARCHAR(100),
    is_featured BOOLEAN DEFAULT FALSE,
    is_active BOOLEAN DEFAULT TRUE,
    sort_order INTEGER DEFAULT 0,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
ALTER TABLE service_pricing
    ADD COLUMN IF NOT EXISTS description TEXT,
    ADD COLUMN IF NOT EXISTS features TEXT,
    ADD COLUMN IF NOT EXISTS delivery_time VARCHAR(100),
    ADD COLUMN IF NOT EXISTS is_featured BOOLEAN DEFAULT FALSE,
    ADD COLUMN IF NOT EXISTS is_active BOOLEAN DEFAULT TRUE,
    ADD COLUMN IF NOT EXISTS sort_order INTEGER DEFAULT 0,
    ADD COLUMN IF NOT EXISTS updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP;

CREATE TABLE IF NOT EXISTS store_products (
    id SERIAL PRIMARY KEY,
    title VARCHAR(255) UNIQUE NOT NULL,
    description TEXT,
    price DECIMAL(10, 2) NOT NULL,
    sale_price DECIMAL(10, 2),
    thumbnail_url TEXT,
    tech_stack TEXT,
    category VARCHAR(50),
    source_code_link TEXT,
    is_public BOOLEAN DEFAULT TRUE,
    guide_link TEXT,
    badge_text VARCHAR(60),
    demo_url TEXT,
    gallery_json TEXT,
    version VARCHAR(40) DEFAULT '1.0',
    downloads_count INTEGER DEFAULT 0,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
ALTER TABLE store_products
    ADD COLUMN IF NOT EXISTS source_code_link TEXT,
    ADD COLUMN IF NOT EXISTS is_public BOOLEAN DEFAULT TRUE,
    ADD COLUMN IF NOT EXISTS guide_link TEXT,
    ADD COLUMN IF NOT EXISTS badge_text VARCHAR(60),
    ADD COLUMN IF NOT EXISTS demo_url TEXT,
    ADD COLUMN IF NOT EXISTS gallery_json TEXT,
    ADD COLUMN IF NOT EXISTS version VARCHAR(40) DEFAULT '1.0',
    ADD COLUMN IF NOT EXISTS downloads_count INTEGER DEFAULT 0,
    ADD COLUMN IF NOT EXISTS updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP;

CREATE TABLE IF NOT EXISTS user_reels (
    id SERIAL PRIMARY KEY,
    user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
    title VARCHAR(255) NOT NULL,
    drive_link TEXT NOT NULL,
    guide_link TEXT,
    granted_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    notes TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
ALTER TABLE user_reels
    ADD COLUMN IF NOT EXISTS guide_link TEXT,
    ADD COLUMN IF NOT EXISTS granted_by INTEGER,
    ADD COLUMN IF NOT EXISTS notes TEXT;

CREATE TABLE IF NOT EXISTS payments (
    id SERIAL PRIMARY KEY,
    user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    user_email VARCHAR(255),
    product_id INTEGER REFERENCES store_products(id) ON DELETE SET NULL,
    product_title VARCHAR(255),
    razorpay_order_id VARCHAR(120) UNIQUE,
    razorpay_payment_id VARCHAR(120) UNIQUE,
    base_amount DECIMAL(10, 2) NOT NULL DEFAULT 0,
    discount_amount DECIMAL(10, 2) NOT NULL DEFAULT 0,
    tax_amount DECIMAL(10, 2) NOT NULL DEFAULT 0,
    amount DECIMAL(10, 2) NOT NULL DEFAULT 0,
    currency VARCHAR(10) NOT NULL DEFAULT 'INR',
    coupon_code VARCHAR(50),
    status VARCHAR(30) NOT NULL DEFAULT 'created',
    invoice_sent BOOLEAN DEFAULT FALSE,
    notes TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
ALTER TABLE payments
    ADD COLUMN IF NOT EXISTS user_email VARCHAR(255),
    ADD COLUMN IF NOT EXISTS product_title VARCHAR(255),
    ADD COLUMN IF NOT EXISTS base_amount DECIMAL(10, 2) NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS discount_amount DECIMAL(10, 2) NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS tax_amount DECIMAL(10, 2) NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS currency VARCHAR(10) NOT NULL DEFAULT 'INR',
    ADD COLUMN IF NOT EXISTS coupon_code VARCHAR(50),
    ADD COLUMN IF NOT EXISTS invoice_sent BOOLEAN DEFAULT FALSE,
    ADD COLUMN IF NOT EXISTS notes TEXT,
    ADD COLUMN IF NOT EXISTS updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP;

UPDATE payments p
SET
    base_amount = CASE WHEN p.base_amount = 0 AND p.amount > 0 THEN ROUND((p.amount / 1.12)::numeric, 2) ELSE p.base_amount END,
    tax_amount = CASE WHEN p.tax_amount = 0 AND p.base_amount = 0 AND p.amount > 0 THEN p.amount - ROUND((p.amount / 1.12)::numeric, 2) ELSE p.tax_amount END,
    product_title = COALESCE(p.product_title, (SELECT sp.title FROM store_products sp WHERE sp.id = p.product_id)),
    user_email = COALESCE(p.user_email, (SELECT u.email FROM users u WHERE u.id = p.user_id))
WHERE p.base_amount = 0 OR p.product_title IS NULL OR p.user_email IS NULL;

CREATE TABLE IF NOT EXISTS reviews (
    id SERIAL PRIMARY KEY,
    user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    user_name VARCHAR(255),
    user_role VARCHAR(255) DEFAULT 'Verified Client',
    rating INTEGER DEFAULT 5,
    comment TEXT,
    avatar_url TEXT,
    item_name VARCHAR(255),
    is_approved BOOLEAN DEFAULT TRUE,
    is_featured BOOLEAN DEFAULT FALSE,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
ALTER TABLE reviews
    ADD COLUMN IF NOT EXISTS is_approved BOOLEAN DEFAULT TRUE,
    ADD COLUMN IF NOT EXISTS is_featured BOOLEAN DEFAULT FALSE;

CREATE TABLE IF NOT EXISTS contact_inquiries (
    id SERIAL PRIMARY KEY,
    name VARCHAR(150) NOT NULL,
    email VARCHAR(255) NOT NULL,
    service VARCHAR(120),
    budget VARCHAR(120),
    message TEXT NOT NULL,
    status VARCHAR(30) NOT NULL DEFAULT 'new',
    admin_notes TEXT,
    replied_at TIMESTAMP,
    handled_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    ip_address VARCHAR(64),
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS coupons (
    id SERIAL PRIMARY KEY,
    code VARCHAR(50) UNIQUE NOT NULL,
    discount_type VARCHAR(20) NOT NULL DEFAULT 'percent',
    discount_value DECIMAL(10, 2) NOT NULL,
    min_order_amount DECIMAL(10, 2) DEFAULT 0,
    max_uses INTEGER DEFAULT 0,
    used_count INTEGER DEFAULT 0,
    expires_at TIMESTAMP,
    promo_title VARCHAR(140),
    promo_message TEXT,
    is_featured BOOLEAN DEFAULT TRUE,
    applicable_product_id INTEGER REFERENCES store_products(id) ON DELETE CASCADE,
    is_active BOOLEAN DEFAULT TRUE,
    created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
ALTER TABLE coupons
    ADD COLUMN IF NOT EXISTS promo_title VARCHAR(140),
    ADD COLUMN IF NOT EXISTS promo_message TEXT,
    ADD COLUMN IF NOT EXISTS is_featured BOOLEAN DEFAULT TRUE,
    ADD COLUMN IF NOT EXISTS applicable_product_id INTEGER REFERENCES store_products(id) ON DELETE CASCADE;

CREATE TABLE IF NOT EXISTS service_cards (
    id SERIAL PRIMARY KEY,
    slug VARCHAR(60) UNIQUE NOT NULL,
    title VARCHAR(140) NOT NULL,
    description TEXT NOT NULL,
    cta_label VARCHAR(60) DEFAULT 'Explore Service →',
    cta_url VARCHAR(255) DEFAULT 'services.html',
    badge_text VARCHAR(60),
    sort_order INTEGER DEFAULT 0,
    is_active BOOLEAN DEFAULT TRUE,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS media_assets (
    id SERIAL PRIMARY KEY,
    slot_key VARCHAR(80) NOT NULL,
    ref_id INTEGER NOT NULL DEFAULT 0,
    media_type VARCHAR(16) NOT NULL DEFAULT 'image',
    title VARCHAR(140),
    url TEXT,
    data_blob TEXT,
    mime_type VARCHAR(60),
    zoom_scale DECIMAL(5, 2) DEFAULT 1.0,
    crop_x DECIMAL(5, 2) DEFAULT 50.0,
    crop_y DECIMAL(5, 2) DEFAULT 50.0,
    sort_order INTEGER DEFAULT 0,
    is_active BOOLEAN DEFAULT TRUE,
    created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS site_configs (
    key VARCHAR(100) PRIMARY KEY,
    value TEXT,
    value_type VARCHAR(20) DEFAULT 'string',
    category VARCHAR(50) DEFAULT 'general',
    label VARCHAR(120),
    description TEXT,
    is_public BOOLEAN DEFAULT TRUE,
    updated_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS audit_logs (
    id SERIAL PRIMARY KEY,
    actor_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    actor_email VARCHAR(255),
    actor_role VARCHAR(30),
    action VARCHAR(100) NOT NULL,
    target_type VARCHAR(60),
    target_id VARCHAR(120),
    details TEXT,
    ip_address VARCHAR(64),
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS email_logs (
    id SERIAL PRIMARY KEY,
    recipient VARCHAR(255) NOT NULL,
    subject VARCHAR(255) NOT NULL,
    email_type VARCHAR(50) NOT NULL,
    status VARCHAR(30) NOT NULL,
    error_message TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS email_campaigns (
    id SERIAL PRIMARY KEY,
    campaign_type VARCHAR(40) NOT NULL DEFAULT 'announcement',
    subject VARCHAR(160) NOT NULL,
    headline VARCHAR(200),
    promo_code VARCHAR(50),
    audience_filter VARCHAR(40) NOT NULL DEFAULT 'all_subscribed',
    target_count INTEGER NOT NULL DEFAULT 0,
    sent_count INTEGER NOT NULL DEFAULT 0,
    failed_count INTEGER NOT NULL DEFAULT 0,
    skipped_unsubscribed INTEGER NOT NULL DEFAULT 0,
    created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS password_reset_tokens (
    id SERIAL PRIMARY KEY,
    user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
    token_hash VARCHAR(128) UNIQUE NOT NULL,
    expires_at TIMESTAMP NOT NULL,
    used BOOLEAN DEFAULT FALSE,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS security_rate_limits (
    id SERIAL PRIMARY KEY,
    bucket VARCHAR(80) NOT NULL,
    actor_key VARCHAR(128) NOT NULL,
    hit_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS used_security_tokens (
    token_hash VARCHAR(128) PRIMARY KEY,
    expires_at TIMESTAMP NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_payments_status_created ON payments(status, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_payments_user_id ON payments(user_id);
CREATE INDEX IF NOT EXISTS idx_user_reels_user_id ON user_reels(user_id);
CREATE INDEX IF NOT EXISTS idx_inquiries_status_created ON contact_inquiries(status, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_audit_logs_created ON audit_logs(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_email_logs_created ON email_logs(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_email_campaigns_created ON email_campaigns(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_users_subscribed_active ON users(is_active, email_subscribed);
CREATE INDEX IF NOT EXISTS idx_media_slot_ref ON media_assets(slot_key, ref_id, sort_order);
CREATE INDEX IF NOT EXISTS idx_sec_rl_bucket_actor ON security_rate_limits(bucket, actor_key, hit_at DESC);
CREATE INDEX IF NOT EXISTS idx_used_sec_tokens_exp ON used_security_tokens(expires_at);
"""


def ensure_database_schema(seed_defaults=False):
    """Create and migrate all tables non-destructively (fast batch execution)."""
    conn, pooled = _borrow_connection()
    if not conn:
        return False

    try:
        with conn.cursor() as cur:
            # Fast-path check on startup so normal app boots do 1 query instead of full DDL
            if not seed_defaults:
                cur.execute(
                    "SELECT to_regclass('public.password_reset_tokens') IS NOT NULL "
                    "AND to_regclass('public.email_campaigns') IS NOT NULL "
                    "AND to_regclass('public.media_assets') IS NOT NULL "
                    "AND to_regclass('public.service_cards') IS NOT NULL "
                    "AND to_regclass('public.site_configs') IS NOT NULL "
                    "AND EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='users' AND column_name='email_subscribed') "
                    "AND EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='store_products' AND column_name='gallery_json') "
                    "AND EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='coupons' AND column_name='promo_message') "
                    "AND EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='coupons' AND column_name='applicable_product_id') "
                    "AND EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema='public' AND table_name='users' AND column_name='session_version') "
                    "AND to_regclass('public.security_rate_limits') IS NOT NULL "
                    "AND to_regclass('public.used_security_tokens') IS NOT NULL "
                    "AND EXISTS(SELECT 1 FROM site_configs LIMIT 1)"
                )
                row = cur.fetchone()
                if row and row[0]:
                    return True

            cur.execute(DDL_MIGRATION_SQL)
            execute_values(
                cur,
                """
                INSERT INTO site_configs (key, value, value_type, category, label, description, is_public)
                VALUES %s
                ON CONFLICT (key) DO NOTHING
                """,
                DEFAULT_SITE_CONFIGS,
            )

            # Ensure initial showcase service cards and default media slots exist once on migration
            cur.execute("SELECT COUNT(*) FROM service_cards")
            svc_cnt = (cur.fetchone() or [0])[0]
            if not svc_cnt:
                execute_values(
                    cur,
                    """
                    INSERT INTO service_cards (slug, title, description, cta_label, cta_url, badge_text, sort_order)
                    VALUES %s
                    ON CONFLICT (slug) DO NOTHING
                    """,
                    DEFAULT_SERVICE_CARDS_SEED,
                )

            cur.execute("SELECT COUNT(*) FROM media_assets WHERE slot_key IN ('hero_slide', 'standard_01', 'standard_02', 'standard_03', 'standard_04', 'standard_05')")
            media_cnt = (cur.fetchone() or [0])[0]
            if not media_cnt:
                execute_values(
                    cur,
                    """
                    INSERT INTO media_assets (slot_key, ref_id, media_type, title, url, sort_order)
                    VALUES %s
                    """,
                    DEFAULT_MEDIA_SEED,
                )

            if seed_defaults:
                execute_values(
                    cur,
                    """
                    INSERT INTO service_pricing
                        (service_name, category, base_price, sale_price, description, features, delivery_time, is_featured, sort_order)
                    VALUES %s
                    ON CONFLICT (service_name) DO UPDATE SET
                        description = COALESCE(service_pricing.description, EXCLUDED.description),
                        features = COALESCE(service_pricing.features, EXCLUDED.features),
                        delivery_time = COALESCE(service_pricing.delivery_time, EXCLUDED.delivery_time),
                        sort_order = COALESCE(service_pricing.sort_order, EXCLUDED.sort_order)
                    """,
                    DEFAULT_PRICING_SEED,
                )
                execute_values(
                    cur,
                    """
                    INSERT INTO store_products
                        (title, description, price, sale_price, thumbnail_url, tech_stack, category, source_code_link, is_public, guide_link, badge_text)
                    VALUES %s
                    ON CONFLICT (title) DO NOTHING
                    """,
                    DEFAULT_STORE_SEED,
                )

        conn.commit()
        return True
    except Exception as e:
        print(f"Schema migration error: {e}")
        try:
            conn.rollback()
        except Exception:
            pass
        return False
    finally:
        if pooled:
            _return_connection(conn)
        else:
            try:
                conn.close()
            except Exception:
                pass


if __name__ == "__main__":
    print("Testing database connection...")
    connection = get_db_connection()
    if connection:
        print("Connection successful!")
        connection.close()
    else:
        print("Connection failed.")
