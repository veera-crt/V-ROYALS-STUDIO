import base64
import hashlib
import hmac
import html
import math
import os
import re
import secrets
from urllib.parse import urlparse
from cryptography.fernet import Fernet, InvalidToken
from flask import request, session, current_app
from itsdangerous import URLSafeSerializer
from backend.database import execute_query


ALLOWED_CATEGORIES = {"web", "cybersecurity", "project"}
ALLOWED_ROLES = {"user", "manager", "admin"}
ALLOWED_INQUIRY_STATUSES = {"new", "in_progress", "quoted", "closed"}
ALLOWED_ORDER_STATUSES = {"created", "captured", "failed", "refunded", "manual"}


def get_owner_admin_emails():
    raw = os.getenv("ADMIN_EMAILS", "veeranpandian62@gmail.com")
    return {e.strip().lower() for e in raw.split(",") if e.strip()}


def get_client_ip():
    ip = request.headers.get("X-Forwarded-For", request.remote_addr or "")
    if ip and "," in ip:
        ip = ip.split(",")[0].strip()
    return (ip or "")[:64]


def get_csrf_token():
    token = session.get("_csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["_csrf_token"] = token
    return token


def verify_csrf_token():
    expected = session.get("_csrf_token")
    if not expected:
        return False
    provided = request.headers.get("X-CSRF-Token")
    if not provided:
        if request.is_json:
            payload = request.get_json(silent=True) or {}
            if isinstance(payload, dict):
                provided = payload.get("csrf_token")
        else:
            provided = request.form.get("csrf_token")
    if not provided or not isinstance(provided, str):
        return False
    return hmac.compare_digest(expected, provided)


def is_same_origin_request():
    """Verify Origin/Referer headers on mutating requests as defense-in-depth."""
    origin = request.headers.get("Origin")
    referer = request.headers.get("Referer")
    host = request.host
    if origin:
        parsed = urlparse(origin)
        if parsed.netloc and parsed.netloc != host:
            return False
    if referer and not origin:
        parsed = urlparse(referer)
        if parsed.netloc and parsed.netloc != host:
            return False
    return True


def _get_signing_secret():
    secret = None
    try:
        secret = current_app.secret_key
    except RuntimeError:
        pass
    secret = secret or os.getenv("SECRET_KEY")
    if not secret:
        raise RuntimeError("SECRET_KEY is required for cryptographic signing and encryption.")
    return str(secret)


def get_id_serializer():
    return URLSafeSerializer(_get_signing_secret())


def encrypt_id(integer_id):
    try:
        return get_id_serializer().dumps(int(integer_id))
    except Exception:
        return None


def decrypt_id(encrypted_id_str):
    if not encrypted_id_str:
        return None
    try:
        return int(get_id_serializer().loads(str(encrypted_id_str).strip()))
    except Exception:
        return None


def get_unsubscribe_serializer():
    return URLSafeSerializer(_get_signing_secret(), salt="vroyals-email-unsubscribe")


ENC_PREFIX = "enc:v1:"


def _get_fernet_cipher():
    """Build an authenticated Fernet cipher (AES-128-CBC + HMAC-SHA256) using a domain-separated key."""
    override_key = (os.getenv("DATA_ENCRYPTION_KEY") or "").strip()
    raw_material = override_key if override_key else f"vroyals-fernet-at-rest-v1:{_get_signing_secret()}"
    derived = base64.urlsafe_b64encode(hashlib.sha256(raw_material.encode("utf-8")).digest())
    return Fernet(derived)


def encrypt_secret_field(value):
    """Encrypt sensitive fields (private repo/Drive delivery URLs) at rest with Fernet. Idempotent."""
    if value is None:
        return None
    s = str(value).strip()
    if not s:
        return None
    if s.startswith(ENC_PREFIX):
        return s
    token = _get_fernet_cipher().encrypt(s.encode("utf-8")).decode("ascii")
    return f"{ENC_PREFIX}{token}"


def decrypt_secret_field(value):
    """Decrypt 'enc:v1:...' values; transparently returns legacy plaintext during migration."""
    if not value:
        return ""
    s = str(value).strip()
    if not s.startswith(ENC_PREFIX):
        return s
    token = s[len(ENC_PREFIX):].encode("ascii")
    try:
        return _get_fernet_cipher().decrypt(token).decode("utf-8")
    except (InvalidToken, ValueError, TypeError):
        return ""


def generate_unsubscribe_token(user_id, email):
    """Create a tamper-proof HMAC-signed token bound to both user_id and normalized email."""
    return get_unsubscribe_serializer().dumps({
        "u": int(user_id),
        "e": str(email).strip().lower(),
    })


def verify_unsubscribe_token(token):
    """Verify signed unsubscribe token and return (user_id, email) or (None, None)."""
    if not token or not isinstance(token, str):
        return None, None
    try:
        payload = get_unsubscribe_serializer().loads(token.strip())
        if not isinstance(payload, dict):
            return None, None
        uid = int(payload.get("u"))
        email = str(payload.get("e") or "").strip().lower()
        if uid <= 0 or not is_valid_email(email):
            return None, None
        return uid, email
    except Exception:
        return None, None


def mask_email(email):
    """Mask an email address for safe status confirmation display."""
    if not email or "@" not in email:
        return "your account email"
    local, domain = email.split("@", 1)
    prefix = local[:2] if len(local) > 2 else local[:1]
    return f"{prefix}***@{domain}"


def is_safe_for_headers(val):
    if not val or not isinstance(val, str):
        return False
    return "\r" not in val and "\n" not in val and "\x00" not in val


def is_valid_email(email_str):
    if not email_str or not isinstance(email_str, str):
        return False
    email_str = email_str.strip().lower()
    if len(email_str) > 254 or not is_safe_for_headers(email_str):
        return False
    pattern = r"^[a-zA-Z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)+$"
    return bool(re.match(pattern, email_str))


def validate_password(password):
    if not password or not isinstance(password, str):
        return False, "Password is required."
    if len(password) < 8 or len(password) > 128:
        return False, "Password must be between 8 and 128 characters."
    if not re.search(r"[A-Za-z]", password) or not re.search(r"\d", password):
        return False, "Password must include at least one letter and one number."
    return True, None


def clean_text(val, max_len=1000, allow_newlines=False):
    """Sanitize control characters and whitespace while keeping text unmangled in DB."""
    if val is None:
        return None
    s = str(val).replace("\x00", "")
    # Unescape any legacy stored HTML entities to avoid double-encoding
    if "&" in s and ";" in s:
        s = html.unescape(s)
    if allow_newlines:
        s = re.sub(r"[^\S\r\n]+", " ", s)
        s = s.replace("\r\n", "\n").replace("\r", "\n")
        s = re.sub(r"[\x01-\x08\x0b\x0c\x0e-\x1f\x7f]", "", s)
    else:
        s = re.sub(r"[\x01-\x1f\x7f]", " ", s)
        s = re.sub(r"\s+", " ", s)
    s = s.strip()
    if len(s) > max_len:
        s = s[:max_len]
    return s


def is_safe_url(url, allow_relative=True):
    if not url or not isinstance(url, str):
        return False
    u = url.strip()
    if not u or len(u) > 2000 or not is_safe_for_headers(u):
        return False
    if u.startswith("/"):
        # Allow local relative assets/routes but block protocol-relative '//evil.com'
        return allow_relative and not u.startswith("//")
    parsed = urlparse(u)
    return parsed.scheme in ("http", "https") and bool(parsed.netloc)


def clean_drive_url(url):
    if not url:
        return url
    url = str(url).strip()
    if "drive.google.com" in url:
        match_d = re.search(r"/file/d/([a-zA-Z0-9_-]+)", url)
        if match_d:
            return f"https://lh3.googleusercontent.com/d/{match_d.group(1)}"
        match_id = re.search(r"[?&]id=([a-zA-Z0-9_-]+)", url)
        if match_id:
            return f"https://lh3.googleusercontent.com/d/{match_id.group(1)}"
    return url


ALLOWED_DATA_IMAGE_MIMES = {"image/png", "image/jpeg", "image/jpg", "image/webp", "image/gif"}


def validate_data_image_uri(data_uri, max_chars=2_400_000):
    """Validate an uploaded canvas-cropped data:image/...;base64,... string (no SVG)."""
    if not data_uri or not isinstance(data_uri, str):
        return None, None
    s = data_uri.strip()
    if len(s) > max_chars:
        return None, None
    m = re.match(r"^data:(image/[a-zA-Z0-9.+-]+);base64,([A-Za-z0-9+/=\s]+)$", s)
    if not m:
        return None, None
    mime = m.group(1).lower()
    if mime not in ALLOWED_DATA_IMAGE_MIMES:
        return None, None
    if mime == "image/jpg":
        mime = "image/jpeg"
    b64_clean = re.sub(r"\s+", "", m.group(2))
    return f"data:{mime};base64,{b64_clean}", mime


def normalize_media_url(url, media_type="image"):
    """Clean image/video URLs safely while preserving YouTube/Drive video preview URLs cleanly."""
    if not url or not isinstance(url, str):
        return ""
    u = url.strip()
    if media_type == "video":
        return u
    return clean_drive_url(u)


def validate_category(cat):
    if not cat or not isinstance(cat, str):
        return None
    cat_lower = cat.strip().lower()
    return cat_lower if cat_lower in ALLOWED_CATEGORIES else None


def validate_role(role):
    if not role or not isinstance(role, str):
        return None
    r = role.strip().lower()
    return r if r in ALLOWED_ROLES else None


def validate_inquiry_status(status):
    if not status or not isinstance(status, str):
        return None
    s = status.strip().lower()
    return s if s in ALLOWED_INQUIRY_STATUSES else None


def validate_order_status(status):
    if not status or not isinstance(status, str):
        return None
    s = status.strip().lower()
    return s if s in ALLOWED_ORDER_STATUSES else None


def validate_price(price_val, max_val=10_000_000):
    try:
        p = float(price_val)
        if math.isfinite(p) and 0 <= p <= max_val:
            return round(p, 2)
    except (ValueError, TypeError):
        pass
    return None


def contains_links(text):
    if not text or not isinstance(text, str):
        return False
    if re.search(r"https?://|www\.", text, re.IGNORECASE):
        return True
    common_tlds = r"\.(com|net|org|co|info|io|xyz|biz|in|edu|gov|ru|tk|cn)\b"
    return bool(re.search(common_tlds, text, re.IGNORECASE))


def sanitize_csv_cell(val):
    s = "" if val is None else str(val)
    s = s.replace("\r", " ").replace("\n", " ")
    if s and s[0] in ("=", "+", "-", "@", "\t"):
        s = "'" + s
    return s


def log_audit(actor_user, action, target_type=None, target_id=None, details=None):
    """Persist security and administrative events into audit_logs."""
    try:
        actor_id = getattr(actor_user, "id", None) if actor_user and getattr(actor_user, "is_authenticated", False) else None
        actor_email = getattr(actor_user, "email", None) if actor_user and getattr(actor_user, "is_authenticated", False) else "anonymous"
        actor_role = getattr(actor_user, "role", None) if actor_user and getattr(actor_user, "is_authenticated", False) else "guest"
        execute_query(
            """
            INSERT INTO audit_logs (actor_id, actor_email, actor_role, action, target_type, target_id, details, ip_address)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                actor_id,
                clean_text(actor_email, 255),
                clean_text(actor_role, 30),
                clean_text(action, 100),
                clean_text(target_type, 60) if target_type else None,
                clean_text(str(target_id), 120) if target_id is not None else None,
                clean_text(details, 1500, allow_newlines=True) if details else None,
                get_client_ip(),
            ),
        )
    except Exception:
        pass
