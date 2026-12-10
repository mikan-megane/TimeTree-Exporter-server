"""Tests for the authentication dependency."""

import pytest

from server import dependencies
from server.dependencies import (
    _credential_candidates,
    authenticate,
    clear_session_cache,
    decode_url_credentials,
)
from timetree_exporter.api.auth import AuthenticationError


@pytest.fixture(autouse=True)
def _reset_session_cache():
    """Make sure cached sessions do not leak between tests."""
    clear_session_cache()
    yield
    clear_session_cache()


def test_decode_url_credentials_decodes_percent_encoding():
    assert decode_url_credentials("user%40example.com", "p%40ss") == (
        "user@example.com",
        "p@ss",
    )


def test_decode_url_credentials_keeps_plain_values():
    assert decode_url_credentials("user@example.com", "secret") == (
        "user@example.com",
        "secret",
    )


def test_credential_candidates_tries_decoded_email_first():
    candidates = _credential_candidates("user%40example.com", "p%40ss")
    assert candidates == [
        ("user@example.com", "p@ss"),
        ("user%40example.com", "p%40ss"),
    ]


def test_credential_candidates_keeps_raw_password_first():
    """A literal `%XX` in the password must not shadow the real password."""
    candidates = _credential_candidates("user@example.com", "p%40ss")
    assert candidates == [
        ("user@example.com", "p%40ss"),
        ("user@example.com", "p@ss"),
    ]


def test_authenticate_falls_back_to_decoded_credentials(monkeypatch):
    seen = []

    def fake_login(email, password):
        seen.append((email, password))
        if email == "user@example.com":
            return "session-1"
        raise AuthenticationError("Login failed (HTTP 400, code=-403)")

    monkeypatch.setattr(dependencies, "login", fake_login)

    user = authenticate("user%40example.com", "secret")

    assert user.email == "user@example.com"
    assert user.session_id == "session-1"
    assert seen == [("user@example.com", "secret")]


def test_authenticate_reuses_cached_session(monkeypatch):
    calls = []

    def fake_login(email, password):
        calls.append((email, password))
        return "session-1"

    monkeypatch.setattr(dependencies, "login", fake_login)

    first = authenticate("user@example.com", "secret")
    second = authenticate("user@example.com", "secret")

    assert first.session_id == second.session_id == "session-1"
    assert calls == [("user@example.com", "secret")]


def test_authenticate_caches_failures(monkeypatch):
    calls = []

    def fake_login(email, password):
        calls.append((email, password))
        raise AuthenticationError("Login failed (HTTP 400, code=-702)")

    monkeypatch.setattr(dependencies, "login", fake_login)

    with pytest.raises(AuthenticationError):
        authenticate("user@example.com", "wrong")
    with pytest.raises(AuthenticationError):
        authenticate("user@example.com", "wrong")

    assert calls == [("user@example.com", "wrong")]


def test_authenticate_does_not_cache_unrelated_passwords(monkeypatch):
    calls = []

    def fake_login(email, password):
        calls.append((email, password))
        if password == "good":
            return "session-1"
        raise AuthenticationError("Login failed")

    monkeypatch.setattr(dependencies, "login", fake_login)

    with pytest.raises(AuthenticationError):
        authenticate("user@example.com", "bad")

    assert authenticate("user@example.com", "good").session_id == "session-1"
    assert calls == [
        ("user@example.com", "bad"),
        ("user@example.com", "good"),
    ]
