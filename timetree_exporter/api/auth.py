"""
This module contains the User class, which is responsible for handling user-related operations.
"""

import logging
import re
import uuid
from typing import Union

import requests

from timetree_exporter.api.const import (
    API_BASEURI,
    API_SIGNIN_PAGE,
    API_USER_AGENT,
    HTML_USER_AGENT,
)

logger = logging.getLogger(__name__)

CSRF_TOKEN_PATTERN = re.compile(r'<meta name="csrf-token" content="([^"]+)"')


def extract_csrf_token(html: str) -> Union[str, None]:
    """
    Extract the Rails CSRF token from the sign-in page.

    TimeTree requires the token (and the session cookie issued by the same
    page) on the sign-in request; without them the API answers
    ``code=-431``/``code=-403``.
    """
    match = CSRF_TOKEN_PATTERN.search(html)
    return match.group(1) if match else None


def _extract_error_code(response: requests.Response) -> Union[int, None]:
    """Extract the API error code from a response body."""
    try:
        body = response.json()
    except ValueError:
        return None

    error = body.get("error")
    return error.get("code") if isinstance(error, dict) else None


def _raise_login_error(response: requests.Response) -> None:
    """Log a failed sign-in and raise the matching error."""
    error_code = _extract_error_code(response)
    logger.error(
        "Login failed: HTTP %s, code=%s, body=%s",
        response.status_code,
        error_code,
        response.text[:300],
    )
    if error_code == -702:
        raise InvalidCredentialsError("Wrong email or password")
    if error_code == -495:
        raise RateLimitAuthenticationError("Rate limited, please try again later")
    raise AuthenticationError(f"Login failed (HTTP {response.status_code}, code={error_code})")


def login(email, password) -> Union[str, None]:
    """
    Log in to the TimeTree app and return the session ID.

    The login mirrors the web client: load the sign-in page to obtain the
    CSRF token and session cookie, then submit the credentials with both.
    """
    session = requests.Session()
    session.headers.update(
        {
            "User-Agent": HTML_USER_AGENT,
            "Accept-Language": "ja",
            "X-Timetreea": API_USER_AGENT,
        }
    )

    page = session.get(API_SIGNIN_PAGE, timeout=10)
    if page.status_code != 200:
        logger.error("Failed to load sign-in page: HTTP %s", page.status_code)
        raise AuthenticationError(f"Failed to load sign-in page (HTTP {page.status_code})")

    csrf_token = extract_csrf_token(page.text)
    if not csrf_token:
        logger.error("CSRF token not found on sign-in page")
        raise AuthenticationError("CSRF token not found on sign-in page")

    payload = {
        "uid": email,
        "password": password,
        "uuid": str(uuid.uuid4()).replace("-", ""),
    }
    headers = {
        "Content-Type": "application/json",
        "X-Timetreea": API_USER_AGENT,
        "X-CSRF-Token": csrf_token,
        "Origin": "https://timetreeapp.com",
        "Referer": API_SIGNIN_PAGE,
    }

    response = session.put(
        f"{API_BASEURI}/auth/email/signin", json=payload, headers=headers, timeout=10
    )

    if response.status_code != 200:
        _raise_login_error(response)

    session_id = session.cookies.get("_session_id")
    if session_id:
        return session_id

    # Native clients receive the session in the response body instead.
    try:
        return response.json().get("session_key")
    except ValueError:
        return None


class AuthenticationError(Exception):
    """
    Exception raised when the user is not authorized to access the resource.
    """


class InvalidCredentialsError(AuthenticationError):
    """Exception raised when the email or password is invalid."""


class RateLimitAuthenticationError(AuthenticationError):
    """Exception raised when login is rate-limited by the API."""
