from backend.database import execute_query


class StudioStats:
    @staticmethod
    def get_overall_stats():
        try:
            row = execute_query(
                """
                SELECT
                    (SELECT COUNT(*) FROM users WHERE COALESCE(is_active, TRUE) = TRUE) AS clients,
                    (SELECT COUNT(*) FROM store_products) AS projects,
                    (SELECT COUNT(*) FROM store_products WHERE LOWER(category) = 'cybersecurity') AS cat_cyber,
                    (SELECT COUNT(*) FROM store_products WHERE LOWER(category) = 'web') AS cat_web,
                    (SELECT COUNT(*) FROM store_products WHERE LOWER(category) = 'project') AS cat_project,
                    (SELECT COALESCE(AVG(rating), 5.0) FROM reviews WHERE COALESCE(is_approved, TRUE) = TRUE) AS avg_rating,
                    (SELECT COUNT(*) FROM reviews WHERE COALESCE(is_approved, TRUE) = TRUE) AS review_count,
                    (SELECT value FROM site_configs WHERE key = 'years_experience' LIMIT 1) AS years_val
                """,
                fetch_one=True,
            ) or {}

            try:
                years = max(1, int(float(row["years_val"]))) if row.get("years_val") else 1
            except (ValueError, TypeError):
                years = 1

            return {
                "clients": int(row.get("clients") or 0),
                "projects": int(row.get("projects") or 0),
                "rating": round(float(row.get("avg_rating") or 5.0), 1),
                "review_count": int(row.get("review_count") or 0),
                "years": years,
                "details": {
                    "cybersecurity": int(row.get("cat_cyber") or 0),
                    "web": int(row.get("cat_web") or 0),
                    "project": int(row.get("cat_project") or 0),
                },
            }
        except Exception as e:
            print(f"Stats Error: {e}")
            return {
                "clients": 0,
                "projects": 0,
                "rating": 5.0,
                "review_count": 0,
                "years": 1,
                "details": {"cybersecurity": 0, "web": 0, "project": 0},
            }
