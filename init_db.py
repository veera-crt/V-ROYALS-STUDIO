from backend.database import ensure_database_schema


def init_db():
    ok = ensure_database_schema(seed_defaults=True)
    if ok:
        print("✅ Database synchronization complete. Tables, migrations, and default configurations verified.")
    else:
        print("❌ Database synchronization failed. Check DATABASE_URL and PostgreSQL connectivity.")


if __name__ == "__main__":
    init_db()
