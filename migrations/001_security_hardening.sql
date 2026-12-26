-- Migration 001: V Royal Innovations Security Hardening
-- Reversible PostgreSQL migration for session revocation, distributed rate limiting,
-- and cross-container single-use OTP replay protection.
-- Note: Zero destructive changes to existing users, payments, store_products, or user_reels.

-- === UP ===
ALTER TABLE users
    ADD COLUMN IF NOT EXISTS session_version INTEGER NOT NULL DEFAULT 1;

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

CREATE INDEX IF NOT EXISTS idx_sec_rl_bucket_actor ON security_rate_limits(bucket, actor_key, hit_at DESC);
CREATE INDEX IF NOT EXISTS idx_used_sec_tokens_exp ON used_security_tokens(expires_at);

-- === DOWN (rollback only if reverting hardening release) ===
-- DROP INDEX IF EXISTS idx_used_sec_tokens_exp;
-- DROP INDEX IF EXISTS idx_sec_rl_bucket_actor;
-- DROP TABLE IF EXISTS used_security_tokens;
-- DROP TABLE IF EXISTS security_rate_limits;
-- ALTER TABLE users DROP COLUMN IF EXISTS session_version;
