import base64
import csv
import hashlib
import hmac
import io
import json
import os
import re
import secrets
import time
import urllib.parse
from datetime import datetime, timedelta
from functools import wraps

import razorpay
import requests
from dotenv import load_dotenv
from flask import (
    Flask,
    Response,
    abort,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    send_from_directory,
    url_for,
)
from flask_login import (
    LoginManager,
    UserMixin,
    current_user,
    login_required,
    login_user,
    logout_user,
)
from werkzeug.exceptions import HTTPException
from werkzeug.security import check_password_hash, generate_password_hash

from backend.clientcount import StudioStats
from backend.database import (
    db_cursor,
    ensure_database_schema,
    execute_query,
    execute_returning,
    get_db_connection,
)
from backend.mailer import (
    send_access_granted_email,
    send_campaign_batch,
    send_contact_alert_email,
    send_contact_confirmation_email,
    send_inquiry_reply_email,
    send_invoice_email,
    send_otp_email,
    send_password_reset_email,
    send_test_email,
)
from backend.security import (
    clean_drive_url,
    clean_text,
    compute_session_fingerprint,
    contains_links,
    db_check_rate_limit,
    db_consume_once_token,
    decrypt_id,
    decrypt_secret_field,
    encrypt_id,
    encrypt_secret_field,
    generate_unsubscribe_token,
    get_client_ip,
    get_csrf_token,
    get_delivery_source_kind,
    get_owner_admin_emails,
    is_allowed_github_redirect,
    is_safe_for_headers,
    is_safe_url,
    is_same_origin_request,
    is_valid_delivery_ref,
    is_valid_email,
    is_valid_github_repo_name,
    log_audit,
    mask_email,
    normalize_media_url,
    parse_github_asset_ref,
    sanitize_csv_cell,
    validate_category,
    validate_data_image_uri,
    validate_inquiry_status,
    validate_order_status,
    validate_password,
    validate_price,
    validate_role,
    verify_csrf_token,
    verify_unsubscribe_token,
)
from backend.youtube_api import YouTubeStats

load_dotenv()

# ── APP INITIALIZATION ──
app = Flask(__name__, static_folder="frontend", template_folder="frontend")

is_prod = os.getenv("VERCEL") == "1" or (os.getenv("FLASK_ENV") == "production")

_secret = (os.getenv("SECRET_KEY") or "").strip()
if not _secret:
    if is_prod:
        raise RuntimeError("SECRET_KEY environment variable is required in production.")
    _secret = secrets.token_hex(32)
    print("⚠️  WARNING: SECRET_KEY env var not set; using ephemeral local session key.")
app.secret_key = _secret

# Session & Cookie Security
app.config["SESSION_COOKIE_SECURE"] = is_prod
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(days=7)
app.config["REMEMBER_COOKIE_SECURE"] = is_prod
app.config["REMEMBER_COOKIE_HTTPONLY"] = True
app.config["REMEMBER_COOKIE_SAMESITE"] = "Lax"
app.config["REMEMBER_COOKIE_DURATION"] = timedelta(days=7)
app.config["MAX_CONTENT_LENGTH"] = 4 * 1024 * 1024  # 4 MB max request body guard

# Precomputed dummy hash for login timing equalization
_DUMMY_PASSWORD_HASH = generate_password_hash(secrets.token_urlsafe(24))

# Strict GitHub Release Asset Delivery Configuration (NO R2 / NO S3)
GITHUB_ALLOWED_OWNER = (os.getenv("GITHUB_ALLOWED_OWNER") or "").strip()
ALLOW_LEGACY_DRIVE_REDIRECT = os.getenv("ALLOW_LEGACY_DRIVE_REDIRECT", "true").lower() == "true"

# Razorpay Client
RAZORPAY_KEY_ID = os.getenv("RAZORPAY_KEY_ID", "").strip()
RAZORPAY_KEY_SECRET = os.getenv("RAZORPAY_KEY_SECRET", "").strip()
razorpay_client = None
if RAZORPAY_KEY_ID and RAZORPAY_KEY_SECRET:
    try:
        razorpay_client = razorpay.Client(auth=(RAZORPAY_KEY_ID, RAZORPAY_KEY_SECRET))
    except Exception as e:
        print(f"Error initializing Razorpay client: {e}")

# Run fast idempotent schema check on cold start (skip outer Flask reloader watcher process)
_is_debug_mode = os.getenv("FLASK_DEBUG", "false").lower() == "true"
_is_reloader_watcher = _is_debug_mode and os.environ.get("WERKZEUG_RUN_MAIN") != "true"
_schema_initialized = False
if os.getenv("DATABASE_URL") and not _is_reloader_watcher:
    _schema_initialized = ensure_database_schema(seed_defaults=False)


# ── SIMPLE IN-MEMORY CACHE ──
class SimpleCache:
    def __init__(self):
        self._cache = {}

    def get(self, key, timeout=60):
        item = self._cache.get(key)
        if item:
            val, ts = item
            if time.time() - ts < timeout:
                return val
        return None

    def set(self, key, val):
        self._cache[key] = (val, time.time())

    def delete(self, key):
        self._cache.pop(key, None)

    def delete_prefix(self, prefix):
        for k in [k for k in self._cache if k.startswith(prefix)]:
            self._cache.pop(k, None)

    def clear(self):
        self._cache.clear()


db_cache = SimpleCache()


def get_site_configs(public_only=True):
    """Fetch site configuration key-value map from database with caching."""
    cache_key = "site_configs_public" if public_only else "site_configs_all"
    cached = db_cache.get(cache_key, timeout=60)
    if cached is not None:
        return cached

    if public_only:
        rows = execute_query(
            "SELECT key, value, value_type FROM site_configs WHERE is_public = TRUE",
            fetch=True,
        )
    else:
        rows = execute_query(
            "SELECT key, value, value_type, category, label, description, is_public, updated_at FROM site_configs ORDER BY category, key",
            fetch=True,
        )

    if rows is None:
        return {} if public_only else []

    if not public_only:
        db_cache.set(cache_key, rows)
        return rows

    cfg = {}
    for row in rows:
        k = row["key"]
        v = row["value"]
        vt = row.get("value_type", "string")
        if vt == "boolean":
            cfg[k] = str(v).lower() in ("true", "1", "yes", "on")
        elif vt == "number":
            try:
                num = float(v)
                cfg[k] = int(num) if num.is_integer() else num
            except (TypeError, ValueError):
                cfg[k] = 0
        else:
            cfg[k] = v or ""
    db_cache.set(cache_key, cfg)
    return cfg


def get_config_value(key, default=""):
    rows = execute_query("SELECT value FROM site_configs WHERE key = %s", (key,), fetch_one=True)
    if rows and rows.get("value") is not None:
        return rows["value"]
    return default


# ── RATE LIMITING ──
def rate_limit(limit=10, period=60, persistent=False):
    def decorator(f):
        @wraps(f)
        def decorated(*args, **kwargs):
            if app.config.get("TESTING"):
                return f(*args, **kwargs)
            ip = get_client_ip() or "unknown"
            actor = f"{current_user.id}:{ip}" if current_user.is_authenticated else ip
            if persistent:
                db_allowed = db_check_rate_limit(f"rl:{f.__name__}", actor, limit, period)
                if db_allowed is False:
                    resp = jsonify({"error": "Too many requests. Please wait a moment and try again."})
                    resp.status_code = 429
                    resp.headers["Retry-After"] = str(int(period))
                    return resp
                if db_allowed is True:
                    return f(*args, **kwargs)
            key = f"rl:{f.__name__}:{actor}"
            hits = db_cache.get(key, timeout=period) or []
            now = time.time()
            hits = [t for t in hits if now - t < period]
            if len(hits) >= limit:
                resp = jsonify({"error": "Too many requests. Please wait a moment and try again."})
                resp.status_code = 429
                resp.headers["Retry-After"] = str(int(period))
                return resp
            hits.append(now)
            db_cache.set(key, hits)
            return f(*args, **kwargs)

        return decorated

    return decorator


# ── SECURITY HEADERS & CSRF ──
@app.context_processor
def inject_globals():
    return {
        "csrf_token": get_csrf_token,
    }


@app.before_request
def csrf_and_origin_guard():
    # Ensure session has a CSRF token ready for all visitors
    if request.method == "GET" and not request.path.startswith(("/css/", "/js/", "/assets/")):
        get_csrf_token()

    if request.method in ("POST", "PUT", "PATCH", "DELETE") and request.path.startswith("/api/"):
        # RFC 8058 One-Click Unsubscribe POSTs arrive from mail clients without browser cookies/CSRF;
        # these endpoints enforce their own HMAC-signed token verification bound to user_id + email.
        if request.path in ("/api/unsubscribe", "/api/resubscribe"):
            return
        if not is_same_origin_request():
            return jsonify({"error": "Cross-origin request blocked."}), 403
        # Skip CSRF enforcement only if explicitly disabled in unit test fixture
        if app.config.get("WTF_CSRF_ENABLED", True):
            if not verify_csrf_token():
                return jsonify({"error": "Invalid or missing security token. Please refresh the page."}), 403


@app.after_request
def set_security_headers(response):
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"
    response.headers["Cross-Origin-Opener-Policy"] = "same-origin-allow-popups"
    if request.path.startswith("/api/media/"):
        response.headers["Cross-Origin-Resource-Policy"] = "same-site"
    elif request.path.startswith("/api/"):
        response.headers["Cross-Origin-Resource-Policy"] = "same-origin"

    if (request.path.startswith("/api/") and not request.path.startswith("/api/media/")) or request.path.endswith(".html") or request.path in ("/", "/admin", "/manager", "/my-reels", "/unsubscribe"):
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"

    csp_directives = [
        "default-src 'self'",
        "base-uri 'self'",
        "object-src 'none'",
        "frame-ancestors 'none'",
        "form-action 'self' https://accounts.google.com",
        "script-src 'self' 'unsafe-inline' https://www.youtube.com https://s.ytimg.com https://www.gstatic.com https://checkout.razorpay.com",
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com",
        "font-src 'self' https://fonts.gstatic.com",
        "img-src 'self' data: blob: https:",
        "media-src 'self' data: blob: https:",
        "frame-src 'self' https://www.youtube.com https://drive.google.com https://accounts.google.com https://api.razorpay.com",
        "connect-src 'self' https://www.googleapis.com https://api.razorpay.com",
    ]
    response.headers["Content-Security-Policy"] = "; ".join(csp_directives)

    if is_prod:
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return response


@app.errorhandler(Exception)
def handle_exception(e):
    code = 500
    description = "An unexpected server error occurred."
    if isinstance(e, HTTPException):
        code = e.code
        description = e.description
    else:
        app.logger.error(f"Unhandled Exception: {type(e).__name__}", exc_info=True)
    if request.path.startswith("/api/"):
        return jsonify({"error": description}), code
    if code == 403:
        return redirect(url_for("login_page", error="Insufficient permissions for that area."))
    return render_template("index.html"), code


# ── AUTHENTICATION & RBAC ──
login_manager = LoginManager()
login_manager.init_app(app)
login_manager.login_view = "login_page"


@login_manager.unauthorized_handler
def unauthorized():
    if request.path.startswith("/api/"):
        return jsonify({"error": "Authentication required."}), 401
    return redirect(url_for("login_page", redirect=request.path))


class User(UserMixin):
    def __init__(self, id, email, full_name, avatar_url, role="user", is_active=True, email_subscribed=True):
        self.id = id
        self.email = email
        self.full_name = full_name
        self.avatar_url = avatar_url
        self.role = role if role in ("user", "manager", "admin") else "user"
        self.is_admin = self.role == "admin"
        self.is_manager = self.role in ("manager", "admin")
        self._is_active = bool(is_active)
        self.email_subscribed = bool(email_subscribed)

    @property
    def is_active(self):
        return self._is_active


def _user_from_row(u):
    role = u.get("role")
    if role not in ("user", "manager", "admin"):
        role = "admin" if u.get("is_admin") else "user"
    elif u.get("is_admin") and role == "user":
        role = "admin"
    sub_val = u.get("email_subscribed")
    return User(
        id=u["id"],
        email=u["email"],
        full_name=u.get("full_name") or "User",
        avatar_url=u.get("avatar_url"),
        role=role,
        is_active=u.get("is_active", True),
        email_subscribed=True if sub_val is None else bool(sub_val),
    )


@login_manager.user_loader
def load_user(user_id):
    row = execute_query("SELECT * FROM users WHERE id = %s", (user_id,), fetch_one=True)
    if not row or not row.get("is_active", True):
        return None
    expected_fp = compute_session_fingerprint(row)
    stored_fp = session.get("_sfp")
    # If session carries a fingerprint and it no longer matches DB (password reset, suspension, role change), invalidate
    if stored_fp is not None and not hmac.compare_digest(str(stored_fp), expected_fp):
        session.clear()
        return None
    return _user_from_row(row)


def _establish_authenticated_session(user_obj, user_row, allow_remember=True):
    """Regenerate session cleanly on login/signup/OAuth to prevent session fixation."""
    session.clear()
    session["_sfp"] = compute_session_fingerprint(user_row)
    get_csrf_token()
    # Never grant long-lived remember cookies to privileged staff/admin sessions
    use_remember = bool(allow_remember and user_obj.role == "user")
    login_user(user_obj, remember=use_remember)
    session.permanent = True


def admin_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not current_user.is_authenticated or getattr(current_user, "role", "user") != "admin":
            if request.path.startswith("/api/"):
                return jsonify({"error": "Admin access required."}), 403
            abort(403)
        return f(*args, **kwargs)

    return decorated


def manager_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not current_user.is_authenticated or getattr(current_user, "role", "user") not in ("manager", "admin"):
            if request.path.startswith("/api/"):
                return jsonify({"error": "Manager or Admin access required."}), 403
            abort(403)
        return f(*args, **kwargs)

    return decorated


# ── STATIC FILE SERVING ──
@app.route("/css/<path:path>")
def send_css(path):
    return send_from_directory("frontend/css", path)


@app.route("/js/<path:path>")
def send_js(path):
    return send_from_directory("frontend/js", path)


@app.route("/assets/<path:path>")
def send_assets(path):
    return send_from_directory("frontend/assets", path)


# ── PAGE ROUTES ──
@app.route("/")
def index():
    return render_template("index.html")


@app.route("/login")
def login_page():
    if current_user.is_authenticated:
        return redirect(url_for("index"))
    return render_template("login.html")


@app.route("/signup")
def signup_page():
    if current_user.is_authenticated:
        return redirect(url_for("index"))
    return render_template("signup.html")


@app.route("/forgot-password")
def forgot_password_page():
    return render_template("forgot-password.html")


@app.route("/my-reels")
@login_required
def my_reels():
    return render_template("my-reels.html")


@app.route("/admin")
@login_required
def admin_page():
    if current_user.role == "manager":
        return redirect(url_for("manager_page"))
    if current_user.role != "admin":
        abort(403)
    return render_template("admin.html")


@app.route("/manager")
@login_required
@manager_required
def manager_page():
    return render_template("admin.html")


@app.route("/privacy-policy")
def privacy_policy():
    return render_template("privacy-policy.html")


@app.route("/terms")
def terms():
    return render_template("terms.html")


@app.route("/unsubscribe")
def unsubscribe_page():
    return render_template("unsubscribe.html")


PUBLIC_HTML_PAGES = {
    "index.html",
    "services.html",
    "youtube.html",
    "projects.html",
    "project-details.html",
    "about.html",
    "contact.html",
    "login.html",
    "signup.html",
    "forgot-password.html",
    "privacy-policy.html",
    "terms.html",
    "unsubscribe.html",
}


@app.route("/<path:page>")
def serve_any_page(page):
    if ".." in page or page.startswith(("/", ".")) or "\\" in page:
        abort(400)
    if page in ("admin.html", "manager.html"):
        if not current_user.is_authenticated:
            return redirect(url_for("login_page", redirect="/admin"))
        if current_user.role == "admin":
            return render_template("admin.html")
        if current_user.role == "manager":
            return redirect(url_for("manager_page"))
        abort(403)
    if page == "my-reels.html":
        if not current_user.is_authenticated:
            return redirect(url_for("login_page", redirect="/my-reels.html"))
        return render_template("my-reels.html")
    if page == "api/logout":
        abort(405)
    if page.startswith(("css/", "js/", "assets/", "api/")):
        abort(404)
    candidate = page if page.endswith(".html") else f"{page}.html"
    if candidate in PUBLIC_HTML_PAGES:
        return render_template(candidate)
    abort(404)


# ── PUBLIC CONFIG & AUTH APIS ──
@app.route("/api/config")
def api_public_config():
    cfg = get_site_configs(public_only=True)
    return jsonify({"configs": cfg, "csrf_token": get_csrf_token()})


@app.route("/api/user/status")
def user_status():
    token = get_csrf_token()
    if current_user.is_authenticated:
        return jsonify({
            "logged_in": True,
            "id": current_user.id,
            "full_name": current_user.full_name,
            "avatar": current_user.avatar_url,
            "email": current_user.email,
            "role": current_user.role,
            "is_admin": current_user.is_admin,
            "is_manager": current_user.is_manager,
            "email_subscribed": current_user.email_subscribed,
            "csrf_token": token,
        })
    return jsonify({"logged_in": False, "role": "guest", "is_admin": False, "is_manager": False, "csrf_token": token})


def _wants_json_response():
    if request.is_json:
        return True
    accept = request.headers.get("Accept", "")
    return "application/json" in accept and "text/html" not in accept


def _safe_redirect_target(target):
    if not target or not isinstance(target, str):
        return url_for("index")
    t = target.strip()
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in t):
        return url_for("index")
    if t.startswith("//") or "://" in t or "\\" in t or "|" in t:
        return url_for("index")
    if not t.startswith("/"):
        t = "/" + t
    parsed = urllib.parse.urlparse(t)
    if parsed.scheme or parsed.netloc:
        return url_for("index")
    return t


def _invalidate_user_reels_cache(user_id):
    db_cache.delete(f"user_reels_{user_id}")
    db_cache.delete(f"user_reels_v2_{user_id}")


@app.route("/api/signup", methods=["POST"])
@rate_limit(limit=6, period=60, persistent=True)
def api_signup():
    data = request.get_json(silent=True) if request.is_json else request.form
    if not data:
        return (jsonify({"error": "Invalid request."}), 400) if _wants_json_response() else redirect(url_for("signup_page", error="All fields are required."))

    full_name = clean_text(data.get("full_name"), max_len=100)
    email = (data.get("email") or "").strip().lower()
    password = data.get("password") or ""
    next_url = data.get("redirect") or ""

    def err_resp(msg, status=400):
        if _wants_json_response():
            return jsonify({"error": msg}), status
        return redirect(url_for("signup_page", error=msg))

    if not full_name or len(full_name) < 2:
        return err_resp("Full name must be at least 2 characters.")
    if not is_valid_email(email):
        return err_resp("Please enter a valid email address.")
    pw_ok, pw_err = validate_password(password)
    if not pw_ok:
        return err_resp(pw_err)

    existing = execute_query("SELECT id FROM users WHERE email = %s", (email,), fetch_one=True)
    if existing:
        return err_resp("An account with this email already exists.", 409)

    password_hash = generate_password_hash(password)
    is_owner_admin = email in get_owner_admin_emails()
    role = "admin" if is_owner_admin else "user"
    raw_sub = data.get("email_subscribed", True)
    email_subscribed = str(raw_sub).lower() not in ("false", "0", "no", "off") if raw_sub is not None else True

    user_row = execute_returning(
        """
        INSERT INTO users (email, full_name, password_hash, is_admin, role, is_active, email_subscribed, email_unsubscribed_at, last_login_at)
        VALUES (%s, %s, %s, %s, %s, TRUE, %s, CASE WHEN %s THEN NULL ELSE CURRENT_TIMESTAMP END, CURRENT_TIMESTAMP)
        RETURNING *
        """,
        (email, full_name, password_hash, is_owner_admin, role, email_subscribed, email_subscribed),
    )
    if not user_row:
        return err_resp("Unable to create account right now.", 500)

    user_obj = _user_from_row(user_row)
    _establish_authenticated_session(user_obj, user_row, allow_remember=True)
    db_cache.delete("overall_stats")
    log_audit(user_obj, "user_signup", "user", user_obj.id, f"Email signup as {role}")

    dest = _safe_redirect_target(next_url) if next_url else url_for("index")
    if _wants_json_response():
        return jsonify({"success": True, "redirect": dest, "role": role})
    return redirect(dest)


@app.route("/api/login", methods=["POST"])
@rate_limit(limit=8, period=60, persistent=True)
def api_login():
    data = request.get_json(silent=True) if request.is_json else request.form
    if not data:
        return (jsonify({"error": "Invalid credentials."}), 400) if _wants_json_response() else redirect(url_for("login_page", error="Missing email or password"))

    email = (data.get("email") or "").strip().lower()
    password = data.get("password") or ""
    next_url = data.get("redirect") or ""

    def err_resp(msg, status=401):
        if _wants_json_response():
            return jsonify({"error": msg}), status
        return redirect(url_for("login_page", error=msg))

    if not is_valid_email(email) or not isinstance(password, str) or len(password) > 128 or not password:
        return err_resp("Invalid email or password.")

    user_data = execute_query("SELECT * FROM users WHERE email = %s", (email,), fetch_one=True)
    if not user_data or not user_data.get("password_hash"):
        check_password_hash(_DUMMY_PASSWORD_HASH, password)
        log_audit(None, "login_failed", "user", email, "Invalid password or unknown email")
        return err_resp("Invalid email or password.")
    if not check_password_hash(user_data["password_hash"], password):
        log_audit(None, "login_failed", "user", email, "Invalid password or unknown email")
        return err_resp("Invalid email or password.")

    if not user_data.get("is_active", True):
        log_audit(None, "login_blocked_suspended", "user", user_data["id"], f"Suspended login attempt: {email}")
        return err_resp("This account has been suspended. Please contact support.", 403)

    execute_query("UPDATE users SET last_login_at = CURRENT_TIMESTAMP WHERE id = %s", (user_data["id"],))
    user_obj = _user_from_row(user_data)
    _establish_authenticated_session(user_obj, user_data, allow_remember=True)
    log_audit(user_obj, "user_login", "user", user_obj.id, f"Password login ({user_obj.role})")

    if next_url:
        dest = _safe_redirect_target(next_url)
    elif user_obj.role == "admin":
        dest = "/admin"
    elif user_obj.role == "manager":
        dest = "/manager"
    else:
        dest = url_for("index")

    if _wants_json_response():
        return jsonify({"success": True, "redirect": dest, "role": user_obj.role})
    return redirect(dest)


@app.route("/api/logout", methods=["POST"])
def api_logout():
    if current_user.is_authenticated:
        log_audit(current_user, "user_logout", "user", current_user.id)
        logout_user()
    # session.clear() wipes Flask-Login's session["_remember"] = "clear" flag,
    # so explicitly delete the remember cookie on the response with matching attributes.
    session.clear()
    session.permanent = False
    get_csrf_token()
    if _wants_json_response():
        resp = jsonify({"success": True, "redirect": url_for("index")})
    else:
        resp = redirect(url_for("index"))
    remember_cookie = app.config.get("REMEMBER_COOKIE_NAME", "remember_token")
    if remember_cookie in request.cookies:
        resp.delete_cookie(
            remember_cookie,
            domain=app.config.get("REMEMBER_COOKIE_DOMAIN"),
            path=app.config.get("REMEMBER_COOKIE_PATH", "/"),
            secure=app.config.get("REMEMBER_COOKIE_SECURE", is_prod),
            httponly=app.config.get("REMEMBER_COOKIE_HTTPONLY", True),
            samesite=app.config.get("REMEMBER_COOKIE_SAMESITE", "Lax"),
        )
    return resp


@app.route("/api/auth/forgot-password", methods=["POST"])
@rate_limit(limit=4, period=120, persistent=True)
def forgot_password():
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({"error": "Invalid request body."}), 400
    email = (data.get("email") or "").strip().lower()
    if not is_valid_email(email):
        return jsonify({"error": "Please enter a valid email address."}), 400

    # Generic response prevents email enumeration while still processing valid accounts
    user_row = execute_query("SELECT id, email, full_name, is_active FROM users WHERE email = %s", (email,), fetch_one=True)
    if user_row and user_row.get("is_active", True):
        raw_token = secrets.token_urlsafe(32)
        token_hash = hashlib.sha256(raw_token.encode()).hexdigest()
        expires_at = datetime.utcnow() + timedelta(minutes=15)
        execute_query("UPDATE password_reset_tokens SET used = TRUE WHERE user_id = %s AND used = FALSE", (user_row["id"],))
        execute_query(
            "INSERT INTO password_reset_tokens (user_id, token_hash, expires_at) VALUES (%s, %s, %s)",
            (user_row["id"], token_hash, expires_at),
        )
        reset_url = f"{_public_base_url()}/forgot-password.html?token={raw_token}"
        send_password_reset_email(user_row["email"], user_row.get("full_name") or "User", reset_url)
        log_audit(None, "password_reset_requested", "user", user_row["id"], f"Reset requested for {email}")

    return jsonify({"success": True, "message": "If an active account exists for that email, a password reset link has been sent."})


@app.route("/api/auth/reset-password", methods=["POST"])
@rate_limit(limit=5, period=120, persistent=True)
def reset_password():
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({"error": "Invalid request body."}), 400
    raw_token = (data.get("token") or "").strip()
    new_password = data.get("password") or ""

    if not raw_token or len(raw_token) > 200:
        return jsonify({"error": "Invalid or expired reset token."}), 400
    pw_ok, pw_err = validate_password(new_password)
    if not pw_ok:
        return jsonify({"error": pw_err}), 400

    token_hash = hashlib.sha256(raw_token.encode()).hexdigest()
    token_row = execute_query(
        """
        SELECT prt.id, prt.user_id, prt.expires_at, prt.used, u.email, u.is_active
        FROM password_reset_tokens prt
        JOIN users u ON prt.user_id = u.id
        WHERE prt.token_hash = %s
        """,
        (token_hash,),
        fetch_one=True,
    )
    if not token_row or token_row["used"] or token_row["expires_at"] < datetime.utcnow():
        return jsonify({"error": "This reset link is invalid or has expired."}), 400
    if not token_row.get("is_active", True):
        return jsonify({"error": "Account is suspended."}), 403

    pw_hash = generate_password_hash(new_password)
    execute_query(
        "UPDATE users SET password_hash = %s, session_version = COALESCE(session_version, 1) + 1 WHERE id = %s",
        (pw_hash, token_row["user_id"]),
    )
    execute_query("UPDATE password_reset_tokens SET used = TRUE WHERE user_id = %s AND used = FALSE", (token_row["user_id"],))
    log_audit(None, "password_reset_completed", "user", token_row["user_id"], f"Password updated for {token_row['email']}")
    return jsonify({"success": True, "message": "Password updated successfully. You can now log in."})


# ── GOOGLE OAUTH ──
@app.route("/api/auth/google")
def google_auth():
    google_client_id = os.getenv("GOOGLE_CLIENT_ID")
    if not google_client_id:
        return redirect(url_for("login_page", error="Google OAuth is not configured on the server."))
    redirect_uri = f"{_public_base_url()}/api/auth/google/callback"
    scope = "https://www.googleapis.com/auth/userinfo.email https://www.googleapis.com/auth/userinfo.profile"
    raw_next = request.args.get("next", "")
    next_url = _safe_redirect_target(raw_next) if raw_next else ""
    # Bind CSRF-like OAuth state nonce in session to prevent login CSRF
    oauth_nonce = secrets.token_urlsafe(16)
    session["oauth_nonce"] = oauth_nonce
    state_payload = f"{oauth_nonce}|{next_url}" if next_url and next_url != "/" else oauth_nonce

    auth_url = (
        f"https://accounts.google.com/o/oauth2/v2/auth"
        f"?client_id={urllib.parse.quote(google_client_id)}"
        f"&redirect_uri={urllib.parse.quote(redirect_uri)}"
        f"&response_type=code"
        f"&scope={urllib.parse.quote(scope)}"
        f"&state={urllib.parse.quote(state_payload)}"
    )
    return redirect(auth_url)


@app.route("/api/auth/google/callback")
def google_callback():
    try:
        code = request.args.get("code")
        state = request.args.get("state", "")
        if not code:
            return redirect(url_for("login_page", error="No authorization code provided from Google."))

        expected_nonce = session.pop("oauth_nonce", None)
        next_target = ""
        if not expected_nonce or not state:
            return redirect(url_for("login_page", error="Missing or expired OAuth security state."))
        decoded_state = urllib.parse.unquote(state)
        if "|" in decoded_state:
            provided_nonce, next_target = decoded_state.split("|", 1)
        else:
            provided_nonce = decoded_state
        if not hmac.compare_digest(expected_nonce, provided_nonce):
            return redirect(url_for("login_page", error="Invalid OAuth security state."))

        google_client_id = os.getenv("GOOGLE_CLIENT_ID")
        google_client_secret = os.getenv("GOOGLE_CLIENT_SECRET")
        redirect_uri = f"{_public_base_url()}/api/auth/google/callback"

        resp = requests.post(
            "https://oauth2.googleapis.com/token",
            data={
                "code": code,
                "client_id": google_client_id,
                "client_secret": google_client_secret,
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
            },
            timeout=10,
        )
        token_resp = resp.json()
        if resp.status_code != 200:
            return redirect(url_for("login_page", error="Google authentication failed."))

        access_token = token_resp.get("access_token")
        user_info = requests.get(
            "https://www.googleapis.com/oauth2/v2/userinfo",
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=10,
        ).json()

        email = (user_info.get("email") or "").strip().lower()
        email_verified = user_info.get("verified_email") is True
        google_id = user_info.get("id")
        full_name = clean_text(user_info.get("name"), 120) or "User"
        avatar_url = user_info.get("picture")
        if avatar_url and not is_safe_url(avatar_url, allow_relative=False):
            avatar_url = None

        if not email or not is_valid_email(email) or not email_verified:
            return redirect(url_for("login_page", error="A verified Google email address is required."))

        existing = execute_query(
            "SELECT * FROM users WHERE google_id = %s OR email = %s",
            (google_id, email),
            fetch_one=True,
        )
        is_owner_admin = email in get_owner_admin_emails()

        if existing:
            if not existing.get("is_active", True):
                return redirect(url_for("login_page", error="This account has been suspended."))
            # Strictly preserve DB role unless owner admin bootstrap applies
            new_role = "admin" if is_owner_admin else (existing.get("role") or ("admin" if existing.get("is_admin") else "user"))
            new_is_admin = new_role == "admin"
            user_data = execute_returning(
                """
                UPDATE users
                SET google_id = %s, avatar_url = %s, full_name = %s,
                    is_admin = %s, role = %s, last_login_at = CURRENT_TIMESTAMP
                WHERE id = %s
                RETURNING *
                """,
                (google_id, avatar_url, full_name, new_is_admin, new_role, existing["id"]),
            )
        else:
            role = "admin" if is_owner_admin else "user"
            user_data = execute_returning(
                """
                INSERT INTO users (email, google_id, full_name, avatar_url, is_admin, role, is_active, last_login_at)
                VALUES (%s, %s, %s, %s, %s, %s, TRUE, CURRENT_TIMESTAMP)
                RETURNING *
                """,
                (email, google_id, full_name, avatar_url, is_owner_admin, role),
            )
            db_cache.delete("overall_stats")

        if not user_data:
            return redirect(url_for("login_page", error="Database storage failed."))

        user_obj = _user_from_row(user_data)
        _establish_authenticated_session(user_obj, user_data, allow_remember=True)
        log_audit(user_obj, "google_login", "user", user_obj.id, f"Google OAuth login ({user_obj.role})")

        if next_target:
            return redirect(_safe_redirect_target(next_target))
        if user_obj.role == "admin":
            return redirect("/admin")
        if user_obj.role == "manager":
            return redirect("/manager")
        return redirect(url_for("index"))
    except Exception as e:
        app.logger.error(f"Google OAuth callback error: {e}")
        return redirect(url_for("login_page", error="Google authentication error. Please try again."))


# ── USER VAULT, SECURE GITHUB RELEASE ASSET BROKER & ORDERS ──
def _resolve_and_redirect_delivery(raw_ref, actor_user, target_label, reel_id, kind="source"):
    """Resolve encrypted GitHub Release Asset ref (or legacy https URL) and return a safe 302 redirect."""
    decrypted = decrypt_secret_field(raw_ref)
    if not decrypted:
        log_audit(actor_user, f"vault_{kind}_missing", "user_reels", reel_id, target_label)
        return jsonify({"error": "Download package is not currently configured for this item. Please contact support."}), 404

    gh_ref = parse_github_asset_ref(decrypted)
    if gh_ref is not None:
        if GITHUB_ALLOWED_OWNER and gh_ref["owner"].lower() != GITHUB_ALLOWED_OWNER.lower():
            log_audit(actor_user, "vault_download_owner_blocked", "user_reels", reel_id, f"Blocked owner mismatch for {target_label}")
            return jsonify({"error": "Repository distribution policy rejected this asset."}), 403

        github_token = (os.getenv("GITHUB_TOKEN") or "").strip()
        if not github_token:
            app.logger.error("GITHUB_TOKEN missing while resolving private GitHub Release Asset.")
            return jsonify({"error": "Secure download service is temporarily unavailable."}), 503

        gh_headers = {
            "Authorization": f"Bearer {github_token}",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "V-Royals-Studio-Vault",
            "Cache-Control": "no-cache",
        }
        owner_q = urllib.parse.quote(gh_ref["owner"], safe="")
        repo_q = urllib.parse.quote(gh_ref["repo"], safe="")
        asset_id = gh_ref.get("asset_id")
        is_latest_mode = gh_ref.get("mode") == "latest"
        used_cached_latest = False
        latest_cache_key = f"gh_latest_asset:{gh_ref['owner'].lower()}/{gh_ref['repo'].lower()}:{gh_ref.get('filename') or '*'}"

        def _resolve_latest_asset_id():
            latest_api = f"https://api.github.com/repos/{owner_q}/{repo_q}/releases/latest"
            try:
                rel_resp = requests.get(
                    latest_api,
                    headers={**gh_headers, "Accept": "application/vnd.github+json"},
                    timeout=15,
                )
            except requests.RequestException:
                log_audit(actor_user, f"vault_{kind}_github_error", "user_reels", reel_id, f"GitHub latest lookup unreachable ({target_label})")
                return None, (jsonify({"error": "Unable to reach release distribution server. Please try again."}), 502)

            if rel_resp.status_code == 404:
                log_audit(actor_user, f"vault_{kind}_asset_not_found", "user_reels", reel_id, f"No latest release found ({target_label})")
                return None, (jsonify({"error": "No published release found for this project yet."}), 404)
            if rel_resp.status_code != 200:
                log_audit(actor_user, f"vault_{kind}_github_status", "user_reels", reel_id, f"GitHub latest HTTP {rel_resp.status_code} ({target_label})")
                return None, (jsonify({"error": "Could not resolve the latest release right now."}), 502)

            assets = (rel_resp.json() or {}).get("assets") or []
            wanted = gh_ref.get("filename")
            if wanted:
                chosen = next((a for a in assets if str(a.get("name") or "").lower() == wanted.lower()), None)
            else:
                chosen = next((a for a in assets if str(a.get("name") or "").lower().endswith(".zip")), None) or (assets[0] if assets else None)
            if not chosen or not chosen.get("id"):
                log_audit(actor_user, f"vault_{kind}_asset_not_found", "user_reels", reel_id, f"No matching asset in latest release ({target_label})")
                return None, (jsonify({"error": "No downloadable package file found in the latest release."}), 404)
            resolved_id = int(chosen["id"])
            db_cache.set(latest_cache_key, resolved_id)
            return resolved_id, None

        # Auto-resolve latest published GitHub Release asset when using github://owner/repo/latest[/filename]
        if is_latest_mode:
            cached_aid = db_cache.get(latest_cache_key, timeout=60)
            if cached_aid:
                asset_id = int(cached_aid)
                used_cached_latest = True
            else:
                asset_id, err_resp = _resolve_latest_asset_id()
                if err_resp:
                    return err_resp

        api_url = f"https://api.github.com/repos/{owner_q}/{repo_q}/releases/assets/{int(asset_id)}"
        try:
            gh_resp = requests.get(
                api_url,
                headers={**gh_headers, "Accept": "application/octet-stream"},
                allow_redirects=False,
                timeout=15,
            )
        except requests.RequestException:
            log_audit(actor_user, f"vault_{kind}_github_error", "user_reels", reel_id, f"GitHub API unreachable ({target_label})")
            return jsonify({"error": "Unable to reach release distribution server. Please try again."}), 502

        # If a cached latest asset_id was deleted/replaced by a new release, evict and re-resolve once.
        if gh_resp.status_code == 404 and is_latest_mode and used_cached_latest:
            db_cache.delete(latest_cache_key)
            asset_id, err_resp = _resolve_latest_asset_id()
            if err_resp:
                return err_resp
            api_url = f"https://api.github.com/repos/{owner_q}/{repo_q}/releases/assets/{int(asset_id)}"
            try:
                gh_resp = requests.get(
                    api_url,
                    headers={**gh_headers, "Accept": "application/octet-stream"},
                    allow_redirects=False,
                    timeout=15,
                )
            except requests.RequestException:
                log_audit(actor_user, f"vault_{kind}_github_error", "user_reels", reel_id, f"GitHub API unreachable ({target_label})")
                return jsonify({"error": "Unable to reach release distribution server. Please try again."}), 502

        if gh_resp.status_code in (301, 302, 303, 307, 308):
            location = gh_resp.headers.get("Location", "")
            if not is_allowed_github_redirect(location):
                log_audit(actor_user, f"vault_{kind}_bad_redirect", "user_reels", reel_id, f"Disallowed redirect host ({target_label})")
                return jsonify({"error": "Distribution redirect failed security verification."}), 502

            log_audit(actor_user, f"vault_{kind}_authorized", "user_reels", reel_id, f"GitHub asset redirect for {target_label}")
            resp = redirect(location, code=302)
            resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
            resp.headers["Referrer-Policy"] = "no-referrer"
            return resp

        if gh_resp.status_code == 404:
            log_audit(actor_user, f"vault_{kind}_asset_not_found", "user_reels", reel_id, f"GitHub 404 for {target_label}")
            return jsonify({"error": "Release package was not found. Please contact support."}), 404

        log_audit(actor_user, f"vault_{kind}_github_status", "user_reels", reel_id, f"GitHub HTTP {gh_resp.status_code} ({target_label})")
        return jsonify({"error": "Could not authorize release download right now."}), 502

    # Controlled migration fallback for legacy https:// Google Drive / URLs
    if ALLOW_LEGACY_DRIVE_REDIRECT and is_safe_url(decrypted, allow_relative=False):
        target_url = decrypted
        if "drive.google.com" in target_url and kind == "source":
            m1 = re.search(r"/file/d/([a-zA-Z0-9_-]+)", target_url)
            m2 = re.search(r"[?&]id=([a-zA-Z0-9_-]+)", target_url)
            fid = (m1 and m1.group(1)) or (m2 and m2.group(1))
            if fid:
                target_url = f"https://drive.google.com/uc?export=download&id={fid}"
        log_audit(actor_user, f"vault_{kind}_legacy_redirect", "user_reels", reel_id, f"Legacy redirect for {target_label}")
        resp = redirect(target_url, code=302)
        resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        resp.headers["Referrer-Policy"] = "no-referrer"
        return resp

    log_audit(actor_user, f"vault_{kind}_blocked", "user_reels", reel_id, f"Disallowed delivery target ({target_label})")
    return jsonify({"error": "This download target is blocked by security policy."}), 403


@app.route("/api/user/reels")
@login_required
def get_user_reels():
    """Return owned vault item metadata only — NEVER expose raw decrypted repo/Drive URLs."""
    cache_key = f"user_reels_v2_{current_user.id}"
    cached = db_cache.get(cache_key, timeout=60)
    if cached is not None:
        return jsonify(cached)
    rows = execute_query(
        "SELECT id, title, drive_link, guide_link, created_at FROM user_reels WHERE user_id = %s ORDER BY created_at DESC",
        (current_user.id,),
        fetch=True,
    )
    result = []
    for r in (rows or []):
        dec_src = decrypt_secret_field(r.get("drive_link"))
        dec_guide = decrypt_secret_field(r.get("guide_link")) if r.get("guide_link") else ""
        result.append({
            "id": r["id"],
            "title": r["title"],
            "has_source": bool(dec_src),
            "has_guide": bool(dec_guide),
            "source_kind": get_delivery_source_kind(dec_src),
            "download_url": f"/api/vault/download/{r['id']}" if dec_src else None,
            "guide_url": f"/api/vault/guide/{r['id']}" if dec_guide else None,
            "created_at": r["created_at"],
        })
    db_cache.set(cache_key, result)
    return jsonify(result)


@app.route("/api/vault/download/<int:reel_id>")
@login_required
@rate_limit(limit=10, period=600, persistent=True)
def vault_download_asset(reel_id):
    """Authorize ownership in Neon DB and redirect via GitHub Release Asset API (no raw URL leaks)."""
    owned_row = execute_query(
        "SELECT id, user_id, title, drive_link FROM user_reels WHERE id = %s AND user_id = %s",
        (reel_id, current_user.id),
        fetch_one=True,
    )
    if not owned_row:
        exists_row = execute_query("SELECT id FROM user_reels WHERE id = %s", (reel_id,), fetch_one=True)
        log_audit(current_user, "vault_download_denied", "user_reels", reel_id, "Cross-user or unowned download attempt" if exists_row else "Unknown reel_id")
        if exists_row:
            return jsonify({"error": "Access denied. You do not own this project."}), 403
        return jsonify({"error": "Project item not found in your vault."}), 404

    return _resolve_and_redirect_delivery(owned_row.get("drive_link"), current_user, owned_row.get("title") or "Asset", reel_id, kind="download")


@app.route("/api/vault/guide/<int:reel_id>")
@login_required
@rate_limit(limit=15, period=600, persistent=True)
def vault_download_guide(reel_id):
    """Authorize ownership and deliver setup guide without exposing stored private URLs."""
    owned_row = execute_query(
        "SELECT id, user_id, title, guide_link FROM user_reels WHERE id = %s AND user_id = %s",
        (reel_id, current_user.id),
        fetch_one=True,
    )
    if not owned_row:
        exists_row = execute_query("SELECT id FROM user_reels WHERE id = %s", (reel_id,), fetch_one=True)
        log_audit(current_user, "vault_guide_denied", "user_reels", reel_id, "Cross-user or unowned guide attempt" if exists_row else "Unknown reel_id")
        if exists_row:
            return jsonify({"error": "Access denied. You do not own this project."}), 403
        return jsonify({"error": "Guide not found in your vault."}), 404

    return _resolve_and_redirect_delivery(owned_row.get("guide_link"), current_user, owned_row.get("title") or "Guide", reel_id, kind="guide")


@app.route("/api/user/orders")
@login_required
def get_user_orders():
    rows = execute_query(
        """
        SELECT id, product_title, razorpay_order_id, razorpay_payment_id,
               base_amount, discount_amount, tax_amount, amount, currency,
               coupon_code, status, invoice_sent, created_at
        FROM payments
        WHERE user_id = %s AND status IN ('captured', 'manual', 'refunded')
        ORDER BY created_at DESC
        """,
        (current_user.id,),
        fetch=True,
    )
    return jsonify(rows if rows else [])


@app.route("/api/user/orders/<int:order_id>/resend-invoice", methods=["POST"])
@login_required
@rate_limit(limit=3, period=120)
def user_resend_invoice(order_id):
    order = execute_query(
        "SELECT * FROM payments WHERE id = %s AND user_id = %s AND status IN ('captured', 'manual')",
        (order_id, current_user.id),
        fetch_one=True,
    )
    if not order:
        return jsonify({"error": "Order receipt not found."}), 404

    cfg = get_site_configs(public_only=True)
    tax_rate = cfg.get("tax_rate_percent", 12)
    currency = cfg.get("currency_symbol", "₹")

    ok, err = send_invoice_email(
        current_user.email,
        current_user.full_name,
        order.get("product_title") or "Digital Product",
        float(order.get("base_amount") or order["amount"]),
        float(order.get("discount_amount") or 0),
        float(order.get("tax_amount") or 0),
        float(order["amount"]),
        order.get("razorpay_payment_id") or "MANUAL",
        order.get("razorpay_order_id") or f"ORD-{order['id']}",
        _public_base_url(),
        currency=currency,
        tax_rate=tax_rate,
    )
    if ok:
        execute_query("UPDATE payments SET invoice_sent = TRUE, updated_at = CURRENT_TIMESTAMP WHERE id = %s", (order_id,))
        return jsonify({"success": True, "message": "Invoice email sent to your inbox."})
    return jsonify({"error": "Could not send invoice email right now." if is_prod else f"Could not send invoice email: {err}"}), 500


# ── YOUTUBE & STATS ──
@app.route("/api/stats/youtube")
def get_youtube_stats():
    cfg = get_site_configs(public_only=True)
    channel_id = cfg.get("youtube_channel_id") or None
    cached = db_cache.get(f"yt_stats_{channel_id}", timeout=120)
    if cached is not None:
        return jsonify(cached)

    yt = YouTubeStats(channel_id=channel_id)
    data = yt.fetch_stats()
    if "error" not in data:
        data["formatted_subs"] = yt.format_number(data["subscribers"])
        data["formatted_views"] = yt.format_number(data["views"])
        data["full_subs"] = data["subscribers"]
        data["full_views"] = data["views"]
        db_cache.set(f"yt_stats_{channel_id}", data)
    return jsonify(data)


@app.route("/api/youtube/videos")
def get_youtube_videos():
    cfg = get_site_configs(public_only=True)
    channel_id = cfg.get("youtube_channel_id") or None
    page_token = request.args.get("pageToken")
    yt = YouTubeStats(channel_id=channel_id)
    return jsonify(yt.fetch_recent_videos(count=6, page_token=page_token))


@app.route("/api/youtube/search")
def search_youtube_videos():
    cfg = get_site_configs(public_only=True)
    channel_id = cfg.get("youtube_channel_id") or None
    query = clean_text(request.args.get("q", ""), 100) or ""
    yt = YouTubeStats(channel_id=channel_id)
    return jsonify(yt.search_videos(query=query, count=6))


@app.route("/api/stats/overall")
def get_overall_stats():
    cached = db_cache.get("overall_stats", timeout=60)
    if cached is not None:
        return jsonify(cached)
    stats = StudioStats.get_overall_stats()
    db_cache.set("overall_stats", stats)
    return jsonify(stats)


# ── PRICING & STORE ──
@app.route("/api/pricing")
def get_pricing():
    cached = db_cache.get("pricing", timeout=180)
    if cached is not None:
        return jsonify(cached)
    rows = execute_query(
        "SELECT * FROM service_pricing WHERE COALESCE(is_active, TRUE) = TRUE ORDER BY sort_order ASC, id ASC",
        fetch=True,
    )
    if rows is None:
        return jsonify({"error": "Failed to fetch pricing"}), 500

    pricing = []
    for row in rows:
        base = float(row["base_price"])
        sale = float(row["sale_price"]) if row.get("sale_price") is not None else base
        disc_percent = ((base - sale) / base) * 100 if base > sale and base > 0 else 0
        features_raw = row.get("features") or ""
        features = [f.strip() for f in features_raw.split("|") if f.strip()] if features_raw else []
        pricing.append({
            "id": row["id"],
            "service": row["service_name"],
            "category": row["category"],
            "original_price": base,
            "discount_percent": round(disc_percent, 1),
            "discounted_price": sale,
            "description": row.get("description") or "",
            "features": features,
            "delivery_time": row.get("delivery_time") or "",
            "is_featured": bool(row.get("is_featured", False)),
        })
    db_cache.set("pricing", pricing)
    return jsonify(pricing)


def _parse_gallery_json(raw_json, primary_thumb=""):
    items = []
    seen = set()
    if primary_thumb:
        items.append({"media_type": "image", "url": primary_thumb})
        seen.add(primary_thumb)
    if raw_json:
        try:
            parsed = json.loads(raw_json) if isinstance(raw_json, str) else raw_json
            if isinstance(parsed, list):
                for entry in parsed[:12]:
                    if isinstance(entry, str):
                        u = clean_drive_url(entry.strip())
                        if u and u not in seen:
                            items.append({"media_type": "image", "url": u})
                            seen.add(u)
                    elif isinstance(entry, dict):
                        mtype = "video" if str(entry.get("media_type")).lower() == "video" else "image"
                        u = normalize_media_url(entry.get("url") or "", mtype)
                        if u and u not in seen:
                            items.append({"media_type": mtype, "url": u})
                            seen.add(u)
        except Exception:
            pass
    return items


def _get_store_sales_map():
    rows = execute_query(
        """
        SELECT sp.id, COUNT(pay.id) AS paid_sales
        FROM store_products sp
        LEFT JOIN payments pay
          ON (pay.product_id = sp.id OR (pay.product_id IS NULL AND LOWER(pay.product_title) = LOWER(sp.title)))
         AND pay.status IN ('captured', 'manual')
        GROUP BY sp.id
        """,
        fetch=True,
    ) or []
    return {int(r["id"]): int(r.get("paid_sales") or 0) for r in rows}


def _format_store_product(row, include_private_links=False, sales_map=None):
    base = float(row["price"])
    sale = float(row["sale_price"]) if row.get("sale_price") is not None else base
    disc_percent = ((base - sale) / base) * 100 if base > sale and base > 0 else 0
    thumb = clean_drive_url(row.get("thumbnail_url") or "")
    gallery = _parse_gallery_json(row.get("gallery_json"), primary_thumb=thumb)
    sales_count = (sales_map or {}).get(row["id"], 0)
    if sales_count == 0:
        sales_count = int(row.get("downloads_count") or 0)
    payload = {
        "id": encrypt_id(row["id"]),
        "raw_id": row["id"] if include_private_links else None,
        "title": row["title"],
        "description": row.get("description") or "",
        "original_price": base,
        "sale_price": sale,
        "discount_percent": round(disc_percent, 1),
        "thumbnail": thumb,
        "gallery": gallery,
        "tech_stack": row.get("tech_stack") or "",
        "category": row.get("category") or "project",
        "is_public": bool(row.get("is_public", True)),
        "badge_text": row.get("badge_text") or "",
        "demo_url": row.get("demo_url") or "",
        "version": row.get("version") or "1.0",
        "downloads_count": int(row.get("downloads_count") or 0),
        "sales_count": sales_count,
        "created_at": row["created_at"].isoformat() if row.get("created_at") else None,
    }
    if include_private_links:
        payload["source_code_link"] = decrypt_secret_field(row.get("source_code_link"))
        payload["guide_link"] = decrypt_secret_field(row.get("guide_link")) if row.get("guide_link") else ""
        payload["gallery_json"] = row.get("gallery_json") or ""
    return payload


@app.route("/api/store")
def get_store_products():
    show_all = request.args.get("all") == "true"
    sort_mode = (request.args.get("sort") or "").strip().lower()
    is_staff = current_user.is_authenticated and getattr(current_user, "is_manager", False)

    if not show_all or not is_staff:
        cache_key = f"store_products_{sort_mode or 'default'}"
        cached = db_cache.get(cache_key, timeout=120)
        if cached is not None:
            return jsonify(cached)

    if show_all and is_staff:
        rows = execute_query("SELECT * FROM store_products ORDER BY created_at DESC", fetch=True)
    else:
        rows = execute_query("SELECT * FROM store_products WHERE is_public = TRUE ORDER BY created_at DESC", fetch=True)

    if rows is None:
        return jsonify({"error": "Failed to fetch store products"}), 500

    sales_map = _get_store_sales_map()
    products = [_format_store_product(r, include_private_links=is_staff, sales_map=sales_map) for r in rows]
    max_sales = max((p["sales_count"] for p in products), default=0)
    for p in products:
        p["is_top_sold"] = max_sales > 0 and p["sales_count"] == max_sales

    if sort_mode == "top":
        products.sort(key=lambda p: (p["sales_count"], p["discount_percent"]), reverse=True)

    if not show_all or not is_staff:
        db_cache.set(f"store_products_{sort_mode or 'default'}", products)
    return jsonify(products)


@app.route("/api/store/<product_id>")
def get_single_product(product_id):
    real_id = decrypt_id(product_id)
    if real_id is None:
        return jsonify({"error": "Invalid Product ID format"}), 400

    p = execute_query("SELECT * FROM store_products WHERE id = %s", (real_id,), fetch_one=True)
    if not p:
        return jsonify({"error": "Product not found"}), 404

    is_staff = current_user.is_authenticated and getattr(current_user, "is_manager", False)
    owned_reel = None

    if current_user.is_authenticated and not is_staff:
        owned_reel = execute_query(
            "SELECT id, drive_link, guide_link FROM user_reels WHERE user_id = %s AND LOWER(title) = LOWER(%s) ORDER BY created_at DESC LIMIT 1",
            (current_user.id, p["title"]),
            fetch_one=True,
        )

    has_access = is_staff or (owned_reel is not None)
    if not p.get("is_public", True) and not has_access:
        return jsonify({"error": "Access denied. This is a private product."}), 403

    cfg = get_site_configs(public_only=True)
    # Never expose raw source_code_link or guide_link to regular customers (staff-only!)
    data = _format_store_product(p, include_private_links=is_staff)
    data["tax_rate_percent"] = float(cfg.get("tax_rate_percent", 12))
    data["currency_symbol"] = cfg.get("currency_symbol", "₹")
    data["owned"] = owned_reel is not None
    if owned_reel is not None:
        dec_src = decrypt_secret_field(owned_reel.get("drive_link"))
        dec_guide = decrypt_secret_field(owned_reel.get("guide_link")) if owned_reel.get("guide_link") else ""
        data["vault_id"] = owned_reel["id"]
        data["download_url"] = f"/api/vault/download/{owned_reel['id']}" if dec_src else None
        data["guide_url"] = f"/api/vault/guide/{owned_reel['id']}" if dec_guide else None
    return jsonify(data)


def _compute_order_totals(base_price, discount_amount, tax_rate):
    """Single source of truth for checkout totals in INR + integer paise."""
    base_clean = round(max(0.0, float(base_price)), 2)
    disc_clean = round(min(base_clean, max(0.0, float(discount_amount))), 2)
    taxable = round(max(0.0, base_clean - disc_clean), 2)
    tax = round(taxable * (float(tax_rate) / 100.0), 2) if taxable > 0 else 0.0
    total = round(taxable + tax, 2)
    amount_paise = int(round(total * 100))
    return {
        "base_price": base_clean,
        "discount_amount": disc_clean,
        "taxable_amount": taxable,
        "tax_amount": tax,
        "total_amount": total,
        "amount_paise": amount_paise,
        "is_free": amount_paise == 0,
    }


def _evaluate_coupon(code_raw, base_price, product_id=None):
    if not code_raw or not isinstance(code_raw, str):
        return None, 0.0, "No coupon provided."
    code = clean_text(code_raw, 50).upper()
    if not code:
        return None, 0.0, "Invalid coupon code."

    coupon = execute_query("SELECT * FROM coupons WHERE UPPER(code) = %s", (code,), fetch_one=True)
    if not coupon or not coupon.get("is_active", True):
        return None, 0.0, "Promo code is invalid or inactive."
    if coupon.get("expires_at") and coupon["expires_at"] < datetime.utcnow():
        return None, 0.0, "Promo code has expired."
    max_uses = int(coupon.get("max_uses") or 0)
    used_count = int(coupon.get("used_count") or 0)
    if max_uses > 0 and used_count >= max_uses:
        return None, 0.0, "Promo code usage limit reached."

    restricted_pid = coupon.get("applicable_product_id")
    if restricted_pid is not None:
        if product_id is None or int(product_id) != int(restricted_pid):
            prod_row = execute_query("SELECT title FROM store_products WHERE id = %s", (restricted_pid,), fetch_one=True)
            prod_name = prod_row["title"] if prod_row else "a specific product"
            return None, 0.0, f'This promo code is only valid for "{prod_name}".'

    min_order = float(coupon.get("min_order_amount") or 0)
    if base_price < min_order:
        return None, 0.0, f"Minimum order value of ₹{min_order:.0f} required for this code."

    dval = float(coupon.get("discount_value") or 0)
    if coupon["discount_type"] == "percent":
        discount = round(min(base_price, base_price * (min(dval, 95.0) / 100.0)), 2)
    else:
        discount = round(min(base_price, max(0.0, dval)), 2)
    return coupon, discount, None


@app.route("/api/store/validate-coupon", methods=["POST"])
@rate_limit(limit=15, period=60)
def validate_coupon_endpoint():
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({"error": "Invalid request."}), 400
    product_id = decrypt_id(data.get("product_id"))
    code = data.get("coupon_code") or ""
    if product_id is None:
        return jsonify({"error": "Invalid product ID."}), 400

    product = execute_query("SELECT * FROM store_products WHERE id = %s AND is_public = TRUE", (product_id,), fetch_one=True)
    if not product:
        return jsonify({"error": "Product not found."}), 404

    base_price = float(product["sale_price"]) if product.get("sale_price") is not None else float(product["price"])
    coupon, discount, err = _evaluate_coupon(code, base_price, product_id=product_id)
    if err:
        return jsonify({"error": err}), 400

    cfg = get_site_configs(public_only=True)
    tax_rate = float(cfg.get("tax_rate_percent", 12))
    totals = _compute_order_totals(base_price, discount, tax_rate)
    return jsonify({
        "valid": True,
        "code": coupon["code"],
        "applicable_product_id": encrypt_id(coupon["applicable_product_id"]) if coupon.get("applicable_product_id") else None,
        **totals,
    })


# ── PAYMENT & CHECKOUT ──
@app.route("/api/payment/create-order", methods=["POST"])
@login_required
@rate_limit(limit=10, period=60, persistent=True)
def payment_create_order():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Invalid request body"}), 400

    product_id = decrypt_id(data.get("product_id"))
    if product_id is None:
        return jsonify({"error": "Invalid Product ID format"}), 400

    product = execute_query("SELECT * FROM store_products WHERE id = %s AND is_public = TRUE", (product_id,), fetch_one=True)
    if not product:
        return jsonify({"error": "Product not found"}), 404

    already_owned = execute_query(
        "SELECT 1 FROM user_reels WHERE user_id = %s AND LOWER(title) = LOWER(%s)",
        (current_user.id, product["title"]),
        fetch_one=True,
    )
    if already_owned:
        return jsonify({"error": "You already own this project in your Vault!"}), 400

    base_price = float(product["sale_price"]) if product.get("sale_price") is not None else float(product["price"])
    discount_amount = 0.0
    applied_code = None

    coupon_raw = data.get("coupon_code")
    if coupon_raw and str(coupon_raw).strip():
        coupon, discount_amount, c_err = _evaluate_coupon(str(coupon_raw), base_price, product_id=product_id)
        if c_err:
            return jsonify({"error": c_err}), 400
        applied_code = coupon["code"]

    cfg = get_site_configs(public_only=True)
    tax_rate = float(cfg.get("tax_rate_percent", 12))
    totals = _compute_order_totals(base_price, discount_amount, tax_rate)
    tax = totals["tax_amount"]
    total_price = totals["total_amount"]
    amount_paise = totals["amount_paise"]

    # Handle verified 100%-discounted ₹0.00 orders without charging ₹1.12 on Razorpay
    if amount_paise == 0:
        if not applied_code:
            return jsonify({"error": "Zero-amount checkout requires a valid promo code."}), 400
        redeemed = execute_returning(
            """
            UPDATE coupons
            SET used_count = COALESCE(used_count, 0) + 1
            WHERE UPPER(code) = UPPER(%s)
              AND is_active = TRUE
              AND (expires_at IS NULL OR expires_at > CURRENT_TIMESTAMP)
              AND (max_uses = 0 OR used_count < max_uses)
            RETURNING code
            """,
            (applied_code,),
        )
        if not redeemed:
            return jsonify({"error": "Promo code usage limit reached or expired."}), 400

        free_order_id = f"FREE-P{product_id}-U{current_user.id}-{secrets.token_hex(4).upper()}"
        free_pay_id = f"PROMO-{applied_code[:16]}-{secrets.token_hex(3).upper()}"
        order_row = execute_returning(
            """
            INSERT INTO payments (
                user_id, user_email, product_id, product_title,
                razorpay_order_id, razorpay_payment_id, base_amount, discount_amount, tax_amount,
                amount, currency, coupon_code, status, notes
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 0, 0, 'INR', %s, 'captured', %s)
            RETURNING id
            """,
            (
                current_user.id,
                current_user.email,
                product_id,
                product["title"],
                free_order_id,
                free_pay_id,
                totals["base_price"],
                totals["discount_amount"],
                applied_code,
                f"100% promo redemption ({applied_code})",
            ),
        )
        execute_query(
            "INSERT INTO user_reels (user_id, title, drive_link, guide_link, notes) VALUES (%s, %s, %s, %s, %s)",
            (
                current_user.id,
                product["title"],
                encrypt_secret_field(product.get("source_code_link") or ""),
                encrypt_secret_field(product.get("guide_link")),
                f"Claimed free via promo {applied_code}",
            ),
        )
        _invalidate_user_reels_cache(current_user.id)
        execute_query(
            "UPDATE store_products SET downloads_count = COALESCE(downloads_count, 0) + 1 WHERE id = %s",
            (product_id,),
        )
        _clear_store_caches()
        log_audit(current_user, "payment_free_promo_unlocked", "payment", order_row["id"] if order_row else None, f"Promo {applied_code} unlocked {product['title']} for ₹0.00")

        auto_inv = str(get_config_value("auto_invoice_email", "true")).lower() in ("true", "1", "yes")
        if auto_inv and current_user.email and order_row:
            inv_ok, _ = send_invoice_email(
                current_user.email,
                current_user.full_name,
                product["title"],
                totals["base_price"],
                totals["discount_amount"],
                0.0,
                0.0,
                free_pay_id,
                free_order_id,
                _public_base_url(),
                currency=cfg.get("currency_symbol", "₹"),
                tax_rate=tax_rate,
            )
            if inv_ok:
                execute_query("UPDATE payments SET invoice_sent = TRUE WHERE id = %s", (order_row["id"],))

        return jsonify({
            "free_order": True,
            "success": True,
            "order_id": free_order_id,
            "amount": 0,
            "redirect": "my-reels.html",
            "message": f"Promo {applied_code} applied! Unlocked {product['title']} in your Client Vault.",
        })

    if amount_paise < 100:
        return jsonify({
            "error": f"Razorpay requires a minimum payable amount of ₹1.00 (current total is ₹{total_price:.2f})."
        }), 400

    if not razorpay_client:
        return jsonify({"error": "Payment gateway is not configured on the server."}), 500

    try:
        order_receipt = f"vrs_p{product_id}_u{current_user.id}_{int(time.time())}"
        razorpay_order = razorpay_client.order.create(data={
            "amount": amount_paise,
            "currency": "INR",
            "receipt": order_receipt,
            "notes": {
                "product_id": str(product_id),
                "user_id": str(current_user.id),
                "product_title": product["title"][:100],
                "coupon_code": applied_code or "",
            },
        })

        # Persist pending order server-side so verification cannot be swapped to another product
        execute_query(
            """
            INSERT INTO payments (
                user_id, user_email, product_id, product_title,
                razorpay_order_id, base_amount, discount_amount, tax_amount,
                amount, currency, coupon_code, status
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'INR', %s, 'created')
            """,
            (
                current_user.id,
                current_user.email,
                product_id,
                product["title"],
                razorpay_order["id"],
                base_price,
                discount_amount,
                tax,
                total_price,
                applied_code,
            ),
        )

        return jsonify({
            "key_id": RAZORPAY_KEY_ID,
            "amount": razorpay_order["amount"],
            "currency": razorpay_order["currency"],
            "order_id": razorpay_order["id"],
            "product_title": product["title"],
            "user_name": current_user.full_name,
            "user_email": current_user.email,
        })
    except Exception as e:
        app.logger.error(f"Error creating Razorpay order: {e}")
        return jsonify({"error": "Failed to initiate checkout. Please try again."}), 500


@app.route("/api/payment/verify", methods=["POST"])
@login_required
@rate_limit(limit=10, period=60, persistent=True)
def payment_verify():
    if not razorpay_client:
        return jsonify({"error": "Payment gateway not configured."}), 500

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Invalid request body"}), 400

    razorpay_payment_id = clean_text(data.get("razorpay_payment_id"), 120)
    razorpay_order_id = clean_text(data.get("razorpay_order_id"), 120)
    razorpay_signature = clean_text(data.get("razorpay_signature"), 256)
    product_id = decrypt_id(data.get("product_id"))

    if not all([razorpay_payment_id, razorpay_order_id, razorpay_signature]) or product_id is None:
        return jsonify({"error": "Missing or invalid payment verification parameters."}), 400

    # Verify Razorpay cryptographic signature
    try:
        razorpay_client.utility.verify_payment_signature({
            "razorpay_order_id": razorpay_order_id,
            "razorpay_payment_id": razorpay_payment_id,
            "razorpay_signature": razorpay_signature,
        })
    except razorpay.errors.SignatureVerificationError:
        log_audit(current_user, "payment_signature_tamper", "payment", razorpay_order_id, "Signature mismatch")
        return jsonify({"error": "Payment signature verification failed."}), 400

    # Replay & ownership verification against server-side order record
    existing_pay_id = execute_query(
        "SELECT 1 FROM payments WHERE razorpay_payment_id = %s",
        (razorpay_payment_id,),
        fetch_one=True,
    )
    if existing_pay_id:
        return jsonify({"error": "This payment has already been processed."}), 400

    order_row = execute_query(
        "SELECT * FROM payments WHERE razorpay_order_id = %s",
        (razorpay_order_id,),
        fetch_one=True,
    )
    if not order_row:
        return jsonify({"error": "Order record not found on server."}), 404
    if order_row.get("user_id") != current_user.id or order_row.get("product_id") != product_id:
        log_audit(current_user, "payment_order_mismatch", "payment", razorpay_order_id, f"User/Product mismatch: pid={product_id}")
        return jsonify({"error": "Order verification mismatch."}), 403
    if order_row.get("status") != "created":
        return jsonify({"error": "This order has already been processed or is not payable."}), 400

    # Server-side payment amount, currency, order binding, and status check via Razorpay API
    expected_paise = int(round(float(order_row.get("amount") or 0) * 100))
    expected_currency = (order_row.get("currency") or "INR").upper()
    if hasattr(razorpay_client, "payment") and hasattr(razorpay_client.payment, "fetch"):
        try:
            rp_payment = razorpay_client.payment.fetch(razorpay_payment_id)
            if isinstance(rp_payment, dict):
                rp_amount = int(rp_payment.get("amount") or -1)
                rp_currency = str(rp_payment.get("currency") or "").upper()
                rp_order = str(rp_payment.get("order_id") or "")
                rp_status = str(rp_payment.get("status") or "").lower()
                if rp_order != razorpay_order_id or rp_amount != expected_paise or rp_currency != expected_currency or rp_status not in ("captured", "authorized"):
                    log_audit(current_user, "payment_amount_mismatch", "payment", razorpay_order_id, f"expected={expected_paise} {expected_currency}, got={rp_amount} {rp_currency} status={rp_status}")
                    return jsonify({"error": "Payment amount or status verification failed."}), 400
        except Exception as e:
            app.logger.error(f"Razorpay payment fetch check failed: {type(e).__name__}")
            return jsonify({"error": "Unable to confirm payment status with gateway. Please retry shortly."}), 502

    product = execute_query("SELECT * FROM store_products WHERE id = %s", (product_id,), fetch_one=True)
    if not product:
        return jsonify({"error": "Product not found."}), 404

    # Atomic state transition FIRST prevents concurrent TOCTOU duplicate unlocks
    captured_row = execute_returning(
        """
        UPDATE payments
        SET razorpay_payment_id = %s, status = 'captured', updated_at = CURRENT_TIMESTAMP
        WHERE id = %s AND status = 'created'
        RETURNING id
        """,
        (razorpay_payment_id, order_row["id"]),
    )
    if not captured_row:
        return jsonify({"error": "This order has already been captured."}), 400

    # Grant vault access if not already present
    existing_reel = execute_query(
        "SELECT 1 FROM user_reels WHERE user_id = %s AND LOWER(title) = LOWER(%s)",
        (current_user.id, product["title"]),
        fetch_one=True,
    )
    if not existing_reel:
        execute_query(
            "INSERT INTO user_reels (user_id, title, drive_link, guide_link) VALUES (%s, %s, %s, %s)",
            (
                current_user.id,
                product["title"],
                encrypt_secret_field(product.get("source_code_link") or ""),
                encrypt_secret_field(product.get("guide_link")),
            ),
        )
        _invalidate_user_reels_cache(current_user.id)

    execute_query(
        "UPDATE store_products SET downloads_count = COALESCE(downloads_count, 0) + 1 WHERE id = %s",
        (product_id,),
    )
    _clear_store_caches()
    if order_row.get("coupon_code"):
        execute_query(
            "UPDATE coupons SET used_count = COALESCE(used_count, 0) + 1 WHERE UPPER(code) = UPPER(%s)",
            (order_row["coupon_code"],),
        )

    log_audit(current_user, "payment_captured", "payment", order_row["id"], f"Captured ₹{order_row['amount']} for {product['title']}")

    # Send invoice synchronously so serverless deployments don't drop background threads
    invoice_sent = False
    auto_inv = str(get_config_value("auto_invoice_email", "true")).lower() in ("true", "1", "yes")
    if auto_inv and current_user.email:
        cfg = get_site_configs(public_only=True)
        invoice_sent, _ = send_invoice_email(
            current_user.email,
            current_user.full_name,
            product["title"],
            float(order_row.get("base_amount") or order_row["amount"]),
            float(order_row.get("discount_amount") or 0),
            float(order_row.get("tax_amount") or 0),
            float(order_row["amount"]),
            razorpay_payment_id,
            razorpay_order_id,
            _public_base_url(),
            currency=cfg.get("currency_symbol", "₹"),
            tax_rate=cfg.get("tax_rate_percent", 12),
        )
        if invoice_sent:
            execute_query("UPDATE payments SET invoice_sent = TRUE WHERE id = %s", (order_row["id"],))

    return jsonify({
        "success": True,
        "invoice_sent": invoice_sent,
        "message": "Payment verified and project access unlocked!",
    })


# ── REVIEWS ──
@app.route("/api/reviews")
def get_reviews():
    cached = db_cache.get("reviews", timeout=60)
    if cached is not None:
        return jsonify(cached)
    reviews = execute_query(
        "SELECT id, user_name, user_role, rating, comment, avatar_url, item_name, is_featured, created_at FROM reviews WHERE COALESCE(is_approved, TRUE) = TRUE ORDER BY is_featured DESC, created_at DESC",
        fetch=True,
    )
    result = reviews if reviews else []
    db_cache.set("reviews", result)
    return jsonify(result)


@app.route("/api/reviews/submit", methods=["POST"])
@login_required
@rate_limit(limit=5, period=60)
def submit_review():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Invalid request body"}), 400

    item_name = clean_text(data.get("item_name"), 255)
    comment = clean_text(data.get("comment"), 1000, allow_newlines=True)
    try:
        rating = int(data.get("rating", 5))
    except (ValueError, TypeError):
        return jsonify({"error": "Rating must be an integer"}), 400

    if rating < 1 or rating > 5:
        return jsonify({"error": "Rating must be between 1 and 5"}), 400
    if not comment or len(comment) < 3:
        return jsonify({"error": "Comment must be at least 3 characters."}), 400
    if contains_links(comment):
        return jsonify({"error": "Links/URLs are not allowed in reviews."}), 400
    if not item_name:
        return jsonify({"error": "Item name is required"}), 400

    access_check = execute_query(
        "SELECT 1 FROM user_reels WHERE user_id = %s AND LOWER(title) = LOWER(%s)",
        (current_user.id, item_name),
        fetch_one=True,
    )
    if not access_check:
        return jsonify({"error": "You can only review projects assigned to your account."}), 403

    execute_query(
        "INSERT INTO reviews (user_id, user_name, rating, comment, avatar_url, item_name, is_approved) VALUES (%s, %s, %s, %s, %s, %s, TRUE)",
        (current_user.id, current_user.full_name, rating, comment, current_user.avatar_url, item_name),
    )
    db_cache.delete("reviews")
    db_cache.delete("overall_stats")
    return jsonify({"success": True, "message": "Review submitted successfully!"})


# ── CONTACT & OTP ──
def generate_otp_signature(email, otp, expiration):
    secret = app.secret_key.encode()
    message = f"{email}:{otp}:{expiration}".encode()
    return hmac.new(secret, message, hashlib.sha256).hexdigest()


@app.route("/api/contact/send-otp", methods=["POST"])
@rate_limit(limit=3, period=60)
def send_contact_otp():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Invalid request body"}), 400

    email_addr = (data.get("email") or "").strip().lower()
    name = clean_text(data.get("name"), 100)

    if not email_addr or not name:
        return jsonify({"error": "Name and email are required"}), 400
    if not is_safe_for_headers(name) or not is_safe_for_headers(email_addr):
        return jsonify({"error": "Invalid characters in name or email."}), 400
    if len(name) < 2:
        return jsonify({"error": "Name must be at least 2 characters"}), 400
    if not is_valid_email(email_addr):
        return jsonify({"error": "Please enter a valid email address"}), 400

    otp = str(secrets.randbelow(900000) + 100000)
    expiration = int(time.time()) + 600
    signature = generate_otp_signature(email_addr, otp, expiration)

    ok, err = send_otp_email(email_addr, name, otp)
    if not ok:
        if err == "SMTP credentials not configured" and not is_prod:
            return jsonify({
                "success": True,
                "signature": signature,
                "expiration": expiration,
                "dev_otp": otp,
            })
        return jsonify({"error": "Failed to send verification email. Please check email settings or try again."}), 500

    return jsonify({"success": True, "signature": signature, "expiration": expiration})


@app.route("/api/contact", methods=["POST"])
@rate_limit(limit=4, period=60)
def api_contact():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Invalid request body"}), 400

    name = clean_text(data.get("name"), 100)
    email_addr = (data.get("email") or "").strip().lower()
    service = clean_text(data.get("service"), 120) or ""
    budget = clean_text(data.get("budget"), 120) or ""
    msg = clean_text(data.get("message"), 2000, allow_newlines=True)
    otp = str(data.get("otp") or "").strip()
    signature = str(data.get("signature") or "").strip()
    expiration = data.get("expiration")

    if not name or len(name) < 2:
        return jsonify({"error": "Name must be between 2 and 100 characters"}), 400
    if not is_valid_email(email_addr):
        return jsonify({"error": "Invalid email address"}), 400
    if not msg or len(msg) < 10:
        return jsonify({"error": "Message must be at least 10 characters"}), 400
    if not is_safe_for_headers(name) or not is_safe_for_headers(service) or not is_safe_for_headers(budget):
        return jsonify({"error": "Invalid characters in fields."}), 400
    if contains_links(name) or contains_links(msg):
        return jsonify({"error": "Links/URLs are not allowed in the name or message fields."}), 400

    otp_required = str(get_config_value("contact_otp_required", "true")).lower() in ("true", "1", "yes")
    if otp_required:
        if not all([otp, signature, expiration]):
            return jsonify({"error": "Email verification OTP is required."}), 400
        if len(otp) != 6 or not otp.isdigit():
            return jsonify({"error": "Invalid OTP format."}), 400
        try:
            exp_int = int(expiration)
        except (ValueError, TypeError):
            return jsonify({"error": "Invalid OTP expiration."}), 400
        if int(time.time()) > exp_int:
            return jsonify({"error": "OTP has expired. Please request a new one."}), 400
        expected_sig = generate_otp_signature(email_addr, otp, exp_int)
        if not hmac.compare_digest(expected_sig, signature):
            return jsonify({"error": "Invalid verification code."}), 400
        sig_hash = hashlib.sha256(signature.encode()).hexdigest()
        consumed = db_consume_once_token(f"otp:{sig_hash}", ttl_seconds=660)
        if consumed is False:
            return jsonify({"error": "This OTP has already been used. Please request a new one."}), 400
        if consumed is None:
            if db_cache.get(f"otp_used:{sig_hash}", timeout=660):
                return jsonify({"error": "This OTP has already been used. Please request a new one."}), 400
            db_cache.set(f"otp_used:{sig_hash}", True)

    # Persist inquiry in DB so Admin & Manager can track, filter, and reply
    inq = execute_returning(
        """
        INSERT INTO contact_inquiries (name, email, service, budget, message, status, ip_address)
        VALUES (%s, %s, %s, %s, %s, 'new', %s)
        RETURNING id
        """,
        (name, email_addr, service, budget, msg, get_client_ip()),
    )

    notify_email = get_config_value("contact_email", "veeranpandian62@gmail.com")
    instagram_url = get_config_value("instagram_url", "https://www.instagram.com/veerapandi_cybersecurity/")
    alert_ok, alert_err = send_contact_alert_email(notify_email, name, email_addr, service, budget, msg)
    send_contact_confirmation_email(email_addr, name, service, instagram_url=instagram_url)

    if not alert_ok and not inq:
        return jsonify({"error": "Failed to send message. Please try again later." if is_prod else f"Failed to send message: {alert_err}"}), 500

    return jsonify({"success": True, "message": "Message verified and sent successfully!"})


@app.route("/api/db-status")
@login_required
@admin_required
@rate_limit(limit=10, period=60)
def db_status():
    row = execute_query("SELECT 1 AS ok", fetch_one=True)
    if row:
        return jsonify({"status": "connected"})
    return jsonify({"status": "error"}), 500


# ════════════════════════════════════════════════════════════════
# MANAGER + ADMIN OPERATIONS CONSOLE APIS (@manager_required)
# ════════════════════════════════════════════════════════════════

@app.route("/api/manage/analytics")
@login_required
@manager_required
def manage_analytics():
    """Comprehensive revenue, orders, product performance, and lead analytics."""
    with db_cursor() as cur:
        cur.execute("""
            SELECT
                COALESCE(SUM(CASE WHEN status IN ('captured', 'manual') THEN amount ELSE 0 END), 0) AS gross_revenue,
                COALESCE(SUM(CASE WHEN status IN ('captured', 'manual') THEN base_amount - discount_amount ELSE 0 END), 0) AS net_revenue,
                COALESCE(SUM(CASE WHEN status IN ('captured', 'manual') THEN tax_amount ELSE 0 END), 0) AS total_tax,
                COALESCE(SUM(CASE WHEN status IN ('captured', 'manual') THEN discount_amount ELSE 0 END), 0) AS total_discounts,
                COUNT(*) FILTER (WHERE status IN ('captured', 'manual')) AS paid_orders,
                COUNT(*) FILTER (WHERE status = 'created') AS pending_checkouts,
                COUNT(*) FILTER (WHERE status = 'refunded') AS refunded_orders,
                COALESCE(SUM(CASE WHEN status IN ('captured', 'manual') AND created_at >= NOW() - INTERVAL '30 days' THEN amount ELSE 0 END), 0) AS revenue_30d,
                COALESCE(SUM(CASE WHEN status IN ('captured', 'manual') AND created_at >= NOW() - INTERVAL '7 days' THEN amount ELSE 0 END), 0) AS revenue_7d,
                COALESCE(SUM(CASE WHEN status IN ('captured', 'manual') AND DATE(created_at) = CURRENT_DATE THEN amount ELSE 0 END), 0) AS revenue_today
            FROM payments
        """)
        summary = dict(cur.fetchone() or {})

        cur.execute("""
            SELECT
                (SELECT COUNT(*) FROM users) AS total_users,
                (SELECT COUNT(*) FROM users WHERE created_at >= NOW() - INTERVAL '30 days') AS new_users_30d,
                (SELECT COUNT(*) FROM store_products) AS total_products,
                (SELECT COUNT(*) FROM store_products WHERE is_public = TRUE) AS public_products,
                (SELECT COUNT(*) FROM user_reels) AS total_vault_grants,
                (SELECT COUNT(*) FROM contact_inquiries WHERE status = 'new') AS open_inquiries,
                (SELECT COUNT(*) FROM contact_inquiries) AS total_inquiries,
                (SELECT COUNT(*) FROM reviews) AS total_reviews,
                (SELECT COALESCE(ROUND(AVG(rating)::numeric, 2), 5.0) FROM reviews WHERE COALESCE(is_approved, TRUE) = TRUE) AS avg_rating
        """)
        counts = dict(cur.fetchone() or {})

        cur.execute("""
            SELECT
                TO_CHAR(d::date, 'YYYY-MM-DD') AS day,
                TO_CHAR(d::date, 'Mon DD') AS label,
                COALESCE(SUM(CASE WHEN p.status IN ('captured', 'manual') THEN p.amount ELSE 0 END), 0) AS revenue,
                COUNT(p.id) FILTER (WHERE p.status IN ('captured', 'manual')) AS orders
            FROM generate_series(CURRENT_DATE - INTERVAL '29 days', CURRENT_DATE, INTERVAL '1 day') AS d
            LEFT JOIN payments p ON DATE(p.created_at) = d::date
            GROUP BY d::date
            ORDER BY d::date ASC
        """)
        daily_series = [dict(r) for r in cur.fetchall()]

        cur.execute("""
            SELECT
                TO_CHAR(m::date, 'YYYY-MM') AS month,
                TO_CHAR(m::date, 'Mon YY') AS label,
                COALESCE(SUM(CASE WHEN p.status IN ('captured', 'manual') THEN p.amount ELSE 0 END), 0) AS revenue,
                COUNT(p.id) FILTER (WHERE p.status IN ('captured', 'manual')) AS orders
            FROM generate_series(DATE_TRUNC('month', CURRENT_DATE) - INTERVAL '5 months', DATE_TRUNC('month', CURRENT_DATE), INTERVAL '1 month') AS m
            LEFT JOIN payments p ON DATE_TRUNC('month', p.created_at) = m::date
            GROUP BY m::date
            ORDER BY m::date ASC
        """)
        monthly_series = [dict(r) for r in cur.fetchall()]

        cur.execute("""
            SELECT
                COALESCE(sp.title, p.product_title, 'Custom Item') AS title,
                COALESCE(sp.category, 'project') AS category,
                COUNT(p.id) AS sales_count,
                COALESCE(SUM(p.amount), 0) AS revenue
            FROM payments p
            LEFT JOIN store_products sp ON p.product_id = sp.id
            WHERE p.status IN ('captured', 'manual')
            GROUP BY COALESCE(sp.title, p.product_title, 'Custom Item'), COALESCE(sp.category, 'project')
            ORDER BY revenue DESC, sales_count DESC
            LIMIT 8
        """)
        top_products = [dict(r) for r in cur.fetchall()]

        cur.execute("""
            SELECT
                LOWER(COALESCE(sp.category, 'project')) AS category,
                COUNT(DISTINCT sp.id) AS product_count,
                COUNT(p.id) FILTER (WHERE p.status IN ('captured', 'manual')) AS sales_count,
                COALESCE(SUM(CASE WHEN p.status IN ('captured', 'manual') THEN p.amount ELSE 0 END), 0) AS revenue
            FROM store_products sp
            LEFT JOIN payments p ON p.product_id = sp.id
            GROUP BY LOWER(COALESCE(sp.category, 'project'))
            ORDER BY revenue DESC
        """)
        category_breakdown = [dict(r) for r in cur.fetchall()]

        cur.execute("""
            SELECT p.id, COALESCE(p.user_email, u.email) AS user_email, u.full_name,
                   COALESCE(p.product_title, sp.title, 'Digital Asset') AS product_title,
                   p.amount, p.status, p.created_at
            FROM payments p
            LEFT JOIN users u ON p.user_id = u.id
            LEFT JOIN store_products sp ON p.product_id = sp.id
            ORDER BY p.created_at DESC
            LIMIT 8
        """)
        recent_orders = [dict(r) for r in cur.fetchall()]

    paid_count = int(summary.get("paid_orders") or 0)
    gross = float(summary.get("gross_revenue") or 0)
    avg_order_value = round(gross / paid_count, 2) if paid_count > 0 else 0.0

    # Convert Decimal/datetime for clean JSON serialization
    def _num(val):
        return float(val) if val is not None else 0.0

    return jsonify({
        "kpis": {
            "gross_revenue": _num(summary.get("gross_revenue")),
            "net_revenue": _num(summary.get("net_revenue")),
            "total_tax": _num(summary.get("total_tax")),
            "total_discounts": _num(summary.get("total_discounts")),
            "paid_orders": paid_count,
            "pending_checkouts": int(summary.get("pending_checkouts") or 0),
            "refunded_orders": int(summary.get("refunded_orders") or 0),
            "avg_order_value": avg_order_value,
            "revenue_30d": _num(summary.get("revenue_30d")),
            "revenue_7d": _num(summary.get("revenue_7d")),
            "revenue_today": _num(summary.get("revenue_today")),
            "total_users": int(counts.get("total_users") or 0),
            "new_users_30d": int(counts.get("new_users_30d") or 0),
            "total_products": int(counts.get("total_products") or 0),
            "public_products": int(counts.get("public_products") or 0),
            "total_vault_grants": int(counts.get("total_vault_grants") or 0),
            "open_inquiries": int(counts.get("open_inquiries") or 0),
            "total_inquiries": int(counts.get("total_inquiries") or 0),
            "total_reviews": int(counts.get("total_reviews") or 0),
            "avg_rating": _num(counts.get("avg_rating")),
        },
        "daily_series": [
            {"day": r["day"], "label": r["label"], "revenue": _num(r["revenue"]), "orders": int(r["orders"] or 0)}
            for r in daily_series
        ],
        "monthly_series": [
            {"month": r["month"], "label": r["label"], "revenue": _num(r["revenue"]), "orders": int(r["orders"] or 0)}
            for r in monthly_series
        ],
        "top_products": [
            {"title": r["title"], "category": r["category"], "sales_count": int(r["sales_count"] or 0), "revenue": _num(r["revenue"])}
            for r in top_products
        ],
        "category_breakdown": [
            {"category": r["category"], "product_count": int(r["product_count"] or 0), "sales_count": int(r["sales_count"] or 0), "revenue": _num(r["revenue"])}
            for r in category_breakdown
        ],
        "recent_orders": [
            {
                "id": r["id"],
                "customer": r.get("full_name") or r.get("user_email") or "Client",
                "email": r.get("user_email") or "",
                "product": r.get("product_title") or "Product",
                "amount": _num(r["amount"]),
                "status": r["status"],
                "created_at": r["created_at"].isoformat() if r.get("created_at") else None,
            }
            for r in recent_orders
        ],
    })


@app.route("/api/manage/orders")
@login_required
@manager_required
def manage_orders():
    status_filter = request.args.get("status", "").strip().lower()
    query = """
        SELECT p.*, u.full_name, u.email AS account_email, sp.title AS store_title
        FROM payments p
        LEFT JOIN users u ON p.user_id = u.id
        LEFT JOIN store_products sp ON p.product_id = sp.id
    """
    params = []
    if status_filter and validate_order_status(status_filter):
        query += " WHERE p.status = %s"
        params.append(status_filter)
    query += " ORDER BY p.created_at DESC LIMIT 300"

    rows = execute_query(query, tuple(params) if params else None, fetch=True) or []
    result = []
    for r in rows:
        result.append({
            "id": r["id"],
            "user_id": r.get("user_id"),
            "customer_name": r.get("full_name") or "Client",
            "user_email": r.get("user_email") or r.get("account_email") or "",
            "product_id": r.get("product_id"),
            "product_title": r.get("product_title") or r.get("store_title") or "Digital Asset",
            "razorpay_order_id": r.get("razorpay_order_id") or "",
            "razorpay_payment_id": r.get("razorpay_payment_id") or "",
            "base_amount": float(r.get("base_amount") or 0),
            "discount_amount": float(r.get("discount_amount") or 0),
            "tax_amount": float(r.get("tax_amount") or 0),
            "amount": float(r.get("amount") or 0),
            "currency": r.get("currency") or "INR",
            "coupon_code": r.get("coupon_code") or "",
            "status": r.get("status") or "created",
            "invoice_sent": bool(r.get("invoice_sent", False)),
            "notes": r.get("notes") or "",
            "created_at": r["created_at"].isoformat() if r.get("created_at") else None,
        })
    return jsonify(result)


@app.route("/api/manage/orders/create-manual", methods=["POST"])
@login_required
@manager_required
def manage_create_manual_order():
    """Record an offline/direct sale (e.g. UPI/Instagram) and optionally unlock Vault + send invoice."""
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({"error": "Invalid request body"}), 400

    try:
        user_id = int(data.get("user_id"))
    except (ValueError, TypeError):
        return jsonify({"error": "Valid customer user_id is required."}), 400

    user_row = execute_query("SELECT id, email, full_name FROM users WHERE id = %s", (user_id,), fetch_one=True)
    if not user_row:
        return jsonify({"error": "Customer user not found."}), 404

    product_title = clean_text(data.get("product_title"), 255)
    product_id_enc = data.get("product_id")
    product_row = None
    if product_id_enc:
        pid = decrypt_id(product_id_enc)
        if pid is not None:
            product_row = execute_query("SELECT * FROM store_products WHERE id = %s", (pid,), fetch_one=True)
            if product_row and not product_title:
                product_title = product_row["title"]

    if not product_title:
        return jsonify({"error": "Product or service title is required."}), 400

    amount = validate_price(data.get("amount"))
    if amount is None or amount <= 0:
        return jsonify({"error": "Valid positive amount is required."}), 400

    notes = clean_text(data.get("notes"), 500)
    grant_vault = bool(data.get("grant_vault", True))
    send_inv = bool(data.get("send_invoice", True))

    cfg = get_site_configs(public_only=True)
    tax_rate = float(cfg.get("tax_rate_percent", 12))
    base_amount = round(amount / (1 + tax_rate / 100.0), 2) if tax_rate > 0 else amount
    tax_amount = round(amount - base_amount, 2)
    manual_order_id = f"MAN_{int(time.time())}_{user_id}"
    manual_pay_id = f"DIRECT_{secrets.token_hex(4).upper()}"

    order = execute_returning(
        """
        INSERT INTO payments (
            user_id, user_email, product_id, product_title,
            razorpay_order_id, razorpay_payment_id, base_amount, discount_amount,
            tax_amount, amount, currency, status, notes
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, 0, %s, %s, 'INR', 'manual', %s)
        RETURNING *
        """,
        (
            user_row["id"],
            user_row["email"],
            product_row["id"] if product_row else None,
            product_title,
            manual_order_id,
            manual_pay_id,
            base_amount,
            tax_amount,
            amount,
            notes,
        ),
    )
    if not order:
        return jsonify({"error": "Failed to record manual sale."}), 500

    if grant_vault and product_row and product_row.get("source_code_link"):
        existing_reel = execute_query(
            "SELECT 1 FROM user_reels WHERE user_id = %s AND LOWER(title) = LOWER(%s)",
            (user_row["id"], product_row["title"]),
            fetch_one=True,
        )
        if not existing_reel:
            execute_query(
                "INSERT INTO user_reels (user_id, title, drive_link, guide_link, granted_by) VALUES (%s, %s, %s, %s, %s)",
                (
                    user_row["id"],
                    product_row["title"],
                    encrypt_secret_field(product_row["source_code_link"]),
                    encrypt_secret_field(product_row.get("guide_link")),
                    current_user.id,
                ),
            )
            _invalidate_user_reels_cache(user_row["id"])

    if send_inv:
        ok, _ = send_invoice_email(
            user_row["email"],
            user_row.get("full_name") or "Client",
            product_title,
            base_amount,
            0.0,
            tax_amount,
            amount,
            manual_pay_id,
            manual_order_id,
            _public_base_url(),
            currency=cfg.get("currency_symbol", "₹"),
            tax_rate=tax_rate,
        )
        if ok:
            execute_query("UPDATE payments SET invoice_sent = TRUE WHERE id = %s", (order["id"],))

    log_audit(current_user, "manual_order_created", "payment", order["id"], f"₹{amount} for {user_row['email']}")
    return jsonify({"success": True, "order_id": order["id"]})


@app.route("/api/manage/orders/<int:order_id>/status", methods=["POST"])
@login_required
@manager_required
def manage_order_status(order_id):
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({"error": "Invalid request body"}), 400
    status = validate_order_status(data.get("status"))
    if not status:
        return jsonify({"error": "Invalid order status."}), 400
    notes = clean_text(data.get("notes"), 500)

    execute_query(
        "UPDATE payments SET status = %s, notes = COALESCE(%s, notes), updated_at = CURRENT_TIMESTAMP WHERE id = %s",
        (status, notes, order_id),
    )
    log_audit(current_user, "order_status_updated", "payment", order_id, f"Status -> {status}")
    return jsonify({"success": True})


@app.route("/api/manage/orders/<int:order_id>/resend-invoice", methods=["POST"])
@login_required
@manager_required
def manage_resend_invoice(order_id):
    order = execute_query(
        """
        SELECT p.*, u.full_name, u.email AS account_email
        FROM payments p
        LEFT JOIN users u ON p.user_id = u.id
        WHERE p.id = %s
        """,
        (order_id,),
        fetch_one=True,
    )
    if not order:
        return jsonify({"error": "Order not found."}), 404
    recipient = order.get("user_email") or order.get("account_email")
    if not recipient or not is_valid_email(recipient):
        return jsonify({"error": "No valid customer email on order."}), 400

    cfg = get_site_configs(public_only=True)
    ok, err = send_invoice_email(
        recipient,
        order.get("full_name") or "Client",
        order.get("product_title") or "Digital Asset",
        float(order.get("base_amount") or order["amount"]),
        float(order.get("discount_amount") or 0),
        float(order.get("tax_amount") or 0),
        float(order["amount"]),
        order.get("razorpay_payment_id") or f"MANUAL-{order['id']}",
        order.get("razorpay_order_id") or f"ORD-{order['id']}",
        _public_base_url(),
        currency=cfg.get("currency_symbol", "₹"),
        tax_rate=cfg.get("tax_rate_percent", 12),
    )
    if ok:
        execute_query("UPDATE payments SET invoice_sent = TRUE, updated_at = CURRENT_TIMESTAMP WHERE id = %s", (order_id,))
        log_audit(current_user, "invoice_resent", "payment", order_id, f"Sent to {recipient}")
        return jsonify({"success": True, "message": f"Invoice sent to {recipient}"})
    return jsonify({"error": "Failed to send invoice right now." if is_prod else f"Failed to send invoice: {err}"}), 500


@app.route("/api/manage/orders/export")
@login_required
@manager_required
def manage_export_orders():
    rows = execute_query(
        """
        SELECT p.id, p.created_at, u.full_name, p.user_email, p.product_title,
               p.base_amount, p.discount_amount, p.tax_amount, p.amount,
               p.coupon_code, p.status, p.razorpay_order_id, p.razorpay_payment_id
        FROM payments p
        LEFT JOIN users u ON p.user_id = u.id
        ORDER BY p.created_at DESC
        """,
        fetch=True,
    ) or []

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["ID", "Date", "Customer", "Email", "Product", "Base", "Discount", "Tax", "Total", "Coupon", "Status", "Order ID", "Payment ID"])
    for r in rows:
        writer.writerow([
            r["id"],
            r["created_at"].isoformat() if r.get("created_at") else "",
            sanitize_csv_cell(r.get("full_name") or ""),
            sanitize_csv_cell(r.get("user_email") or ""),
            sanitize_csv_cell(r.get("product_title") or ""),
            r.get("base_amount") or 0,
            r.get("discount_amount") or 0,
            r.get("tax_amount") or 0,
            r.get("amount") or 0,
            sanitize_csv_cell(r.get("coupon_code") or ""),
            sanitize_csv_cell(r.get("status") or ""),
            sanitize_csv_cell(r.get("razorpay_order_id") or ""),
            sanitize_csv_cell(r.get("razorpay_payment_id") or ""),
        ])
    log_audit(current_user, "orders_exported_csv", "payment", None, f"Exported {len(rows)} rows")
    return Response(
        buf.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": "attachment; filename=vroyals_sales_export.csv"},
    )


# ── INQUIRIES / LEADS ──
@app.route("/api/manage/inquiries")
@login_required
@manager_required
def manage_inquiries():
    rows = execute_query(
        """
        SELECT ci.*, u.full_name AS handled_by_name
        FROM contact_inquiries ci
        LEFT JOIN users u ON ci.handled_by = u.id
        ORDER BY ci.created_at DESC
        LIMIT 250
        """,
        fetch=True,
    ) or []
    return jsonify([
        {
            "id": r["id"],
            "name": r["name"],
            "email": r["email"],
            "service": r.get("service") or "",
            "budget": r.get("budget") or "",
            "message": r["message"],
            "status": r["status"],
            "admin_notes": r.get("admin_notes") or "",
            "handled_by_name": r.get("handled_by_name") or "",
            "replied_at": r["replied_at"].isoformat() if r.get("replied_at") else None,
            "created_at": r["created_at"].isoformat() if r.get("created_at") else None,
        }
        for r in rows
    ])


@app.route("/api/manage/inquiries/<int:inq_id>/update", methods=["POST"])
@login_required
@manager_required
def manage_inquiry_update(inq_id):
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({"error": "Invalid request body"}), 400
    status = validate_inquiry_status(data.get("status"))
    if not status:
        return jsonify({"error": "Invalid inquiry status."}), 400
    notes = clean_text(data.get("admin_notes"), 1500, allow_newlines=True)

    execute_query(
        """
        UPDATE contact_inquiries
        SET status = %s, admin_notes = %s, handled_by = %s, updated_at = CURRENT_TIMESTAMP
        WHERE id = %s
        """,
        (status, notes, current_user.id, inq_id),
    )
    log_audit(current_user, "inquiry_updated", "inquiry", inq_id, f"Status -> {status}")
    return jsonify({"success": True})


@app.route("/api/manage/inquiries/<int:inq_id>/reply", methods=["POST"])
@login_required
@manager_required
def manage_inquiry_reply(inq_id):
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({"error": "Invalid request body"}), 400

    subject = clean_text(data.get("subject"), 160)
    reply_message = clean_text(data.get("message"), 3000, allow_newlines=True)
    if not subject or not reply_message:
        return jsonify({"error": "Subject and reply message are required."}), 400
    if not is_safe_for_headers(subject):
        return jsonify({"error": "Invalid characters in subject."}), 400

    inq = execute_query("SELECT * FROM contact_inquiries WHERE id = %s", (inq_id,), fetch_one=True)
    if not inq:
        return jsonify({"error": "Inquiry not found."}), 404

    ok, err = send_inquiry_reply_email(
        inq["email"],
        inq["name"],
        subject,
        reply_message,
        staff_name=current_user.full_name,
    )
    if not ok:
        return jsonify({"error": "Email sending failed. Check Email Logs." if is_prod else f"Email sending failed: {err}"}), 500

    execute_query(
        """
        UPDATE contact_inquiries
        SET status = CASE WHEN status = 'new' THEN 'in_progress' ELSE status END,
            replied_at = CURRENT_TIMESTAMP,
            handled_by = %s,
            updated_at = CURRENT_TIMESTAMP
        WHERE id = %s
        """,
        (current_user.id, inq_id),
    )
    log_audit(current_user, "inquiry_replied", "inquiry", inq_id, f"Replied to {inq['email']}")
    return jsonify({"success": True, "message": f"Reply sent to {inq['email']}"})


# ── REVIEWS MODERATION ──
@app.route("/api/manage/reviews")
@login_required
@manager_required
def manage_reviews():
    rows = execute_query("SELECT * FROM reviews ORDER BY created_at DESC", fetch=True) or []
    return jsonify(rows)


@app.route("/api/manage/reviews/<int:rev_id>/toggle", methods=["POST"])
@login_required
@manager_required
def manage_review_toggle(rev_id):
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({"error": "Invalid request body"}), 400
    field = data.get("field")
    if field == "is_approved":
        execute_query("UPDATE reviews SET is_approved = NOT COALESCE(is_approved, TRUE) WHERE id = %s", (rev_id,))
    elif field == "is_featured":
        execute_query("UPDATE reviews SET is_featured = NOT COALESCE(is_featured, FALSE) WHERE id = %s", (rev_id,))
    else:
        return jsonify({"error": "Invalid field"}), 400
    db_cache.delete("reviews")
    db_cache.delete("overall_stats")
    log_audit(current_user, "review_toggled", "review", rev_id, f"Toggled {field}")
    return jsonify({"success": True})


@app.route("/api/manage/reviews/<int:rev_id>/delete", methods=["POST"])
@login_required
@manager_required
def manage_review_delete(rev_id):
    execute_query("DELETE FROM reviews WHERE id = %s", (rev_id,))
    db_cache.delete("reviews")
    db_cache.delete("overall_stats")
    log_audit(current_user, "review_deleted", "review", rev_id)
    return jsonify({"success": True})


# ── COUPONS MANAGEMENT ──
@app.route("/api/manage/coupons")
@login_required
@manager_required
def manage_coupons():
    rows = execute_query(
        """
        SELECT c.*, sp.title AS applicable_product_title
        FROM coupons c
        LEFT JOIN store_products sp ON c.applicable_product_id = sp.id
        ORDER BY c.created_at DESC
        """,
        fetch=True,
    ) or []
    return jsonify([
        {
            "id": r["id"],
            "code": r["code"],
            "discount_type": r["discount_type"],
            "discount_value": float(r["discount_value"]),
            "min_order_amount": float(r.get("min_order_amount") or 0),
            "max_uses": int(r.get("max_uses") or 0),
            "used_count": int(r.get("used_count") or 0),
            "expires_at": r["expires_at"].isoformat() if r.get("expires_at") else None,
            "promo_title": r.get("promo_title") or "",
            "promo_message": r.get("promo_message") or "",
            "is_featured": bool(r.get("is_featured", True)),
            "applicable_product_id": encrypt_id(r["applicable_product_id"]) if r.get("applicable_product_id") else None,
            "applicable_product_title": r.get("applicable_product_title") or "",
            "is_active": bool(r.get("is_active", True)),
        }
        for r in rows
    ])


@app.route("/api/manage/coupons/save", methods=["POST"])
@login_required
@manager_required
def manage_coupon_save():
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({"error": "Invalid request body"}), 400

    code = (clean_text(data.get("code"), 50) or "").upper().replace(" ", "")
    dtype = (data.get("discount_type") or "percent").lower()
    dval = validate_price(data.get("discount_value"))
    min_order = validate_price(data.get("min_order_amount") or 0) or 0.0
    try:
        max_uses = max(0, int(data.get("max_uses") or 0))
    except (ValueError, TypeError):
        return jsonify({"error": "Invalid max uses count."}), 400
    is_active = bool(data.get("is_active", True))
    is_featured = bool(data.get("is_featured", True))
    promo_title = clean_text(data.get("promo_title"), 140) or None
    promo_message = clean_text(data.get("promo_message"), 500) or None

    applicable_product_id = None
    raw_prod = data.get("applicable_product_id")
    if raw_prod is not None and str(raw_prod).strip():
        prod_str = str(raw_prod).strip()
        resolved_pid = decrypt_id(prod_str)
        if resolved_pid is None and prod_str.isdigit():
            resolved_pid = int(prod_str)
        if resolved_pid is None:
            return jsonify({"error": "Invalid applicable product selection."}), 400
        exists_prod = execute_query("SELECT id FROM store_products WHERE id = %s", (resolved_pid,), fetch_one=True)
        if not exists_prod:
            return jsonify({"error": "Selected applicable product does not exist."}), 400
        applicable_product_id = int(exists_prod["id"])

    if not code or len(code) < 3 or not code.isalnum():
        return jsonify({"error": "Coupon code must be 3–50 alphanumeric characters."}), 400
    if dtype not in ("percent", "flat"):
        return jsonify({"error": "Discount type must be percent or flat."}), 400
    if dval is None or dval <= 0:
        return jsonify({"error": "Discount value must be greater than 0."}), 400
    if dtype == "percent" and dval > 95:
        return jsonify({"error": "Percentage discount cannot exceed 95%."}), 400

    expires_at = None
    exp_str = (data.get("expires_at") or "").strip()
    if exp_str:
        try:
            expires_at = datetime.fromisoformat(exp_str.replace("Z", ""))
        except ValueError:
            return jsonify({"error": "Invalid expiration date format."}), 400

    execute_query(
        """
        INSERT INTO coupons (
            code, discount_type, discount_value, min_order_amount, max_uses,
            expires_at, promo_title, promo_message, is_featured, applicable_product_id, is_active, created_by
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (code) DO UPDATE SET
            discount_type = EXCLUDED.discount_type,
            discount_value = EXCLUDED.discount_value,
            min_order_amount = EXCLUDED.min_order_amount,
            max_uses = EXCLUDED.max_uses,
            expires_at = EXCLUDED.expires_at,
            promo_title = EXCLUDED.promo_title,
            promo_message = EXCLUDED.promo_message,
            is_featured = EXCLUDED.is_featured,
            applicable_product_id = EXCLUDED.applicable_product_id,
            is_active = EXCLUDED.is_active
        """,
        (code, dtype, dval, min_order, max_uses, expires_at, promo_title, promo_message, is_featured, applicable_product_id, is_active, current_user.id),
    )
    db_cache.delete("homepage_showcase")
    log_audit(current_user, "coupon_saved", "coupon", code, f"{dtype}:{dval}:prod={applicable_product_id or 'all'}")
    return jsonify({"success": True})


@app.route("/api/manage/coupons/delete/<int:coupon_id>", methods=["POST"])
@login_required
@manager_required
def manage_coupon_delete(coupon_id):
    execute_query("DELETE FROM coupons WHERE id = %s", (coupon_id,))
    db_cache.delete("homepage_showcase")
    log_audit(current_user, "coupon_deleted", "coupon", coupon_id)
    return jsonify({"success": True})


# ── PRICING, STORE & VAULT ACCESS (MANAGER + ADMIN) ──
@app.route("/api/admin/users")
@login_required
@manager_required
def admin_users():
    rows = execute_query(
        """
        SELECT id, email, full_name, avatar_url,
               COALESCE(role, CASE WHEN is_admin THEN 'admin' ELSE 'user' END) AS role,
               COALESCE(is_active, TRUE) AS is_active,
               COALESCE(email_subscribed, TRUE) AS email_subscribed,
               email_unsubscribed_at,
               last_login_at, created_at
        FROM users
        ORDER BY created_at DESC
        """,
        fetch=True,
    ) or []
    return jsonify([
        {
            "id": r["id"],
            "email": r["email"],
            "full_name": r.get("full_name") or "",
            "avatar_url": r.get("avatar_url") or "",
            "role": r["role"],
            "is_active": bool(r["is_active"]),
            "email_subscribed": bool(r.get("email_subscribed", True)),
            "email_unsubscribed_at": r["email_unsubscribed_at"].isoformat() if r.get("email_unsubscribed_at") else None,
            "last_login_at": r["last_login_at"].isoformat() if r.get("last_login_at") else None,
            "created_at": r["created_at"].isoformat() if r.get("created_at") else None,
        }
        for r in rows
    ])


@app.route("/api/admin/pricing")
@login_required
@manager_required
def admin_pricing():
    rows = execute_query("SELECT * FROM service_pricing ORDER BY sort_order ASC, id ASC", fetch=True)
    return jsonify(rows if rows else [])


@app.route("/api/admin/pricing/update", methods=["POST"])
@login_required
@manager_required
def admin_pricing_update():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Invalid request body"}), 400

    try:
        pricing_id = int(data.get("id"))
    except (ValueError, TypeError):
        return jsonify({"error": "Invalid service id"}), 400

    bp = validate_price(data.get("base_price"))
    if bp is None:
        return jsonify({"error": "Invalid base price"}), 400

    sp = None
    sale_raw = data.get("sale_price")
    if sale_raw is not None and str(sale_raw).strip() != "":
        sp = validate_price(sale_raw)
        if sp is None:
            return jsonify({"error": "Invalid sale price"}), 400
        if sp > bp:
            return jsonify({"error": "Sale price cannot be greater than base price"}), 400

    fields = ["base_price = %s", "sale_price = %s", "updated_at = CURRENT_TIMESTAMP"]
    params = [bp, sp]

    if "service_name" in data:
        sname = clean_text(data.get("service_name"), 255)
        if not sname:
            return jsonify({"error": "Invalid service name"}), 400
        fields.append("service_name = %s")
        params.append(sname)

    if "category" in data:
        cat_val = validate_category(data.get("category"))
        if not cat_val:
            return jsonify({"error": "Invalid category"}), 400
        fields.append("category = %s")
        params.append(cat_val)

    if "description" in data:
        fields.append("description = %s")
        params.append(clean_text(data.get("description"), 1000))
    if "features" in data:
        fields.append("features = %s")
        params.append(clean_text(data.get("features"), 2000))
    if "delivery_time" in data:
        fields.append("delivery_time = %s")
        params.append(clean_text(data.get("delivery_time"), 100))
    if "is_active" in data:
        fields.append("is_active = %s")
        params.append(bool(data.get("is_active")))

    params.append(pricing_id)
    execute_query(f"UPDATE service_pricing SET {', '.join(fields)} WHERE id = %s", tuple(params))
    db_cache.delete("pricing")
    log_audit(current_user, "pricing_updated", "service_pricing", pricing_id)
    return jsonify({"success": True})


@app.route("/api/admin/pricing/batch-update", methods=["POST"])
@login_required
@manager_required
def admin_pricing_batch_update():
    data = request.get_json(silent=True)
    if not isinstance(data, list):
        return jsonify({"error": "Expected a list of updates"}), 400

    conn = get_db_connection()
    if not conn:
        return jsonify({"error": "Database connection failed"}), 500

    try:
        with conn.cursor() as cur:
            for item in data:
                if not isinstance(item, dict):
                    continue
                try:
                    pricing_id = int(item.get("id"))
                except (ValueError, TypeError):
                    continue
                bp = validate_price(item.get("base_price"))
                if bp is None:
                    continue
                sp = None
                if item.get("sale_price") is not None and str(item.get("sale_price")).strip() != "":
                    sp = validate_price(item.get("sale_price"))
                    if sp is None or sp > bp:
                        continue
                fields = ["base_price = %s", "sale_price = %s", "updated_at = CURRENT_TIMESTAMP"]
                params = [bp, sp]
                if "service_name" in item:
                    sname = clean_text(item.get("service_name"), 255)
                    if sname:
                        fields.append("service_name = %s")
                        params.append(sname)
                if "category" in item:
                    cat_val = validate_category(item.get("category"))
                    if cat_val:
                        fields.append("category = %s")
                        params.append(cat_val)
                if "delivery_time" in item:
                    fields.append("delivery_time = %s")
                    params.append(clean_text(item.get("delivery_time"), 100))
                if "is_active" in item:
                    fields.append("is_active = %s")
                    params.append(bool(item.get("is_active")))
                params.append(pricing_id)
                cur.execute(f"UPDATE service_pricing SET {', '.join(fields)} WHERE id = %s", tuple(params))
        conn.commit()
    except Exception as e:
        conn.rollback()
        app.logger.error(f"Batch pricing error: {e}")
        return jsonify({"error": "Failed to update pricing catalog."}), 500
    finally:
        conn.close()

    db_cache.delete("pricing")
    log_audit(current_user, "pricing_batch_updated", "service_pricing", None, f"{len(data)} rows")
    return jsonify({"success": True})


@app.route("/api/admin/pricing/add", methods=["POST"])
@login_required
@manager_required
def admin_pricing_add():
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({"error": "Invalid request body"}), 400

    sname = clean_text(data.get("service_name"), 255)
    cat_val = validate_category(data.get("category", "web"))
    bp = validate_price(data.get("base_price", 0))
    if not sname:
        return jsonify({"error": "Service name is required."}), 400
    if not cat_val:
        return jsonify({"error": "Invalid category."}), 400
    if bp is None:
        return jsonify({"error": "Invalid base price."}), 400

    sp = None
    sale_raw = data.get("sale_price")
    if sale_raw is not None and str(sale_raw).strip() != "":
        sp = validate_price(sale_raw)
        if sp is None or sp > bp:
            return jsonify({"error": "Invalid sale price."}), 400

    desc = clean_text(data.get("description"), 1000) or ""
    features = clean_text(data.get("features"), 2000) or ""
    delivery = clean_text(data.get("delivery_time"), 100) or ""

    row = execute_returning(
        """
        INSERT INTO service_pricing (service_name, category, base_price, sale_price, description, features, delivery_time, is_active)
        VALUES (%s, %s, %s, %s, %s, %s, %s, TRUE)
        RETURNING id
        """,
        (sname, cat_val, bp, sp, desc, features, delivery),
    )
    if not row:
        return jsonify({"error": "Service name already exists or database error."}), 400

    db_cache.delete("pricing")
    log_audit(current_user, "pricing_added", "service_pricing", row["id"], sname)
    return jsonify({"success": True, "id": row["id"]})


@app.route("/api/admin/pricing/delete/<int:pricing_id>", methods=["POST"])
@login_required
@manager_required
def admin_pricing_delete(pricing_id):
    execute_query("DELETE FROM service_pricing WHERE id = %s", (pricing_id,))
    db_cache.delete("pricing")
    log_audit(current_user, "pricing_deleted", "service_pricing", pricing_id)
    return jsonify({"success": True})


def _validate_store_payload(data):
    if not isinstance(data, dict):
        return None, "Invalid request body."
    title = clean_text(data.get("title"), 255)
    if not title:
        return None, "Product title is required."

    bp = validate_price(data.get("price"))
    if bp is None or bp <= 0:
        return None, "Base price must be a positive number."

    sp = None
    sale_raw = data.get("sale_price")
    if sale_raw is not None and str(sale_raw).strip() != "":
        sp = validate_price(sale_raw)
        if sp is None or sp > bp:
            return None, "Sale price must be positive and cannot exceed base price."

    cat_val = validate_category(data.get("category"))
    if not cat_val:
        return None, "Category must be web, cybersecurity, or project."

    thumb = clean_text(data.get("thumbnail_url"), 1000)
    if thumb and not is_safe_url(thumb, allow_relative=True):
        return None, "Thumbnail URL must be a valid http(s) URL or /assets/ path."

    source_link = clean_text(data.get("source_code_link"), 1000)
    if not source_link or not is_valid_delivery_ref(source_link, allow_legacy_https=True):
        return None, "Source package must be github://<owner>/<repo>/latest, github://<owner>/<repo>/asset/<id>, or a valid http(s) URL."
    gh_src = parse_github_asset_ref(source_link)
    if gh_src and GITHUB_ALLOWED_OWNER and gh_src["owner"].lower() != GITHUB_ALLOWED_OWNER.lower():
        return None, f"GitHub owner must match allowed org/owner ({GITHUB_ALLOWED_OWNER})."

    guide_link = clean_text(data.get("guide_link"), 1000)
    if guide_link and not is_valid_delivery_ref(guide_link, allow_legacy_https=True):
        return None, "Setup guide must be github://<owner>/<repo>/latest, github://<owner>/<repo>/asset/<id>, or a valid http(s) URL."
    gh_guide = parse_github_asset_ref(guide_link) if guide_link else None
    if gh_guide and GITHUB_ALLOWED_OWNER and gh_guide["owner"].lower() != GITHUB_ALLOWED_OWNER.lower():
        return None, f"GitHub guide owner must match allowed org/owner ({GITHUB_ALLOWED_OWNER})."

    demo_url = clean_text(data.get("demo_url"), 1000)
    if demo_url and not is_safe_url(demo_url, allow_relative=False):
        return None, "Demo URL must be a valid http(s) URL."

    gallery_clean = []
    raw_gallery = data.get("gallery")
    if isinstance(raw_gallery, list):
        for g in raw_gallery[:10]:
            if isinstance(g, dict):
                mtype = "video" if str(g.get("media_type")).lower() == "video" else "image"
                u = clean_text(g.get("url"), 1000)
                if u and is_safe_url(u, allow_relative=True):
                    gallery_clean.append({"media_type": mtype, "url": u})
            elif isinstance(g, str):
                u = clean_text(g, 1000)
                if u and is_safe_url(u, allow_relative=True):
                    gallery_clean.append({"media_type": "image", "url": u})

    return {
        "title": title,
        "description": clean_text(data.get("description"), 5000, allow_newlines=True) or "",
        "price": bp,
        "sale_price": sp,
        "thumbnail_url": thumb or None,
        "tech_stack": clean_text(data.get("tech_stack"), 1000) or "",
        "category": cat_val,
        "source_code_link": source_link,
        "is_public": bool(data.get("is_public", True)),
        "guide_link": guide_link or None,
        "badge_text": clean_text(data.get("badge_text"), 60) or None,
        "demo_url": demo_url or None,
        "gallery_json": json.dumps(gallery_clean) if gallery_clean else None,
        "version": clean_text(data.get("version"), 40) or "1.0",
    }, None


def _clear_store_caches():
    db_cache.delete("store_products")
    db_cache.delete("store_products_default")
    db_cache.delete("store_products_top")
    db_cache.delete("homepage_showcase")
    db_cache.delete("overall_stats")
    db_cache.delete_prefix("gh_latest_asset:")


@app.route("/api/manage/github/repos")
@login_required
@manager_required
@rate_limit(limit=30, period=60)
def manage_github_repos():
    """Staff-only read-only listing of private repos in GITHUB_ALLOWED_OWNER (zero token exposure)."""
    github_token = (os.getenv("GITHUB_TOKEN") or "").strip()
    owner = GITHUB_ALLOWED_OWNER
    if not github_token:
        return jsonify({"error": "GITHUB_TOKEN is not configured on the server."}), 503
    if not owner:
        return jsonify({"error": "GITHUB_ALLOWED_OWNER is not configured on the server."}), 503

    gh_headers = {
        "Authorization": f"Bearer {github_token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "V-Royals-Studio-Vault",
        "Cache-Control": "no-cache",
    }
    owner_q = urllib.parse.quote(owner, safe="")
    try:
        resp = requests.get(f"https://api.github.com/orgs/{owner_q}/repos?type=all&sort=updated&per_page=100", headers=gh_headers, timeout=12)
        if resp.status_code in (403, 404):
            resp = requests.get("https://api.github.com/user/repos?affiliation=owner,organization_member&sort=updated&per_page=100", headers=gh_headers, timeout=12)
    except requests.RequestException:
        return jsonify({"error": "Unable to reach GitHub API right now."}), 502

    if resp.status_code != 200:
        return jsonify({"error": "GitHub rejected repository listing. Check token permissions."}), 502

    raw_repos = resp.json() if isinstance(resp.json(), list) else []
    repos = []
    for r in raw_repos:
        r_owner = ((r.get("owner") or {}).get("login") or "").strip()
        r_name = (r.get("name") or "").strip()
        if r_owner.lower() != owner.lower() or not is_valid_github_repo_name(r_name):
            continue
        repos.append({
            "name": r_name,
            "full_name": f"{r_owner}/{r_name}",
            "private": bool(r.get("private", True)),
            "updated_at": r.get("updated_at"),
            "latest_ref": f"github://{r_owner}/{r_name}/latest",
        })
    return jsonify({"owner": owner, "repos": repos})


@app.route("/api/manage/github/repos/<repo>/releases")
@login_required
@manager_required
@rate_limit(limit=30, period=60)
def manage_github_repo_releases(repo):
    """Staff-only read-only listing of releases & downloadable assets for a repo in GITHUB_ALLOWED_OWNER."""
    if not is_valid_github_repo_name(repo):
        return jsonify({"error": "Invalid repository name."}), 400
    github_token = (os.getenv("GITHUB_TOKEN") or "").strip()
    owner = GITHUB_ALLOWED_OWNER
    if not github_token or not owner:
        return jsonify({"error": "GitHub integration is not fully configured on the server."}), 503

    gh_headers = {
        "Authorization": f"Bearer {github_token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "V-Royals-Studio-Vault",
        "Cache-Control": "no-cache",
    }
    owner_q = urllib.parse.quote(owner, safe="")
    repo_q = urllib.parse.quote(repo, safe="")
    try:
        resp = requests.get(f"https://api.github.com/repos/{owner_q}/{repo_q}/releases?per_page=20", headers=gh_headers, timeout=12)
    except requests.RequestException:
        return jsonify({"error": "Unable to reach GitHub API right now."}), 502

    if resp.status_code == 404:
        return jsonify({"error": "Repository not found or not accessible by token."}), 404
    if resp.status_code != 200:
        return jsonify({"error": "Unable to load releases for this repository."}), 502

    # Invalidate cached latest asset ID for this repo whenever staff refreshes releases
    db_cache.delete_prefix(f"gh_latest_asset:{owner.lower()}/{repo.lower()}:")

    # Determine authoritative latest release from GitHub instead of relying on raw list index 0
    # (drafts, prereleases, or tag order can otherwise make index 0 misleading).
    latest_id = None
    latest_lookup_ok = False
    try:
        latest_resp = requests.get(f"https://api.github.com/repos/{owner_q}/{repo_q}/releases/latest", headers=gh_headers, timeout=12)
        if latest_resp.status_code == 200:
            latest_data = latest_resp.json() or {}
            if latest_data.get("id"):
                latest_id = int(latest_data["id"])
            latest_lookup_ok = True
        elif latest_resp.status_code == 404:
            latest_lookup_ok = True
    except requests.RequestException:
        pass

    raw_rels = resp.json() if isinstance(resp.json(), list) else []
    published_rels = [rel for rel in raw_rels if isinstance(rel, dict) and not rel.get("draft")]
    published_rels.sort(key=lambda r: str(r.get("published_at") or r.get("created_at") or ""), reverse=True)

    fallback_latest_id = None
    if not latest_lookup_ok:
        for rel in published_rels:
            if not rel.get("prerelease") and rel.get("id"):
                fallback_latest_id = int(rel["id"])
                break

    releases = []
    for rel in published_rels:
        rid = int(rel["id"]) if rel.get("id") else None
        is_latest = bool(rid and ((latest_id and rid == latest_id) or (not latest_lookup_ok and rid == fallback_latest_id)))
        assets = []
        for a in (rel.get("assets") or []):
            aname = str(a.get("name") or "")
            aid = a.get("id")
            if not aid or not aname:
                continue
            assets.append({
                "id": int(aid),
                "name": aname,
                "size": int(a.get("size") or 0),
                "asset_ref": f"github://{owner}/{repo}/asset/{int(aid)}",
                "latest_file_ref": f"github://{owner}/{repo}/latest/{aname}",
            })
        releases.append({
            "id": rid,
            "tag_name": rel.get("tag_name") or "",
            "name": rel.get("name") or rel.get("tag_name") or "Release",
            "is_latest": is_latest,
            "is_prerelease": bool(rel.get("prerelease")),
            "published_at": rel.get("published_at") or rel.get("created_at"),
            "assets": assets,
        })
    return jsonify({
        "owner": owner,
        "repo": repo,
        "latest_ref": f"github://{owner}/{repo}/latest",
        "releases": releases,
    })


@app.route("/api/admin/store/add", methods=["POST"])
@login_required
@manager_required
def admin_store_add():
    parsed, err = _validate_store_payload(request.get_json(silent=True))
    if err:
        return jsonify({"error": err}), 400

    row = execute_returning(
        """
        INSERT INTO store_products (
            title, description, price, sale_price, thumbnail_url, tech_stack,
            category, source_code_link, is_public, guide_link, badge_text, demo_url, gallery_json, version
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        RETURNING id
        """,
        (
            parsed["title"], parsed["description"], parsed["price"], parsed["sale_price"],
            parsed["thumbnail_url"], parsed["tech_stack"], parsed["category"],
            encrypt_secret_field(parsed["source_code_link"]), parsed["is_public"],
            encrypt_secret_field(parsed["guide_link"]),
            parsed["badge_text"], parsed["demo_url"], parsed["gallery_json"], parsed["version"],
        ),
    )
    if not row:
        return jsonify({"error": "Failed to create product (title may already exist)."}), 400

    _clear_store_caches()
    log_audit(current_user, "store_product_added", "store_product", row["id"], parsed["title"])
    return jsonify({"success": True})


@app.route("/api/admin/store/update/<product_id>", methods=["POST"])
@login_required
@manager_required
def admin_store_update(product_id):
    real_id = decrypt_id(product_id)
    if real_id is None:
        return jsonify({"error": "Invalid Product ID format"}), 400

    parsed, err = _validate_store_payload(request.get_json(silent=True))
    if err:
        return jsonify({"error": err}), 400

    execute_query(
        """
        UPDATE store_products
        SET title = %s, description = %s, price = %s, sale_price = %s,
            thumbnail_url = %s, tech_stack = %s, category = %s,
            source_code_link = %s, is_public = %s, guide_link = %s,
            badge_text = %s, demo_url = %s, gallery_json = %s, version = %s, updated_at = CURRENT_TIMESTAMP
        WHERE id = %s
        """,
        (
            parsed["title"], parsed["description"], parsed["price"], parsed["sale_price"],
            parsed["thumbnail_url"], parsed["tech_stack"], parsed["category"],
            encrypt_secret_field(parsed["source_code_link"]), parsed["is_public"],
            encrypt_secret_field(parsed["guide_link"]),
            parsed["badge_text"], parsed["demo_url"], parsed["gallery_json"], parsed["version"], real_id,
        ),
    )
    _clear_store_caches()
    log_audit(current_user, "store_product_updated", "store_product", real_id, parsed["title"])
    return jsonify({"success": True})


@app.route("/api/admin/store/delete/<product_id>", methods=["POST"])
@login_required
@manager_required
def admin_store_delete(product_id):
    real_id = decrypt_id(product_id)
    if real_id is None:
        return jsonify({"error": "Invalid Product ID format"}), 400
    execute_query("DELETE FROM store_products WHERE id = %s", (real_id,))
    _clear_store_caches()
    log_audit(current_user, "store_product_deleted", "store_product", real_id)
    return jsonify({"success": True})


@app.route("/api/admin/access")
@login_required
@manager_required
def admin_access_list():
    rows = execute_query(
        """
        SELECT ur.id, ur.user_id, ur.title, ur.drive_link, ur.guide_link, ur.notes, ur.created_at, u.email, u.full_name
        FROM user_reels ur
        JOIN users u ON ur.user_id = u.id
        ORDER BY ur.created_at DESC
        """,
        fetch=True,
    ) or []
    return jsonify([
        {
            **r,
            "drive_link": decrypt_secret_field(r.get("drive_link")),
            "guide_link": decrypt_secret_field(r.get("guide_link")) if r.get("guide_link") else None,
        }
        for r in rows
    ])


@app.route("/api/admin/access/grant", methods=["POST"])
@login_required
@manager_required
def admin_access_grant():
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({"error": "Invalid request body"}), 400

    try:
        user_id = int(data.get("user_id"))
    except (ValueError, TypeError):
        return jsonify({"error": "Valid user_id is required."}), 400

    title = clean_text(data.get("title"), 255)
    drive_link = clean_text(data.get("drive_link"), 1000)
    guide_link = clean_text(data.get("guide_link"), 1000)
    notes = clean_text(data.get("notes"), 500)
    notify_user = bool(data.get("notify_email", True))

    if not title or not drive_link:
        return jsonify({"error": "Project title and source reference are required."}), 400
    if not is_valid_delivery_ref(drive_link, allow_legacy_https=True):
        return jsonify({"error": "Source must be github://<owner>/<repo>/asset/<asset_id> or a valid http(s) URL."}), 400
    gh_drv = parse_github_asset_ref(drive_link)
    if gh_drv and GITHUB_ALLOWED_OWNER and gh_drv["owner"].lower() != GITHUB_ALLOWED_OWNER.lower():
        return jsonify({"error": f"GitHub owner must match allowed org/owner ({GITHUB_ALLOWED_OWNER})."}), 400
    if guide_link and not is_valid_delivery_ref(guide_link, allow_legacy_https=True):
        return jsonify({"error": "Guide must be github://<owner>/<repo>/asset/<asset_id> or a valid http(s) URL."}), 400
    gh_gd = parse_github_asset_ref(guide_link) if guide_link else None
    if gh_gd and GITHUB_ALLOWED_OWNER and gh_gd["owner"].lower() != GITHUB_ALLOWED_OWNER.lower():
        return jsonify({"error": f"GitHub guide owner must match allowed org/owner ({GITHUB_ALLOWED_OWNER})."}), 400

    user_row = execute_query("SELECT id, email, full_name FROM users WHERE id = %s", (user_id,), fetch_one=True)
    if not user_row:
        return jsonify({"error": "Selected user does not exist."}), 404

    execute_query(
        "INSERT INTO user_reels (user_id, title, drive_link, guide_link, granted_by, notes) VALUES (%s, %s, %s, %s, %s, %s)",
        (
            user_id,
            title,
            encrypt_secret_field(drive_link),
            encrypt_secret_field(guide_link),
            current_user.id,
            notes,
        ),
    )
    _invalidate_user_reels_cache(user_id)
    log_audit(current_user, "vault_access_granted", "user_reels", user_id, f"{title} -> {user_row['email']}")

    if notify_user and user_row.get("email"):
        send_access_granted_email(user_row["email"], user_row.get("full_name") or "Client", title, _public_base_url())

    return jsonify({"success": True})


@app.route("/api/admin/access/revoke/<int:access_id>", methods=["POST"])
@login_required
@manager_required
def admin_access_revoke(access_id):
    row = execute_query("SELECT user_id, title FROM user_reels WHERE id = %s", (access_id,), fetch_one=True)
    if row:
        execute_query("DELETE FROM user_reels WHERE id = %s", (access_id,))
        _invalidate_user_reels_cache(row["user_id"])
        log_audit(current_user, "vault_access_revoked", "user_reels", access_id, f"User {row['user_id']} - {row['title']}")
    return jsonify({"success": True})


# ════════════════════════════════════════════════════════════════
# ADMIN-ONLY ROUTES (@admin_required — 403 for Managers & Users)
# ════════════════════════════════════════════════════════════════

@app.route("/api/admin/users/create", methods=["POST"])
@login_required
@admin_required
def admin_create_user():
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({"error": "Invalid request body"}), 400

    email = (data.get("email") or "").strip().lower()
    full_name = clean_text(data.get("full_name"), 120)
    password = data.get("password") or ""
    role = validate_role(data.get("role", "manager"))

    if not is_valid_email(email):
        return jsonify({"error": "Valid email address is required."}), 400
    if not full_name or len(full_name) < 2:
        return jsonify({"error": "Full name must be at least 2 characters."}), 400
    pw_ok, pw_err = validate_password(password)
    if not pw_ok:
        return jsonify({"error": pw_err}), 400
    if not role:
        return jsonify({"error": "Role must be user, manager, or admin."}), 400

    existing = execute_query("SELECT id FROM users WHERE email = %s", (email,), fetch_one=True)
    if existing:
        return jsonify({"error": "An account with this email already exists."}), 409

    pw_hash = generate_password_hash(password)
    user_row = execute_returning(
        """
        INSERT INTO users (email, full_name, password_hash, is_admin, role, is_active)
        VALUES (%s, %s, %s, %s, %s, TRUE)
        RETURNING id, email, full_name, role, is_active, created_at
        """,
        (email, full_name, pw_hash, role == "admin", role),
    )
    if not user_row:
        return jsonify({"error": "Failed to create account."}), 500

    db_cache.delete("overall_stats")
    log_audit(current_user, "admin_created_user", "user", user_row["id"], f"{email} ({role})")
    return jsonify({"success": True, "user": {
        "id": user_row["id"],
        "email": user_row["email"],
        "full_name": user_row["full_name"],
        "role": user_row["role"],
        "is_active": user_row["is_active"],
    }})


@app.route("/api/admin/users/<int:user_id>/role", methods=["POST"])
@login_required
@admin_required
def admin_update_user_role(user_id):
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({"error": "Invalid request body"}), 400

    if user_id == current_user.id:
        return jsonify({"error": "You cannot modify or suspend your own active admin account."}), 400

    target = execute_query("SELECT id, email, role FROM users WHERE id = %s", (user_id,), fetch_one=True)
    if not target:
        return jsonify({"error": "User not found."}), 404

    if target["email"].lower() in get_owner_admin_emails():
        return jsonify({"error": "Primary owner admin privileges cannot be revoked."}), 403

    role = validate_role(data.get("role", target.get("role") or "user"))
    if not role:
        return jsonify({"error": "Invalid role."}), 400
    is_active = bool(data.get("is_active", True))

    execute_query(
        "UPDATE users SET role = %s, is_admin = %s, is_active = %s, session_version = COALESCE(session_version, 1) + 1 WHERE id = %s",
        (role, role == "admin", is_active, user_id),
    )
    db_cache.delete("overall_stats")
    log_audit(current_user, "user_role_updated", "user", user_id, f"{target['email']} -> role={role}, active={is_active}")
    return jsonify({"success": True})


@app.route("/api/admin/users/<int:user_id>/reset-password", methods=["POST"])
@login_required
@admin_required
def admin_set_user_password(user_id):
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({"error": "Invalid request body"}), 400

    new_password = data.get("password") or ""
    pw_ok, pw_err = validate_password(new_password)
    if not pw_ok:
        return jsonify({"error": pw_err}), 400

    target = execute_query("SELECT id, email FROM users WHERE id = %s", (user_id,), fetch_one=True)
    if not target:
        return jsonify({"error": "User not found."}), 404

    execute_query(
        "UPDATE users SET password_hash = %s, session_version = COALESCE(session_version, 1) + 1 WHERE id = %s",
        (generate_password_hash(new_password), user_id),
    )
    log_audit(current_user, "admin_password_reset", "user", user_id, f"Password set for {target['email']}")
    return jsonify({"success": True})


@app.route("/api/admin/configs")
@login_required
@admin_required
def admin_get_configs():
    rows = get_site_configs(public_only=False)
    return jsonify([
        {
            "key": r["key"],
            "value": r["value"] or "",
            "value_type": r.get("value_type") or "string",
            "category": r.get("category") or "general",
            "label": r.get("label") or r["key"],
            "description": r.get("description") or "",
            "is_public": bool(r.get("is_public", True)),
            "updated_at": r["updated_at"].isoformat() if r.get("updated_at") else None,
        }
        for r in rows
    ])


@app.route("/api/admin/configs/update", methods=["POST"])
@login_required
@admin_required
def admin_update_configs():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Expected key-value map of configuration updates."}), 400

    existing_rows = execute_query("SELECT key, value_type FROM site_configs", fetch=True) or []
    allowed_keys = {r["key"]: r.get("value_type", "string") for r in existing_rows}

    updated_keys = []
    for k, raw_val in data.items():
        if k not in allowed_keys:
            continue
        vtype = allowed_keys[k]
        if vtype == "boolean":
            val_str = "true" if str(raw_val).lower() in ("true", "1", "yes", "on") else "false"
        elif vtype == "number":
            num = validate_price(raw_val, max_val=1000)
            if num is None:
                return jsonify({"error": f"Invalid numeric value for {k}"}), 400
            if k == "tax_rate_percent" and (num < 0 or num > 50):
                return jsonify({"error": "Tax rate must be between 0% and 50%."}), 400
            val_str = str(int(num) if num.is_integer() else num)
        else:
            val_str = clean_text(raw_val, 1500, allow_newlines=True) or ""
            if k.endswith("_url") and val_str and not is_safe_url(val_str, allow_relative=True):
                return jsonify({"error": f"Invalid URL for {k}"}), 400
            if k.endswith("_email") and val_str and not is_valid_email(val_str):
                return jsonify({"error": f"Invalid email for {k}"}), 400
            if k == "announcement_link" and val_str and not (is_safe_url(val_str, allow_relative=True) or val_str.endswith(".html")):
                return jsonify({"error": "Invalid announcement link."}), 400

        execute_query(
            "UPDATE site_configs SET value = %s, updated_by = %s, updated_at = CURRENT_TIMESTAMP WHERE key = %s",
            (val_str, current_user.id, k),
        )
        updated_keys.append(k)

    db_cache.delete("site_configs_public")
    db_cache.delete("site_configs_all")
    db_cache.delete("overall_stats")
    log_audit(current_user, "site_configs_updated", "site_configs", None, f"Updated: {', '.join(updated_keys)}")
    return jsonify({"success": True, "updated": updated_keys})


@app.route("/api/admin/audit-logs")
@login_required
@admin_required
def admin_audit_logs():
    rows = execute_query("SELECT * FROM audit_logs ORDER BY created_at DESC LIMIT 200", fetch=True) or []
    return jsonify([
        {
            "id": r["id"],
            "actor_email": r.get("actor_email") or "system",
            "actor_role": r.get("actor_role") or "",
            "action": r["action"],
            "target_type": r.get("target_type") or "",
            "target_id": r.get("target_id") or "",
            "details": r.get("details") or "",
            "ip_address": r.get("ip_address") or "",
            "created_at": r["created_at"].isoformat() if r.get("created_at") else None,
        }
        for r in rows
    ])


@app.route("/api/admin/email-logs")
@login_required
@admin_required
def admin_email_logs():
    rows = execute_query("SELECT * FROM email_logs ORDER BY created_at DESC LIMIT 150", fetch=True) or []
    return jsonify([
        {
            "id": r["id"],
            "recipient": r["recipient"],
            "subject": r["subject"],
            "email_type": r["email_type"],
            "status": r["status"],
            "error_message": r.get("error_message") or "",
            "created_at": r["created_at"].isoformat() if r.get("created_at") else None,
        }
        for r in rows
    ])


@app.route("/api/admin/smtp-test", methods=["POST"])
@login_required
@admin_required
def admin_smtp_test():
    data = request.get_json(silent=True) or {}
    target_email = (data.get("recipient") or current_user.email or "").strip().lower()
    if not is_valid_email(target_email):
        return jsonify({"error": "Invalid recipient email address."}), 400
    ok, err = send_test_email(target_email)
    log_audit(current_user, "smtp_test", "email", target_email, "success" if ok else f"failed: {err}")
    if ok:
        return jsonify({"success": True, "message": f"Test email delivered to {target_email}."})
    return jsonify({"error": "SMTP Test Failed. Check Email Logs." if is_prod else f"SMTP Test Failed: {err}"}), 500


@app.route("/api/admin/cache/clear", methods=["POST"])
@login_required
@admin_required
def admin_clear_cache():
    db_cache.clear()
    log_audit(current_user, "cache_cleared", "system")
    return jsonify({"success": True, "message": "Server cache cleared."})


# ── USER EMAIL PREFERENCES & COMPLIANT ONE-CLICK UNSUBSCRIBE ──
def _extract_unsub_token():
    tok = request.args.get("token")
    if not tok and request.is_json:
        payload = request.get_json(silent=True) or {}
        if isinstance(payload, dict):
            tok = payload.get("token")
    if not tok:
        tok = request.form.get("token")
    return tok.strip() if isinstance(tok, str) and tok.strip() else None


def _lookup_unsub_user(token):
    uid, email = verify_unsubscribe_token(token)
    if not uid or not email:
        return None
    return execute_query(
        """
        SELECT id, email, full_name,
               COALESCE(email_subscribed, TRUE) AS email_subscribed,
               email_unsubscribed_at
        FROM users
        WHERE id = %s AND LOWER(email) = %s
        """,
        (uid, email),
        fetch_one=True,
    )


@app.route("/api/unsubscribe/status")
@rate_limit(limit=30, period=60)
def unsubscribe_status():
    token = _extract_unsub_token()
    row = _lookup_unsub_user(token) if token else None
    if not row:
        return jsonify({"valid": False, "error": "Invalid or expired unsubscribe link."}), 400
    return jsonify({
        "valid": True,
        "masked_email": mask_email(row["email"]),
        "email_subscribed": bool(row["email_subscribed"]),
        "unsubscribed_at": row["email_unsubscribed_at"].isoformat() if row.get("email_unsubscribed_at") else None,
    })


@app.route("/api/unsubscribe", methods=["POST"])
@rate_limit(limit=30, period=60)
def api_unsubscribe():
    token = _extract_unsub_token()
    row = _lookup_unsub_user(token) if token else None
    if not row:
        return jsonify({"error": "Invalid or expired unsubscribe token."}), 400

    execute_query(
        """
        UPDATE users
        SET email_subscribed = FALSE,
            email_unsubscribed_at = COALESCE(email_unsubscribed_at, CURRENT_TIMESTAMP)
        WHERE id = %s
        """,
        (row["id"],),
    )
    log_audit(None, "email_unsubscribed", "user", row["id"], f"One-click/link unsubscribe: {row['email']}")
    return jsonify({
        "success": True,
        "email_subscribed": False,
        "masked_email": mask_email(row["email"]),
        "message": "You have been unsubscribed from V Royals Studio feature updates & promo emails.",
    })


@app.route("/api/resubscribe", methods=["POST"])
@rate_limit(limit=15, period=60)
def api_resubscribe():
    token = _extract_unsub_token()
    row = _lookup_unsub_user(token) if token else None
    if not row:
        return jsonify({"error": "Invalid or expired preference token."}), 400

    execute_query(
        "UPDATE users SET email_subscribed = TRUE, email_unsubscribed_at = NULL WHERE id = %s",
        (row["id"],),
    )
    log_audit(None, "email_resubscribed", "user", row["id"], f"Re-subscribed via preference page: {row['email']}")
    return jsonify({
        "success": True,
        "email_subscribed": True,
        "masked_email": mask_email(row["email"]),
        "message": "You are subscribed again to V Royals Studio updates & exclusive promo codes.",
    })


@app.route("/api/user/email-preference", methods=["POST"])
@login_required
@rate_limit(limit=15, period=60)
def api_user_email_preference():
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict) or "subscribed" not in data:
        return jsonify({"error": "Missing subscription preference flag."}), 400

    subscribed = bool(data.get("subscribed"))
    if isinstance(data.get("subscribed"), str):
        subscribed = data["subscribed"].strip().lower() in ("true", "1", "yes", "on")

    execute_query(
        """
        UPDATE users
        SET email_subscribed = %s,
            email_unsubscribed_at = CASE WHEN %s THEN NULL ELSE CURRENT_TIMESTAMP END
        WHERE id = %s
        """,
        (subscribed, subscribed, current_user.id),
    )
    log_audit(
        current_user,
        "email_preference_updated",
        "user",
        current_user.id,
        "Subscribed to updates" if subscribed else "Unsubscribed from promotional emails",
    )
    return jsonify({
        "success": True,
        "email_subscribed": subscribed,
        "message": "Subscribed to product updates & promo offers." if subscribed else "Unsubscribed from promotional emails. Essential OTP & invoice emails remain active.",
    })


# ── ADMIN EMAIL BROADCASTS (FEATURE UPDATES & PROMO CODES) ──
ALLOWED_CAMPAIGN_TYPES = {"feature_update", "promo_offer", "product_launch", "announcement"}
ALLOWED_AUDIENCE_FILTERS = {
    "all_subscribed": "COALESCE(is_active, TRUE) = TRUE AND COALESCE(email_subscribed, TRUE) = TRUE",
    "clients_only": "COALESCE(is_active, TRUE) = TRUE AND COALESCE(email_subscribed, TRUE) = TRUE AND COALESCE(role, 'user') = 'user'",
    "buyers_only": (
        "COALESCE(is_active, TRUE) = TRUE AND COALESCE(email_subscribed, TRUE) = TRUE "
        "AND EXISTS (SELECT 1 FROM payments p WHERE p.user_id = users.id AND p.status IN ('captured', 'manual'))"
    ),
    "non_buyers_only": (
        "COALESCE(is_active, TRUE) = TRUE AND COALESCE(email_subscribed, TRUE) = TRUE "
        "AND COALESCE(role, 'user') = 'user' "
        "AND NOT EXISTS (SELECT 1 FROM payments p WHERE p.user_id = users.id AND p.status IN ('captured', 'manual'))"
    ),
}


def _public_base_url():
    root = (request.url_root or "").rstrip("/")
    if not root:
        root = (os.getenv("FRONTEND_URL") or "https://vroyalstudio.vercel.app").rstrip("/")
    forwarded_proto = request.headers.get("X-Forwarded-Proto", "").split(",")[0].strip().lower()
    if (is_prod or forwarded_proto == "https") and root.startswith("http://"):
        root = "https://" + root[len("http://"):]
    return root


def _resolve_promo_info(promo_code_raw, currency="₹"):
    code = clean_text(promo_code_raw, max_len=50)
    if not code:
        return None
    code_up = code.upper().strip()
    if not re.match(r"^[A-Z0-9_-]{2,40}$", code_up):
        raise ValueError("Promo code can only contain letters, numbers, dashes, or underscores.")

    coupon = execute_query(
        "SELECT code, discount_type, discount_value, min_order_amount, expires_at, is_active FROM coupons WHERE UPPER(code) = %s",
        (code_up,),
        fetch_one=True,
    )
    if coupon:
        dtype = coupon.get("discount_type") or "percent"
        dval = float(coupon.get("discount_value") or 0)
        disc_label = f"{int(dval) if dval.is_integer() else dval}% OFF" if dtype == "percent" else f"{currency}{dval:.0f} OFF"
        min_amt = float(coupon.get("min_order_amount") or 0)
        notes = []
        if min_amt > 0:
            notes.append(f"Valid on orders above {currency}{min_amt:.0f}")
        if coupon.get("expires_at"):
            notes.append(f"Expires {coupon['expires_at'].strftime('%b %d, %Y')}")
        return {
            "code": coupon["code"],
            "discount_label": disc_label,
            "min_note": " · ".join(notes),
        }
    return {"code": code_up, "discount_label": "", "min_note": "Apply at Store Checkout"}


def _prepare_campaign_payload(data, currency="₹"):
    if not isinstance(data, dict):
        return None, "Invalid broadcast payload."

    ctype = (data.get("campaign_type") or "announcement").strip().lower()
    if ctype not in ALLOWED_CAMPAIGN_TYPES:
        ctype = "announcement"

    audience = (data.get("audience_filter") or "all_subscribed").strip().lower()
    if audience not in ALLOWED_AUDIENCE_FILTERS:
        return None, "Invalid audience segment."

    subject = clean_text(data.get("subject"), max_len=140)
    if not subject or len(subject) < 3 or not is_safe_for_headers(subject):
        return None, "Email subject must be 3–140 safe characters."

    headline = clean_text(data.get("headline"), max_len=160) or subject
    message = clean_text(data.get("message"), max_len=5000, allow_newlines=True)
    if not message or len(message) < 10:
        return None, "Email body must be at least 10 characters."

    try:
        promo_info = _resolve_promo_info(data.get("promo_code"), currency=currency)
    except ValueError as ve:
        return None, str(ve)

    base_url = _public_base_url()
    cta_label = clean_text(data.get("cta_label"), max_len=48) or None
    cta_url_raw = (data.get("cta_url") or "").strip()
    cta_url = None
    if cta_label and cta_url_raw:
        normalized = cta_url_raw
        if not normalized.startswith(("http://", "https://", "/")):
            normalized = "/" + normalized.lstrip("./")
        if not is_safe_url(normalized, allow_relative=True):
            return None, "CTA link must be a valid relative path or http(s) URL."
        cta_url = normalized if normalized.startswith(("http://", "https://")) else f"{base_url}{normalized}"

    return {
        "campaign_type": ctype,
        "audience_filter": audience,
        "subject": subject,
        "headline": headline,
        "message": message,
        "promo_info": promo_info,
        "cta_label": cta_label if cta_url else None,
        "cta_url": cta_url,
    }, None


def _build_recipient_entry(row, base_url):
    token = generate_unsubscribe_token(row["id"], row["email"])
    return {
        "id": row["id"],
        "email": row["email"],
        "full_name": row.get("full_name") or "there",
        "unsubscribe_url": f"{base_url}/unsubscribe?token={token}",
        "one_click_url": f"{base_url}/api/unsubscribe?token={token}",
    }


@app.route("/api/admin/broadcast/overview")
@login_required
@admin_required
def admin_broadcast_overview():
    stats = execute_query(
        """
        SELECT
            COUNT(*) FILTER (WHERE COALESCE(is_active, TRUE) = TRUE) AS total_active_users,
            COUNT(*) FILTER (WHERE COALESCE(is_active, TRUE) = TRUE AND COALESCE(email_subscribed, TRUE) = TRUE) AS subscribed_all,
            COUNT(*) FILTER (WHERE COALESCE(is_active, TRUE) = TRUE AND COALESCE(email_subscribed, TRUE) = FALSE) AS unsubscribed_count,
            COUNT(*) FILTER (WHERE COALESCE(is_active, TRUE) = TRUE AND COALESCE(email_subscribed, TRUE) = TRUE AND COALESCE(role, 'user') = 'user') AS clients_subscribed,
            COUNT(*) FILTER (
                WHERE COALESCE(is_active, TRUE) = TRUE AND COALESCE(email_subscribed, TRUE) = TRUE
                AND EXISTS (SELECT 1 FROM payments p WHERE p.user_id = users.id AND p.status IN ('captured', 'manual'))
            ) AS buyers_subscribed,
            COUNT(*) FILTER (
                WHERE COALESCE(is_active, TRUE) = TRUE AND COALESCE(email_subscribed, TRUE) = TRUE
                AND COALESCE(role, 'user') = 'user'
                AND NOT EXISTS (SELECT 1 FROM payments p WHERE p.user_id = users.id AND p.status IN ('captured', 'manual'))
            ) AS non_buyers_subscribed
        FROM users
        """,
        fetch_one=True,
    ) or {}

    campaigns = execute_query(
        """
        SELECT c.*, u.email AS creator_email
        FROM email_campaigns c
        LEFT JOIN users u ON c.created_by = u.id
        ORDER BY c.created_at DESC
        LIMIT 30
        """,
        fetch=True,
    ) or []

    coupons = execute_query(
        """
        SELECT code, discount_type, discount_value, min_order_amount, expires_at
        FROM coupons
        WHERE is_active = TRUE AND (expires_at IS NULL OR expires_at > CURRENT_TIMESTAMP)
        ORDER BY created_at DESC
        """,
        fetch=True,
    ) or []

    return jsonify({
        "stats": {k: int(v or 0) for k, v in stats.items()},
        "coupons": [
            {
                "code": cp["code"],
                "discount_type": cp["discount_type"],
                "discount_value": float(cp["discount_value"]),
                "min_order_amount": float(cp.get("min_order_amount") or 0),
                "expires_at": cp["expires_at"].isoformat() if cp.get("expires_at") else None,
            }
            for cp in coupons
        ],
        "campaigns": [
            {
                "id": c["id"],
                "campaign_type": c["campaign_type"],
                "subject": c["subject"],
                "headline": c.get("headline") or "",
                "promo_code": c.get("promo_code") or "",
                "audience_filter": c["audience_filter"],
                "target_count": int(c.get("target_count") or 0),
                "sent_count": int(c.get("sent_count") or 0),
                "failed_count": int(c.get("failed_count") or 0),
                "skipped_unsubscribed": int(c.get("skipped_unsubscribed") or 0),
                "creator_email": c.get("creator_email") or "",
                "created_at": c["created_at"].isoformat() if c.get("created_at") else None,
            }
            for c in campaigns
        ],
    })


@app.route("/api/admin/broadcast/test", methods=["POST"])
@login_required
@admin_required
@rate_limit(limit=10, period=120)
def admin_broadcast_test():
    cfg = get_site_configs(public_only=True)
    payload, err = _prepare_campaign_payload(request.get_json(silent=True) or {}, currency=cfg.get("currency_symbol", "₹"))
    if err:
        return jsonify({"error": err}), 400

    base_url = _public_base_url()
    recipient = _build_recipient_entry(
        {"id": current_user.id, "email": current_user.email, "full_name": current_user.full_name},
        base_url,
    )
    sent_count, failed_count, send_err = send_campaign_batch(
        recipients=[recipient],
        subject=f"[TEST] {payload['subject']}",
        headline=payload["headline"],
        message=payload["message"],
        campaign_type=payload["campaign_type"],
        cta_label=payload["cta_label"],
        cta_url=payload["cta_url"],
        promo_info=payload["promo_info"],
        preferences_url=f"{base_url}/my-reels.html",
        instagram_url=cfg.get("instagram_url", "https://www.instagram.com/veerapandi_cybersecurity/"),
    )
    if sent_count > 0:
        return jsonify({"success": True, "message": f"Test preview sent to {current_user.email}."})
    return jsonify({"error": "Failed to send test preview. Check Email Logs." if is_prod else f"Failed to send test preview: {send_err or 'SMTP transport unavailable'}"}), 500


@app.route("/api/admin/broadcast/send", methods=["POST"])
@login_required
@admin_required
@rate_limit(limit=5, period=300)
def admin_broadcast_send():
    cfg = get_site_configs(public_only=True)
    payload, err = _prepare_campaign_payload(request.get_json(silent=True) or {}, currency=cfg.get("currency_symbol", "₹"))
    if err:
        return jsonify({"error": err}), 400

    where_sql = ALLOWED_AUDIENCE_FILTERS[payload["audience_filter"]]
    target_rows = execute_query(
        f"SELECT id, email, full_name FROM users WHERE {where_sql} ORDER BY id ASC",
        fetch=True,
    ) or []

    suppressed_row = execute_query(
        "SELECT COUNT(*) AS cnt FROM users WHERE COALESCE(is_active, TRUE) = TRUE AND COALESCE(email_subscribed, TRUE) = FALSE",
        fetch_one=True,
    ) or {}
    skipped_unsub = int(suppressed_row.get("cnt") or 0)

    if not target_rows:
        return jsonify({"error": "No subscribed active recipients found for the selected audience."}), 400

    base_url = _public_base_url()
    recipients = [_build_recipient_entry(r, base_url) for r in target_rows if is_valid_email(r.get("email"))]
    if not recipients:
        return jsonify({"error": "No valid email addresses found in the selected audience."}), 400

    sent_count, failed_count, send_err = send_campaign_batch(
        recipients=recipients,
        subject=payload["subject"],
        headline=payload["headline"],
        message=payload["message"],
        campaign_type=payload["campaign_type"],
        cta_label=payload["cta_label"],
        cta_url=payload["cta_url"],
        promo_info=payload["promo_info"],
        preferences_url=f"{base_url}/my-reels.html",
        instagram_url=cfg.get("instagram_url", "https://www.instagram.com/veerapandi_cybersecurity/"),
    )

    promo_code = payload["promo_info"]["code"] if payload["promo_info"] else None
    camp = execute_returning(
        """
        INSERT INTO email_campaigns
            (campaign_type, subject, headline, promo_code, audience_filter, target_count, sent_count, failed_count, skipped_unsubscribed, created_by)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        RETURNING id
        """,
        (
            payload["campaign_type"],
            payload["subject"],
            payload["headline"],
            promo_code,
            payload["audience_filter"],
            len(recipients),
            sent_count,
            failed_count,
            skipped_unsub,
            current_user.id,
        ),
    )

    log_audit(
        current_user,
        "email_broadcast_sent",
        "email_campaigns",
        camp["id"] if camp else None,
        f"{payload['campaign_type']} ({payload['audience_filter']}): sent={sent_count}, failed={failed_count}, suppressed={skipped_unsub}",
    )

    if sent_count == 0 and send_err:
        return jsonify({"error": "Broadcast delivery failed. Check Email Logs." if is_prod else f"Broadcast delivery failed: {send_err}"}), 500

    return jsonify({
        "success": True,
        "campaign_id": camp["id"] if camp else None,
        "target_count": len(recipients),
        "sent_count": sent_count,
        "failed_count": failed_count,
        "skipped_unsubscribed": skipped_unsub,
        "message": f"Broadcast sent to {sent_count} of {len(recipients)} subscribed users ({skipped_unsub} unsubscribed skipped).",
    })


# ── DYNAMIC MEDIA STUDIO, SERVICE SHOWCASE & PROMO COUNTDOWN APIS ──
ALLOWED_MEDIA_SLOTS = {
    "hero_slide",
    "standard_01",
    "standard_02",
    "standard_03",
    "standard_04",
    "standard_05",
    "service_card",
    "store_gallery",
}
DEFAULT_SERVICE_IMAGES = {
    "cybersecurity": "/assets/images/service_cybersecurity.png",
    "web": "/assets/images/service_web.png",
    "project": "/assets/images/service_project_dev.png",
}


def _format_media_row(row):
    has_blob = bool(row.get("has_blob") or row.get("data_blob"))
    mtype = "video" if row.get("media_type") == "video" else "image"
    resolved_url = f"/api/media/{row['id']}" if has_blob else normalize_media_url(row.get("url") or "", mtype)
    return {
        "id": row["id"],
        "slot_key": row["slot_key"],
        "ref_id": int(row.get("ref_id") or 0),
        "media_type": mtype,
        "title": row.get("title") or "",
        "url": resolved_url,
        "zoom_scale": float(row.get("zoom_scale") or 1.0),
        "crop_x": float(row.get("crop_x") if row.get("crop_x") is not None else 50.0),
        "crop_y": float(row.get("crop_y") if row.get("crop_y") is not None else 50.0),
        "sort_order": int(row.get("sort_order") or 0),
        "is_active": bool(row.get("is_active", True)),
    }


@app.route("/api/media/<int:media_id>")
def serve_media_asset(media_id):
    row = execute_query("SELECT url, data_blob, mime_type FROM media_assets WHERE id = %s", (media_id,), fetch_one=True)
    if not row:
        abort(404)
    blob = row.get("data_blob")
    if blob and "," in blob:
        try:
            header, b64_data = blob.split(",", 1)
            mime = row.get("mime_type") or "image/jpeg"
            if mime not in ("image/png", "image/jpeg", "image/webp", "image/gif"):
                mime = "image/jpeg"
            raw_bytes = base64.b64decode(b64_data)
            return Response(
                raw_bytes,
                mimetype=mime,
                headers={
                    "Cache-Control": "public, max-age=86400",
                    "X-Content-Type-Options": "nosniff",
                },
            )
        except Exception:
            abort(404)
    url = row.get("url") or ""
    if url and is_safe_url(url, allow_relative=True):
        return redirect(url)
    abort(404)


@app.route("/api/homepage-showcase")
def get_homepage_showcase():
    cached = db_cache.get("homepage_showcase", timeout=60)
    if cached is not None:
        return jsonify(cached)

    media_rows = execute_query(
        """
        SELECT id, slot_key, ref_id, media_type, title, url, (data_blob IS NOT NULL) AS has_blob,
               zoom_scale, crop_x, crop_y, sort_order, is_active
        FROM media_assets
        WHERE COALESCE(is_active, TRUE) = TRUE
        ORDER BY sort_order ASC, id ASC
        """,
        fetch=True,
    ) or []

    hero_slides = []
    standards = {}
    service_media_by_ref = {}
    for mr in media_rows:
        item = _format_media_row(mr)
        sk = item["slot_key"]
        if sk == "hero_slide":
            hero_slides.append(item)
        elif sk in ("standard_01", "standard_02", "standard_03", "standard_04", "standard_05"):
            standards[sk] = item
        elif sk == "service_card":
            service_media_by_ref.setdefault(item["ref_id"], []).append(item)

    svc_rows = execute_query(
        "SELECT * FROM service_cards WHERE COALESCE(is_active, TRUE) = TRUE ORDER BY sort_order ASC, id ASC",
        fetch=True,
    ) or []
    services = []
    for s in svc_rows:
        slides = service_media_by_ref.get(s["id"], [])
        if not slides:
            fallback_img = DEFAULT_SERVICE_IMAGES.get(s.get("slug"), "/assets/images/service_cybersecurity.png")
            slides = [{"id": 0, "media_type": "image", "url": fallback_img, "title": s["title"], "zoom_scale": 1.0, "crop_x": 50.0, "crop_y": 50.0}]
        services.append({
            "id": s["id"],
            "slug": s["slug"],
            "title": s["title"],
            "description": s["description"],
            "cta_label": s.get("cta_label") or "Explore Service →",
            "cta_url": s.get("cta_url") or "services.html",
            "badge_text": s.get("badge_text") or "",
            "slides": slides,
        })

    promo_rows = execute_query(
        """
        SELECT c.code, c.discount_type, c.discount_value, c.min_order_amount, c.max_uses, c.used_count,
               c.expires_at, c.promo_title, c.promo_message, c.applicable_product_id,
               sp.title AS applicable_product_title
        FROM coupons c
        LEFT JOIN store_products sp ON c.applicable_product_id = sp.id
        WHERE c.is_active = TRUE
          AND COALESCE(c.is_featured, TRUE) = TRUE
          AND (c.expires_at IS NULL OR c.expires_at > CURRENT_TIMESTAMP)
          AND (c.max_uses = 0 OR c.used_count < c.max_uses)
        ORDER BY c.expires_at ASC NULLS LAST, c.created_at DESC
        LIMIT 6
        """,
        fetch=True,
    ) or []
    promos = [
        {
            "code": pr["code"],
            "discount_type": pr["discount_type"],
            "discount_value": float(pr["discount_value"]),
            "min_order_amount": float(pr.get("min_order_amount") or 0),
            "expires_at": pr["expires_at"].isoformat() if pr.get("expires_at") else None,
            "promo_title": pr.get("promo_title") or "",
            "promo_message": pr.get("promo_message") or "",
            "applicable_product_id": encrypt_id(pr["applicable_product_id"]) if pr.get("applicable_product_id") else None,
            "applicable_product_title": pr.get("applicable_product_title") or "",
        }
        for pr in promo_rows
    ]

    result = {
        "hero_slides": hero_slides,
        "standards": standards,
        "services": services,
        "promos": promos,
    }
    db_cache.set("homepage_showcase", result)
    return jsonify(result)


@app.route("/api/manage/media/all")
@login_required
@manager_required
def manage_media_all():
    media_rows = execute_query(
        """
        SELECT id, slot_key, ref_id, media_type, title, url, (data_blob IS NOT NULL) AS has_blob,
               zoom_scale, crop_x, crop_y, sort_order, is_active
        FROM media_assets
        ORDER BY slot_key ASC, ref_id ASC, sort_order ASC, id ASC
        """,
        fetch=True,
    ) or []
    svc_rows = execute_query("SELECT * FROM service_cards ORDER BY sort_order ASC, id ASC", fetch=True) or []
    return jsonify({
        "media": [_format_media_row(mr) for mr in media_rows],
        "service_cards": [
            {
                "id": s["id"],
                "slug": s["slug"],
                "title": s["title"],
                "description": s["description"],
                "cta_label": s.get("cta_label") or "Explore Service →",
                "cta_url": s.get("cta_url") or "services.html",
                "badge_text": s.get("badge_text") or "",
                "sort_order": int(s.get("sort_order") or 0),
                "is_active": bool(s.get("is_active", True)),
            }
            for s in svc_rows
        ],
    })


@app.route("/api/manage/media/save", methods=["POST"])
@login_required
@manager_required
def manage_media_save():
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({"error": "Invalid JSON body."}), 400

    slot_key = (data.get("slot_key") or "").strip().lower()
    if slot_key not in ALLOWED_MEDIA_SLOTS:
        return jsonify({"error": "Invalid media slot."}), 400

    media_type = "video" if str(data.get("media_type")).lower() == "video" else "image"
    try:
        ref_id = max(0, int(data.get("ref_id") or 0))
    except (ValueError, TypeError):
        return jsonify({"error": "Invalid reference ID."}), 400

    title = clean_text(data.get("title"), 140) or None
    data_blob_clean = None
    mime_type = None
    url_clean = None

    raw_blob = data.get("data_blob")
    raw_url = clean_text(data.get("url"), 1200)

    if raw_blob:
        if media_type != "image":
            return jsonify({"error": "Direct cropped uploads support images (png/jpg/webp). Use a video URL for videos."}), 400
        data_blob_clean, mime_type = validate_data_image_uri(raw_blob)
        if not data_blob_clean:
            return jsonify({"error": "Uploaded image must be valid PNG/JPEG/WebP under 1.8 MB."}), 400
    elif raw_url:
        if not is_safe_url(raw_url, allow_relative=True):
            return jsonify({"error": "Media URL must be a valid http(s) URL or /assets/ path."}), 400
        url_clean = raw_url
    else:
        return jsonify({"error": "Provide a cropped image upload or a valid media URL."}), 400

    try:
        zoom_scale = max(1.0, min(3.0, float(data.get("zoom_scale") or 1.0)))
        crop_x = max(0.0, min(100.0, float(data.get("crop_x") if data.get("crop_x") is not None else 50.0)))
        crop_y = max(0.0, min(100.0, float(data.get("crop_y") if data.get("crop_y") is not None else 50.0)))
        sort_order = int(data.get("sort_order") or 0)
    except (ValueError, TypeError):
        zoom_scale, crop_x, crop_y, sort_order = 1.0, 50.0, 50.0, 0

    replace_slot = bool(data.get("replace_slot", slot_key.startswith("standard_")))
    if replace_slot and slot_key.startswith("standard_"):
        execute_query("DELETE FROM media_assets WHERE slot_key = %s", (slot_key,))

    if sort_order == 0 and slot_key in ("hero_slide", "service_card"):
        max_row = execute_query(
            "SELECT COALESCE(MAX(sort_order), 0) AS m FROM media_assets WHERE slot_key = %s AND ref_id = %s",
            (slot_key, ref_id),
            fetch_one=True,
        ) or {}
        sort_order = int(max_row.get("m") or 0) + 1

    row = execute_returning(
        """
        INSERT INTO media_assets (
            slot_key, ref_id, media_type, title, url, data_blob, mime_type,
            zoom_scale, crop_x, crop_y, sort_order, is_active, created_by
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, TRUE, %s)
        RETURNING id, slot_key, ref_id, media_type, title, url, (data_blob IS NOT NULL) AS has_blob,
                  zoom_scale, crop_x, crop_y, sort_order, is_active
        """,
        (slot_key, ref_id, media_type, title, url_clean, data_blob_clean, mime_type, zoom_scale, crop_x, crop_y, sort_order, current_user.id),
    )
    db_cache.delete("homepage_showcase")
    log_audit(current_user, "media_asset_saved", "media_assets", row["id"] if row else None, f"{slot_key}:{media_type}")
    return jsonify({"success": True, "item": _format_media_row(row)})


@app.route("/api/manage/media/delete/<int:media_id>", methods=["POST"])
@login_required
@manager_required
def manage_media_delete(media_id):
    execute_query("DELETE FROM media_assets WHERE id = %s", (media_id,))
    db_cache.delete("homepage_showcase")
    log_audit(current_user, "media_asset_deleted", "media_assets", media_id)
    return jsonify({"success": True})


@app.route("/api/manage/media/reorder", methods=["POST"])
@login_required
@manager_required
def manage_media_reorder():
    data = request.get_json(silent=True) or {}
    ids = data.get("ids") if isinstance(data, dict) else None
    if not isinstance(ids, list) or not ids:
        return jsonify({"error": "Ordered IDs list required."}), 400
    for idx, mid in enumerate(ids[:50], start=1):
        try:
            execute_query("UPDATE media_assets SET sort_order = %s WHERE id = %s", (idx, int(mid)))
        except (ValueError, TypeError):
            continue
    db_cache.delete("homepage_showcase")
    return jsonify({"success": True})


@app.route("/api/manage/service-cards/save", methods=["POST"])
@login_required
@manager_required
def manage_service_card_save():
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({"error": "Invalid JSON body."}), 400

    title = clean_text(data.get("title"), 140)
    desc = clean_text(data.get("description"), 1200)
    if not title or len(title) < 2 or not desc:
        return jsonify({"error": "Service title and description are required."}), 400

    cta_label = clean_text(data.get("cta_label"), 60) or "Explore Service →"
    cta_url_raw = (data.get("cta_url") or "services.html").strip()
    if not cta_url_raw.startswith(("http://", "https://", "/")):
        cta_url = cta_url_raw.lstrip("./")
    else:
        cta_url = cta_url_raw
    if not (is_safe_url(cta_url, allow_relative=True) or cta_url.startswith("services.html") or cta_url.startswith("contact.html")):
        return jsonify({"error": "CTA URL must be a valid relative page or http(s) link."}), 400

    badge_text = clean_text(data.get("badge_text"), 60) or None
    is_active = bool(data.get("is_active", True))
    try:
        sort_order = int(data.get("sort_order") or 0)
    except (ValueError, TypeError):
        sort_order = 0

    card_id = data.get("id")
    if card_id:
        try:
            cid = int(card_id)
        except (ValueError, TypeError):
            return jsonify({"error": "Invalid service card ID."}), 400
        execute_query(
            """
            UPDATE service_cards
            SET title = %s, description = %s, cta_label = %s, cta_url = %s,
                badge_text = %s, sort_order = %s, is_active = %s, updated_at = CURRENT_TIMESTAMP
            WHERE id = %s
            """,
            (title, desc, cta_label, cta_url, badge_text, sort_order, is_active, cid),
        )
        db_cache.delete("homepage_showcase")
        log_audit(current_user, "service_card_updated", "service_cards", cid, title)
        return jsonify({"success": True, "id": cid})

    slug_base = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:45] or "service"
    slug = f"{slug_base}-{secrets.token_hex(2)}"
    if sort_order == 0:
        max_row = execute_query("SELECT COALESCE(MAX(sort_order), 0) AS m FROM service_cards", fetch_one=True) or {}
        sort_order = int(max_row.get("m") or 0) + 1

    row = execute_returning(
        """
        INSERT INTO service_cards (slug, title, description, cta_label, cta_url, badge_text, sort_order, is_active)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        RETURNING id
        """,
        (slug, title, desc, cta_label, cta_url, badge_text, sort_order, is_active),
    )
    db_cache.delete("homepage_showcase")
    log_audit(current_user, "service_card_created", "service_cards", row["id"] if row else None, title)
    return jsonify({"success": True, "id": row["id"] if row else None})


@app.route("/api/manage/service-cards/delete/<int:card_id>", methods=["POST"])
@login_required
@manager_required
def manage_service_card_delete(card_id):
    execute_query("DELETE FROM media_assets WHERE slot_key = 'service_card' AND ref_id = %s", (card_id,))
    execute_query("DELETE FROM service_cards WHERE id = %s", (card_id,))
    db_cache.delete("homepage_showcase")
    log_audit(current_user, "service_card_deleted", "service_cards", card_id)
    return jsonify({"success": True})


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5001))
    app.run(host="0.0.0.0", port=port, debug=os.getenv("FLASK_DEBUG", "false").lower() == "true")
