"""Generate per-run credentials for the e2e stack and print them as KEY='value' lines.

Single quotes matter: bcrypt hashes contain '$', which docker compose / sh would otherwise expand.
Nothing here is committed; run.sh writes the output to the git-ignored e2e/.e2e.env (mode 600).
"""
import hashlib
import secrets

import bcrypt


def generate() -> dict[str, str]:
    admin_password = secrets.token_urlsafe(18)
    api_key = "fnd_" + secrets.token_hex(24)
    return {
        "E2E_DB_PASSWORD": secrets.token_hex(16),
        "E2E_REDIS_PASSWORD": secrets.token_hex(16),
        "E2E_JWT_SECRET": secrets.token_urlsafe(48),
        "E2E_ADMIN_PASSWORD": admin_password,
        "E2E_ADMIN_HASH": bcrypt.hashpw(admin_password.encode(), bcrypt.gensalt(rounds=10)).decode(),
        "E2E_API_KEY": api_key,
        "E2E_APIKEY_HASH": hashlib.sha256(api_key.encode()).hexdigest(),  # keys are stored as SHA-256 (CLAUDE.md)
        "E2E_APIKEY_PREFIX": api_key[:8],
    }


if __name__ == "__main__":
    for key, value in generate().items():
        print(f"{key}='{value}'")
