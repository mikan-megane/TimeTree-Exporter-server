"""Dependencies for FastAPI routes (authentication, cache, etc.)."""

import hashlib
import logging
import os
import threading
import time
from typing import Annotated
from urllib.parse import unquote

from fastapi import Depends, HTTPException, status
from fastapi.concurrency import run_in_threadpool
from fastapi.security import HTTPBasic, HTTPBasicCredentials

from server.cache import CacheManager
from server.models import UserContext
from server.session_store import SessionStore
from timetree_exporter.api.auth import AuthenticationError, login

logger = logging.getLogger(__name__)

# HTTP Basic Auth security scheme
security = HTTPBasic()

# Seconds a failed login is remembered, so clients that retry every minute
# do not hammer the TimeTree API (which starts answering `code=-403`).
FAILED_LOGIN_TTL = int(os.environ.get("TIMETREE_FAILED_LOGIN_TTL", "60"))

# Global cache manager instance
_cache_manager: CacheManager | None = None

# Global session store instance
_session_store: SessionStore | None = None

# Failed login attempts, only kept in memory for a short while.
_failed_logins: dict[str, float] = {}
_failed_login_lock = threading.Lock()


def get_cache() -> CacheManager:
    """
    Get the global cache manager instance.

    Returns:
        CacheManager instance
    """
    global _cache_manager
    if _cache_manager is None:
        _cache_manager = CacheManager()
    return _cache_manager


def get_session_store() -> SessionStore:
    """Get the global persistent session store."""
    global _session_store
    if _session_store is None:
        _session_store = SessionStore()
    return _session_store


def decode_url_credentials(email: str, password: str) -> tuple[str, str]:
    """
    Percent-decode credentials sent in the HTTP Basic auth header.

    Clients that embed credentials in the subscription URL
    (``http://user%40example.com:pass@host:8087/calendar/xxx.ics``) send the
    encoded userinfo verbatim, so the server receives ``user%40example.com``
    instead of ``user@example.com``. TimeTree rejects such a login with
    ``code=-403``. Values without ``%`` are returned unchanged.
    """
    return unquote(email), unquote(password)


def _credential_candidates(email: str, password: str) -> list[tuple[str, str]]:
    """
    Return credential pairs to try, most likely first.

    If the username is percent-encoded it is almost certainly a URL userinfo
    value, so the decoded form is tried first. The raw form is kept as a
    fallback so literals such as ``%`` in a password keep working.
    """
    decoded_email, decoded_password = decode_url_credentials(email, password)
    if (decoded_email, decoded_password) == (email, password):
        return [(email, password)]
    if decoded_email != email:
        return [(decoded_email, decoded_password), (email, password)]
    return [(email, password), (decoded_email, decoded_password)]


def _login_failure_key(email: str, password: str) -> str:
    digest = hashlib.sha256(password.encode("utf-8")).hexdigest()
    return f"{email}:{digest}"


def _recent_failure(email: str, password: str) -> bool:
    key = _login_failure_key(email, password)
    with _failed_login_lock:
        expires_at = _failed_logins.get(key)
        if expires_at is None:
            return False
        if expires_at <= time.time():
            _failed_logins.pop(key, None)
            return False
        return True


def _remember_failure(email: str, password: str) -> None:
    with _failed_login_lock:
        _failed_logins[_login_failure_key(email, password)] = time.time() + FAILED_LOGIN_TTL


def authenticate(email: str, password: str) -> UserContext:
    """
    Return a TimeTree session for the account.

    The stored session is reused while the submitted password matches the
    stored hash; TimeTree is only asked to sign in again when the password
    changed, the session is unknown, or it exceeded its max age.

    Raises:
        AuthenticationError: If the credential variants are rejected
    """
    store = get_session_store()

    for attempt_email, attempt_password in _credential_candidates(email, password):
        record = store.get(attempt_email)
        if record is not None:
            if not store.verify(record, attempt_password):
                logger.info("Password changed for %s, signing in again", attempt_email)
            elif record.get("session_id") and store.is_fresh(record):
                logger.debug("Reusing stored session for %s", attempt_email)
                return UserContext(
                    email=attempt_email,
                    session_id=record["session_id"],
                    password=attempt_password,
                )

        if _recent_failure(attempt_email, attempt_password):
            continue

        try:
            session_id = login(attempt_email, attempt_password)
        except AuthenticationError:
            _remember_failure(attempt_email, attempt_password)
            continue

        if session_id is None:
            _remember_failure(attempt_email, attempt_password)
            continue

        if attempt_email != email:
            logger.info("Decoded percent-encoded credentials: %s -> %s", email, attempt_email)

        store.save(attempt_email, attempt_password, session_id)
        return UserContext(email=attempt_email, session_id=session_id, password=attempt_password)

    raise AuthenticationError("Login failed")


async def get_current_user(
    credentials: Annotated[HTTPBasicCredentials, Depends(security)],
) -> UserContext:
    """
    Authenticate user via HTTP Basic Auth and return user context.

    Args:
        credentials: HTTP Basic credentials (email as username, password as password)

    Returns:
        UserContext with email and session_id

    Raises:
        HTTPException: If authentication fails
    """
    email = credentials.username
    password = credentials.password

    logger.debug("Attempting authentication for user: %s", email)

    try:
        user = await run_in_threadpool(authenticate, email, password)
        logger.info("User authenticated: %s", user.email)
        return user

    except AuthenticationError as e:
        logger.warning("AuthenticationError for user %s: %s", email, e)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication failed: Invalid credentials",
            headers={"WWW-Authenticate": 'Basic realm="TimeTree Exporter"'},
        ) from e
    except Exception as e:
        logger.error("Unexpected error during authentication for user %s: %s", email, e)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Authentication error: {e}",
        ) from e


# Type aliases for dependency injection
CurrentUserDep = Annotated[UserContext, Depends(get_current_user)]
CacheDep = Annotated[CacheManager, Depends(get_cache)]
