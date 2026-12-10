"""Tests for the persistent session store."""

import json
import time

from server.session_store import SessionStore, hash_password


def _store(tmp_path, **kwargs):
    return SessionStore(path=tmp_path / "sessions.json", **kwargs)


def test_save_stores_hash_instead_of_password(tmp_path):
    store = _store(tmp_path)

    store.save("user@example.com", "secret", "session-1")

    raw = (tmp_path / "sessions.json").read_text(encoding="utf-8")
    assert "secret" not in raw
    assert "session-1" in raw
    data = json.loads(raw)
    record = data["accounts"]["user@example.com"]
    assert record["password_hash"] == hash_password("secret", record["salt"])


def test_save_sets_restrictive_permissions(tmp_path):
    store = _store(tmp_path)
    store.save("user@example.com", "secret", "session-1")

    mode = (tmp_path / "sessions.json").stat().st_mode & 0o777
    assert mode == 0o600


def test_verify_accepts_matching_password_and_rejects_others(tmp_path):
    store = _store(tmp_path)
    store.save("user@example.com", "secret", "session-1")
    record = store.get("user@example.com")

    assert store.verify(record, "secret") is True
    assert store.verify(record, "Secret") is False
    assert store.verify({}, "secret") is False


def test_salt_differs_per_save(tmp_path):
    store = _store(tmp_path)
    store.save("user@example.com", "secret", "session-1")
    first = store.get("user@example.com")
    store.save("user@example.com", "secret", "session-2")
    second = store.get("user@example.com")

    assert first["salt"] != second["salt"]
    assert first["password_hash"] != second["password_hash"]


def test_invalidate_removes_record(tmp_path):
    store = _store(tmp_path)
    store.save("user@example.com", "secret", "session-1")

    store.invalidate("user@example.com")

    assert store.get("user@example.com") is None
    # Invalidating an unknown account must not fail.
    store.invalidate("other@example.com")


def test_is_fresh_uses_max_age(tmp_path):
    store = _store(tmp_path, max_age=60)
    store.save("user@example.com", "secret", "session-1")

    assert store.is_fresh(store.get("user@example.com")) is True
    assert store.is_fresh({"updated_at": time.time() - 3600}) is False


def test_corrupted_store_starts_fresh(tmp_path):
    path = tmp_path / "sessions.json"
    path.write_text("not json", encoding="utf-8")

    store = SessionStore(path=path)
    store.save("user@example.com", "secret", "session-1")

    assert store.get("user@example.com")["session_id"] == "session-1"
