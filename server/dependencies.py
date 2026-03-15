"""Dependencies for FastAPI routes (authentication, cache, etc.)."""

import logging
from typing import Annotated
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPBasic, HTTPBasicCredentials

from timetree_exporter.api.auth import login, AuthenticationError
from server.models import UserContext
from server.cache import CacheManager

logger = logging.getLogger(__name__)

# HTTP Basic Auth security scheme
security = HTTPBasic()

# Global cache manager instance
_cache_manager: CacheManager | None = None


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
        session_id = login(email, password)
        if session_id is None:
            logger.warning("Login returned None for user: %s", email)
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Authentication failed: No session returned",
                headers={"WWW-Authenticate": 'Basic realm="TimeTree Exporter"'},
            )

        logger.info("User authenticated successfully: %s", email)
        return UserContext(email=email, session_id=session_id)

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
