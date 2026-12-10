"""Tests for the authentication dependency."""

import time

import pytest

from server import dependencies
from server.dependencies import (
    _credential_candidates,
    authenticate,
    decode_url_credentials,
    get_session_store,
)
from server.session_store import SessionStore
from timetree_exporter.api.auth import AuthenticationError


@pytest.fixture(autouse=True)
def _isolated_store(tmp_path, monkeypatch):
    """Use a temporary session store and clear the failure cache per test."""
    store = SessionStore(path=tmp_path / "sessions.json")
    monkeypatch.setattr(dependencies, "_session_store", store)
    monkeypatch.setattr(dependencies, "_failed_logins", {})
    yield store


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


def test_authenticate_logs_in_and_stores_session(monkeypatch):
    calls = []

    def fake_login(email, password):
        calls.append((email, password))
        return "session-1"

    monkeypatch.setattr(dependencies, "login", fake_login)

    user = authenticate("user@example.com", "secret")

    assert user.email == "user@example.com"
    assert user.session_id == "session-1"
    assert calls == [("user@example.com", "secret")]

    stored = get_session_store().get("user@example.com")
    assert stored["session_id"] == "session-1"
    assert "secret" not in str(stored)


def test_authenticate_reuses_stored_session(monkeypatch):
    calls = []

    def fake_login(email, password):
        calls.append((email, password))
        return "session-1"

    monkeypatch.setattr(dependencies, "login", fake_login)

    authenticate("user@example.com", "secret")
    second = authenticate("user@example.com", "secret")

    assert second.session_id == "session-1"
    # Only one sign-in: the second call must not hit the TimeTree API.
    assert calls == [("user@example.com", "secret")]


def test_authenticate_logs_in_again_when_password_changes(monkeypatch):
    calls = []

    def fake_login(email, password):
        calls.append((email, password))
        return f"session-{password}"

    monkeypatch.setattr(dependencies, "login", fake_login)

    authenticate("user@example.com", "old")
    user = authenticate("user@example.com", "new")

    assert user.session_id == "session-new"
    assert calls == [
        ("user@example.com", "old"),
        ("user@example.com", "new"),
    ]
    assert get_session_store().get("user@example.com")["session_id"] == "session-new"


def test_authenticate_refreshes_stale_session(monkeypatch, tmp_path):
    calls = []

    def fake_login(email, password):
        calls.append((email, password))
        return f"session-{len(calls)}"

    monkeypatch.setattr(dependencies, "login", fake_login)
    store = get_session_store()
    store.max_age = 0

    authenticate("user@example.com", "secret")
    time.sleep(0.01)
    user = authenticate("user@example.com", "secret")

    assert user.session_id == "session-2"
    assert len(calls) == 2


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


class _FakeResponse:
    def __init__(self, status_code):
        self.status_code = status_code


def test_call_with_session_keeps_session_on_other_errors(monkeypatch, _isolated_store):
    """Errors that are not session failures must not trigger a new sign-in."""
    from requests.exceptions import HTTPError

    from server import routes
    from server.models import UserContext

    calls = []
    monkeypatch.setattr(
        dependencies, "login", lambda email, password: calls.append(email) or "fresh"
    )

    def operation(api):
        raise HTTPError("server error", response=_FakeResponse(500))

    user = UserContext(email="user@example.com", session_id="stale", password="secret")

    with pytest.raises(HTTPError):
        routes._call_with_session(user, operation)

    assert calls == []
    assert user.session_id == "stale"


def test_call_with_session_renews_expired_session(monkeypatch, _isolated_store):
    """An expired session is dropped and the account signs in again."""
    from requests.exceptions import HTTPError

    from server import routes
    from server.models import UserContext

    _isolated_store.save("user@example.com", "secret", "stale")
    monkeypatch.setattr(dependencies, "login", lambda email, password: "fresh")

    seen = []

    def operation(api):
        seen.append(api.session.cookies.get("_session_id"))
        if len(seen) == 1:
            raise HTTPError("expired", response=_FakeResponse(403))
        return "ok"

    user = UserContext(email="user@example.com", session_id="stale", password="secret")

    assert routes._call_with_session(user, operation) == "ok"
    assert seen == ["stale", "fresh"]
    assert user.session_id == "fresh"
    assert _isolated_store.get("user@example.com")["session_id"] == "fresh"


class _FakeResponse:
    def __init__(self, status_code):
        self.status_code = status_code
