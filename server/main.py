"""Main FastAPI application for TimeTree Exporter web server."""

import logging
from contextlib import asynccontextmanager
from typing import Set
from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from starlette.routing import Match

from server import __version__
from server.routes import router
from server.cache import CacheManager

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger(__name__)

# Global cache manager
_cache_manager: CacheManager | None = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan manager."""
    global _cache_manager

    # Startup
    logger.info("Starting TimeTree Exporter Web Server v%s", __version__)
    _cache_manager = CacheManager()
    logger.info("Cache manager initialized")

    # Clean up expired cache files on startup
    removed = _cache_manager.cleanup_expired()
    if removed > 0:
        logger.info("Cleaned up %d expired cache files on startup", removed)

    yield

    # Shutdown
    logger.info("Shutting down TimeTree Exporter Web Server")


# Create FastAPI app
app = FastAPI(
    title="TimeTree Exporter",
    description="iCal feed server for TimeTree calendars",
    version=__version__,
    docs_url="/",  # Serve Swagger UI at root
    redoc_url="/redoc",
    lifespan=lifespan,
)

# Add CORS middleware (optional, for development)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # Configure appropriately for production
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def caldav_method_middleware(request: Request, call_next):
    """Handle CalDAV methods by converting them to GET for iCal endpoints."""
    method = request.method
    path = request.url.path

    # Convert CalDAV methods to GET for iCal feed endpoints
    if method in ("PROPFIND", "REPORT", "MKCOL", "DELETE", "MOVE", "HEAD"):
        if path.startswith("/calendar/") and path.endswith(".ics"):
            logger.info("Converting %s to GET for %s", method, path)
            # Create a new request with GET method
            request.scope["method"] = "GET"
        elif path == "/.well-known/caldav":
            # Return 404 for CalDAV discovery (we're not a full CalDAV server)
            return Response(status_code=404)

    response = await call_next(request)
    return response


# Add GZip compression for iCal responses
app.add_middleware(GZipMiddleware, minimum_size=1000)

# Include routes
app.include_router(router, tags=["ical"])


# Health check for container orchestration
@app.get("/health")
async def health():
    """Health check endpoint for container orchestration."""
    return {"status": "healthy"}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "server.main:app",
        host="0.0.0.0",
        port=8080,
        reload=False,
        log_level="info",
    )
