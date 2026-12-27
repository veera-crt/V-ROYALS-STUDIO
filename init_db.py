import sys
from dotenv import load_dotenv

load_dotenv()

from backend.database import ensure_database_schema, execute_query
from backend.security import ENC_PREFIX, encrypt_secret_field


def encrypt_existing_delivery_links():
    """Idempotently encrypt any legacy plaintext delivery links at rest with Fernet (AES + HMAC)."""
    encrypted_count = 0
    try:
        products = execute_query("SELECT id, source_code_link, guide_link FROM store_products", fetch=True) or []
        for p in products:
            src = p.get("source_code_link")
            guide = p.get("guide_link")
            new_src = encrypt_secret_field(src) if src and not str(src).startswith(ENC_PREFIX) else src
            new_guide = encrypt_secret_field(guide) if guide and not str(guide).startswith(ENC_PREFIX) else guide
            if new_src != src or new_guide != guide:
                execute_query(
                    "UPDATE store_products SET source_code_link = %s, guide_link = %s WHERE id = %s",
                    (new_src, new_guide, p["id"]),
                )
                encrypted_count += 1

        reels = execute_query("SELECT id, drive_link, guide_link FROM user_reels", fetch=True) or []
        for r in reels:
            drv = r.get("drive_link")
            guide = r.get("guide_link")
            new_drv = encrypt_secret_field(drv) if drv and not str(drv).startswith(ENC_PREFIX) else drv
            new_guide = encrypt_secret_field(guide) if guide and not str(guide).startswith(ENC_PREFIX) else guide
            if new_drv != drv or new_guide != guide:
                execute_query(
                    "UPDATE user_reels SET drive_link = %s, guide_link = %s WHERE id = %s",
                    (new_drv, new_guide, r["id"]),
                )
                encrypted_count += 1
        return encrypted_count
    except Exception as e:
        print(f"⚠️  Skipped encryption backfill: {e}")
        return 0


def init_db(seed_defaults=False):
    ok = ensure_database_schema(seed_defaults=seed_defaults)
    if ok:
        enc_rows = encrypt_existing_delivery_links()
        print(f"✅ Database synchronization complete. Tables, migrations, and default configurations verified. Encrypted {enc_rows} record(s) at rest.")
    else:
        print("❌ Database synchronization failed. Check DATABASE_URL and PostgreSQL connectivity.")


if __name__ == "__main__":
    # Never auto-seed sample demo products unless explicitly requested with --seed-demo
    init_db(seed_defaults="--seed-demo" in sys.argv)
