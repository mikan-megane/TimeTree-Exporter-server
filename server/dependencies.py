"""Dependencies for FastAPI routes (authentication, cache, etc.)."""

import hashlib
import logging
import os
import threading
import time
from dataclasses import dataclass
from typing import Annotated, Dict, List, Tuple
from urllib.parse import unquote

from fastapi import Depends, HTTPException, status
from fastapi.concurrency import run_in_threadpool
from fastapi.security import HTTPBasic, HTTPBasicCredentials

from timetree_exporter.api.auth import login, AuthenticationError
from server.models import UserContext
from server.cache import CacheManager

logger = logging.getLogger(__name__)

# HTTP Basic Auth security scheme
security = HTTPBasic()

# Seconds a successful login is reused before calling the sign-in API again.
SESSION_TTL = int(os.environ.get("TIMETREE_SESSION_TTL", "1800"))

# Seconds a failed login is remembered, so clients that retry every minute
# do not hammer the TimeTree API (which starts answering `code=-403`).
FAILED_LOGIN_TTL = int(os.environ.get("TIMETREE_FAILED_LOGIN_TTL", "60"))

# Global cache manager instance
_cache_manager: CacheManager | None = None


@dataclass
class _CachedAuth:
    """Result of a login attempt, cached by credential pair."""

    expires_at: float
    email: str | None = None
    session_id: str | None = None


_session_cache: Dict[str, _CachedAuth] = {}
_session_cache_lock = threading.Lock()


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


def decode_url_credentials(email: str, password: str) -> Tuple[str, str]:
    """
    Percent-decode credentials sent in the HTTP Basic auth header.

    Clients that embed credentials in the subscription URL
    (``http://user%40example.com:pass@host:8087/calendar/xxx.ics``) send the
    encoded userinfo verbatim, so the server receives ``user%40example.com``
    instead of ``user@example.com``. TimeTree rejects such a login with
    ``code=-403``. Values without ``%`` are returned unchanged.
    """
    return unquote(email), unquote(password)


def _credential_key(email: str, password: str) -> str:
    """Build a cache key for a credential pair (password is hashed)."""
    digest = hashlib.sha256(password.encode("utf-8")).hexdigest()
    return f"{email}:{digest}"


def _credential_candidates(email: str, password: str) -> List[Tuple[str, str]]:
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


def authenticate(email: str, password: str) -> UserContext:
    """
    Log in to TimeTree and return the authenticated user context.

    Successful sessions are cached for ``TIMETREE_SESSION_TTL`` seconds and
    failed attempts for ``TIMETREE_FAILED_LOGIN_TTL`` seconds.

    Raises:
        AuthenticationError: If every credential variant is rejected
    """
    cache_key = _credential_key(email, password)
    now = time.time()

    with _session_cache_lock:
        cached = _session_cache.get(cache_key)

    if cached is not None and cached.expires_at > now:
        if cached.session_id is None:
            raise AuthenticationError("Login failed (recent attempt cached)")
        return UserContext(email=cached.email or email, session_id=cached.session_id)

    last_error: AuthenticationError | None = None

    for attempt_email, attempt_password in _credential_candidates(email, password):
        try:
            session_id = login(attempt_email, attempt_password)
        except AuthenticationError as exc:
            last_error = exc
            continue

        if session_id is None:
            last_error = AuthenticationError("Login returned no session")
            continue

        if attempt_email != email:
            logger.info(
                "Decoded percent-encoded credentials: %s -> %s", email, attempt_email
            )

        with _session_cache_lock:
            _session_cache[cache_key] = _CachedAuth(
                expires_at=now + SESSION_TTL,
                email=attempt_email,
                session_id=session_id,
            )
        return UserContext(email=attempt_email, session_id=session_id)

    with _session_cache_lock:
        _session_cache[cache_key] = _CachedAuth(expires_at=now + FAILED_LOGIN_TTL)

    raise last_error or AuthenticationError("Login failed")


def clear_session_cache() -> None:
    """Drop all cached login sessions (used by tests and admin restarts)."""
    with _session_cache_lock:
        _session_cache.clear()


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
        logger.info("User authenticated successfully: %s", user.email)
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
