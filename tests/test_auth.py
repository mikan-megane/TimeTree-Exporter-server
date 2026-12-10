"""Tests for authentication API module."""

import pytest

from timetree_exporter.api import auth
from timetree_exporter.api.auth import (
    AuthenticationError,
    InvalidCredentialsError,
    RateLimitAuthenticationError,
    login,
)

SIGNIN_HTML = '<html><meta name="csrf-token" content="TOKEN" /></html>'


class MockPage:
    """Mock response for the sign-in page."""

    status_code = 200
    text = SIGNIN_HTML


class MockResponse:
    """Simple mock response for the sign-in request."""

    def __init__(self, status_code, json_body=None, text="", cookies=None):
        self.status_code = status_code
        self._json_body = json_body
        self.text = text
        self.cookies = cookies or {}

    def json(self):
        if self._json_body is None:
            raise ValueError("No JSON body")
        return self._json_body


class MockSession:
    """Session whose sign-in request returns a fixed response."""

    def __init__(self, response):
        self.headers = {}
        self.cookies = {}
        self._response = response

    def get(self, *args, **kwargs):
        return MockPage()

    def put(self, *args, **kwargs):
        return self._response


@pytest.fixture
def mock_session(monkeypatch):
    """Return a helper that installs a session with the given response."""

    def install(response):
        monkeypatch.setattr(auth.requests, "Session", lambda: MockSession(response))
        return response

    return install


def test_login_invalid_credentials_raises_specific_error(mock_session):
    """Raise a dedicated authentication error for -702."""
    mock_session(
        MockResponse(
            status_code=401,
            json_body={"error": {"code": -702}},
            text='{"error":{"code":-702}}',
        )
    )

    with pytest.raises(InvalidCredentialsError):
        login("user@example.com", "wrong-pass")


def test_login_rate_limited_raises_specific_error(mock_session):
    """Raise a dedicated authentication error for -495."""
    mock_session(
        MockResponse(
            status_code=429,
            json_body={"error": {"code": -495}},
            text='{"error":{"code":-495}}',
        )
    )

    with pytest.raises(RateLimitAuthenticationError):
        login("user@example.com", "password")


def test_login_unknown_error_code_raises_base_error(mock_session):
    """Keep fallback behavior for non-mapped error codes."""
    mock_session(
        MockResponse(
            status_code=401,
            json_body={"error": {"code": -999}},
            text='{"error":{"code":-999}}',
        )
    )

    with pytest.raises(AuthenticationError):
        login("user@example.com", "password")
