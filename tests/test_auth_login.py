"""Tests for the TimeTree sign-in flow."""

import pytest

from timetree_exporter.api import auth
from timetree_exporter.api.auth import (
    AuthenticationError,
    InvalidCredentialsError,
    RateLimitAuthenticationError,
    login,
)

SIGNIN_HTML = (
    '<html><head><meta name="csrf-param" content="authenticity_token" />'
    '<meta name="csrf-token" content="TOKEN123" /></head></html>'
)


class FakeResponse:
    """Minimal stand-in for requests.Response."""

    def __init__(self, status_code=200, text="", json_body=None):
        self.status_code = status_code
        self.text = text
        self._json_body = json_body

    def json(self):
        if self._json_body is None:
            raise ValueError("no json")
        return self._json_body


class FakeSession:
    """Minimal stand-in for requests.Session."""

    def __init__(self, page, signin_response, cookie="session-cookie"):
        self.headers = {}
        self.cookies = {}
        self._page = page
        self._signin_response = signin_response
        self._cookie = cookie
        self.put_url = None
        self.put_json = None
        self.put_headers = None
        self.get_calls = 0

    def get(self, url, timeout=None):
        self.get_calls += 1
        if self._cookie:
            self.cookies["_session_id"] = self._cookie
        return self._page

    def put(self, url, json=None, headers=None, timeout=None):
        self.put_url = url
        self.put_json = json
        self.put_headers = headers
        return self._signin_response


@pytest.fixture
def fake_session(monkeypatch):
    """Install a FakeSession factory and return a helper to configure it."""

    created = {}

    def install(page=None, signin_response=None, cookie="session-cookie"):
        session = FakeSession(
            page or FakeResponse(text=SIGNIN_HTML),
            signin_response or FakeResponse(json_body={"session_key": "key-from-body"}),
            cookie=cookie,
        )
        created["session"] = session
        monkeypatch.setattr(auth.requests, "Session", lambda: session)
        return session

    return install


def test_login_sends_csrf_token(fake_session):
    session = fake_session()

    assert login("user@example.com", "secret") == "session-cookie"

    assert session.put_url == "https://timetreeapp.com/api/v1/auth/email/signin"
    assert session.put_headers["X-CSRF-Token"] == "TOKEN123"
    assert session.put_json["uid"] == "user@example.com"
    assert session.put_json["password"] == "secret"
    assert session.get_calls == 1


def test_login_requires_csrf_token(fake_session):
    fake_session(page=FakeResponse(text="<html></html>"))

    with pytest.raises(AuthenticationError):
        login("user@example.com", "secret")


def test_login_raises_invalid_credentials(fake_session):
    fake_session(
        signin_response=FakeResponse(
            status_code=400, text='{"error":{"code":-702}}', json_body={"error": {"code": -702}}
        )
    )

    with pytest.raises(InvalidCredentialsError):
        login("user@example.com", "wrong")


def test_login_raises_rate_limit(fake_session):
    fake_session(
        signin_response=FakeResponse(
            status_code=400, text='{"error":{"code":-495}}', json_body={"error": {"code": -495}}
        )
    )

    with pytest.raises(RateLimitAuthenticationError):
        login("user@example.com", "secret")


def test_login_falls_back_to_session_key(fake_session):
    fake_session(
        cookie=None,
        signin_response=FakeResponse(json_body={"session_key": "key-from-body"}),
    )

    assert login("user@example.com", "secret") == "key-from-body"
