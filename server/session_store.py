"""Persistent, per-account TimeTree session store.

TimeTree sends a "new sign-in" e-mail whenever the sign-in API is called. To
avoid that on every calendar refresh, an authenticated session is kept per
account and reused until the password changes or the session stops working.

The password itself is never stored: only a salted PBKDF2 hash, used to detect
when the configured password changed.
"""

import contextlib
import hashlib
import hmac
import json
import logging
import os
import secrets
import time
from pathlib import Path
from typing import Any

import portalocker

logger = logging.getLogger(__name__)

DEFAULT_DIR = os.environ.get("TIMETREE_CACHE_DIR", "/tmp/timetree_cache")
DEFAULT_PATH = Path(DEFAULT_DIR) / "sessions.json"

PBKDF2_ITERATIONS = 120_000
# Reuse a session for 30 days by default; a stale one is replaced on next use.
DEFAULT_MAX_AGE = int(os.environ.get("TIMETREE_SESSION_MAX_AGE", "2592000"))


def hash_password(password: str, salt: str) -> str:
    """Derive a PBKDF2 hash for the given password and hex salt."""
    return hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), bytes.fromhex(salt), PBKDF2_ITERATIONS
    ).hex()


class SessionStore:
    """JSON-file backed store of per-account sessions."""

    def __init__(self, path: str | Path | None = None, max_age: int = DEFAULT_MAX_AGE):
        self.path = Path(path or DEFAULT_PATH)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.max_age = max_age
        self._lock_path = self.path.with_suffix(".lock")

    @contextlib.contextmanager
    def _locked(self):
        with portalocker.Lock(self._lock_path, timeout=5):
            yield

    def _read(self) -> dict[str, Any]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {"version": 1, "accounts": {}}
        except ValueError:
            logger.warning("Session store is corrupted, starting fresh: %s", self.path)
            return {"version": 1, "accounts": {}}

        if not isinstance(data.get("accounts"), dict):
            return {"version": 1, "accounts": {}}
        return data

    def _write(self, data: dict[str, Any]) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")
        tmp.chmod(0o600)
        tmp.replace(self.path)

    def get(self, email: str) -> dict[str, Any] | None:
        """Return the stored record for an account, if any."""
        with self._locked():
            return self._read()["accounts"].get(email)

    def save(self, email: str, password: str, session_id: str) -> None:
        """Store (or replace) the session and password hash for an account."""
        salt = secrets.token_hex(16)
        record = {
            "salt": salt,
            "password_hash": hash_password(password, salt),
            "session_id": session_id,
            "updated_at": time.time(),
        }
        with self._locked():
            data = self._read()
            data["accounts"][email] = record
            self._write(data)
        logger.info("Stored TimeTree session for %s", email)

    def invalidate(self, email: str) -> None:
        """Drop the stored session so the next request signs in again."""
        with self._locked():
            data = self._read()
            if data["accounts"].pop(email, None) is not None:
                self._write(data)
                logger.info("Invalidated TimeTree session for %s", email)

    def verify(self, record: dict[str, Any], password: str) -> bool:
        """Check whether the given password matches the stored hash."""
        try:
            salt = record["salt"]
            expected = record["password_hash"]
        except KeyError:
            return False
        return hmac.compare_digest(hash_password(password, salt), expected)

    def is_fresh(self, record: dict[str, Any]) -> bool:
        """Check whether the stored session is still within its max age."""
        updated_at = record.get("updated_at", 0)
        return (time.time() - updated_at) <= self.max_age
