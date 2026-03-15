"""File-based cache manager for TimeTree calendar data."""

import os
import pickle
import logging
import time
import portalocker
from typing import Optional, Dict, Any
from pathlib import Path

logger = logging.getLogger(__name__)

# Default TTL: 1 hour (3600 seconds)
DEFAULT_TTL = 3600
DEFAULT_CACHE_DIR = "/tmp/timetree_cache"


class CacheManager:
    """File-based cache manager with TTL support."""

    def __init__(self, cache_dir: str = DEFAULT_CACHE_DIR):
        """
        Initialize the cache manager.

        Args:
            cache_dir: Directory to store cache files
        """
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        logger.info("Cache directory: %s", self.cache_dir)

    def _get_cache_path(self, key: str) -> Path:
        """Get the file path for a cache key."""
        # Sanitize key to be safe as filename
        safe_key = key.replace("/", "_").replace(":", "_")
        return self.cache_dir / f"{safe_key}.cache"

    def get(self, key: str) -> Optional[Dict[str, Any]]:
        """
        Get cached data by key.

        Args:
            key: Cache key (format: "email:calendar_id")

        Returns:
            Cached data dict or None if not found
        """
        cache_path = self._get_cache_path(key)

        if not cache_path.exists():
            logger.debug("Cache miss: key=%s (file not found)", key)
            return None

        try:
            with portalocker.Lock(cache_path, mode="rb", timeout=5) as f:
                data = pickle.load(f)

            # Check if expired
            if self._is_expired(data):
                logger.debug("Cache miss: key=%s (expired)", key)
                return None

            logger.info("Cache hit: key=%s", key)
            return data

        except (pickle.PickleError, EOFError) as e:
            logger.warning("Cache file corrupted for key=%s: %s", key, e)
            # Remove corrupted cache file
            try:
                cache_path.unlink()
            except OSError:
                pass
            return None
        except portalocker.LockTimeout:
            logger.warning("Cache lock timeout for key=%s", key)
            return None

    def set(self, key: str, data: Dict[str, Any], ttl: int = DEFAULT_TTL) -> None:
        """
        Set cached data with TTL.

        Args:
            key: Cache key (format: "email:calendar_id")
            data: Data to cache (should include 'ical_bytes')
            ttl: Time to live in seconds
        """
        cache_path = self._get_cache_path(key)

        # Add timestamp to data
        cache_data = {
            "timestamp": time.time(),
            "ttl": ttl,
            **data,
        }

        try:
            # Write to temporary file first, then rename for atomicity
            temp_path = cache_path.with_suffix(".tmp")
            with portalocker.Lock(temp_path, mode="wb", timeout=5) as f:
                pickle.dump(cache_data, f)

            # Atomic rename
            temp_path.replace(cache_path)
            logger.info("Cache set: key=%s, ttl=%d", key, ttl)

        except portalocker.LockTimeout:
            logger.warning("Cache lock timeout when setting key=%s", key)
        except (OSError, pickle.PickleError) as e:
            logger.error("Failed to write cache for key=%s: %s", key, e)

    def is_expired(self, key: str) -> bool:
        """
        Check if cached data is expired.

        Args:
            key: Cache key

        Returns:
            True if expired or not found
        """
        cache_path = self._get_cache_path(key)

        if not cache_path.exists():
            return True

        try:
            with portalocker.Lock(cache_path, mode="rb", timeout=5) as f:
                data = pickle.load(f)

            return self._is_expired(data)

        except (pickle.PickleError, EOFError, portalocker.LockTimeout):
            return True

    def _is_expired(self, data: Dict[str, Any]) -> bool:
        """Check if cache data is expired based on timestamp."""
        timestamp = data.get("timestamp", 0)
        ttl = data.get("ttl", DEFAULT_TTL)
        return (time.time() - timestamp) > ttl

    def clear(self, key: Optional[str] = None) -> None:
        """
        Clear cache.

        Args:
            key: Specific cache key to clear, or None to clear all
        """
        if key:
            cache_path = self._get_cache_path(key)
            try:
                cache_path.unlink()
                logger.info("Cache cleared: key=%s", key)
            except FileNotFoundError:
                pass
        else:
            # Clear all cache files
            for cache_file in self.cache_dir.glob("*.cache"):
                try:
                    cache_file.unlink()
                except OSError as e:
                    logger.warning("Failed to delete cache file %s: %s", cache_file, e)
            logger.info("All cache cleared")

    def cleanup_expired(self) -> int:
        """
        Remove all expired cache files.

        Returns:
            Number of files removed
        """
        removed = 0
        for cache_file in self.cache_dir.glob("*.cache"):
            try:
                with portalocker.Lock(cache_file, mode="rb", timeout=5) as f:
                    data = pickle.load(f)

                if self._is_expired(data):
                    cache_file.unlink()
                    removed += 1

            except (pickle.PickleError, EOFError, portalocker.LockTimeout):
                # Remove corrupted or locked files
                try:
                    cache_file.unlink()
                    removed += 1
                except OSError:
                    pass

        if removed > 0:
            logger.info("Cleaned up %d expired cache files", removed)

        return removed
