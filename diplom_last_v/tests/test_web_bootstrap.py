import json

import pytest

from app.webapp import product, product_store as store


def test_initial_owner_keeps_login_password_and_never_resets_later_edits(monkeypatch):
    original = product.password_hash("existing-owner-password")
    monkeypatch.setenv("AI_COACH_INITIAL_OWNER", json.dumps({
        "id": 2, "login": "original-owner", "name": "Первый тренер", "password_hash": original,
    }))
    store.initialize()
    with store.connection() as db:
        row = db.execute("SELECT * FROM accounts").fetchone()
        assert row["id"] == 2 and row["password_hash"] == original and row["role"] == "coach"
        changed = product.password_hash("changed-owner-password")
        db.execute("UPDATE accounts SET name='Новое имя', password_hash=%s WHERE id=2", (changed,))
    store.initialize()
    with store.connection() as db:
        assert db.execute("SELECT name, password_hash FROM accounts WHERE id=2").fetchone() == {
            "name": "Новое имя", "password_hash": changed,
        }
        assert db.execute("SELECT count(*) AS n FROM accounts").fetchone()["n"] == 1
        next_id = db.execute("INSERT INTO accounts (login,name,password_hash,role) VALUES ('another','Другой тренер','unused','coach') RETURNING id").fetchone()["id"]
        assert next_id > 2


def test_owner_import_refuses_to_change_nonempty_database(monkeypatch):
    store.initialize()
    with store.connection() as db:
        db.execute("INSERT INTO accounts (login,name,password_hash,role) VALUES ('existing','Другой тренер','unused','coach')")
    monkeypatch.setenv("AI_COACH_INITIAL_OWNER", json.dumps({
        "id": 2, "login": "original-owner", "name": "Первый тренер", "password_hash": product.password_hash("existing-password"),
    }))
    with pytest.raises(RuntimeError, match="пустую базу"):
        store.initialize()
    with store.connection() as db:
        assert [r["login"] for r in db.execute("SELECT login FROM accounts")] == ["existing"]


def test_invalid_bootstrap_never_echoes_private_value(monkeypatch):
    private = "a-private-value-that-must-not-be-in-errors"
    monkeypatch.setenv("AI_COACH_INITIAL_OWNER", private)
    with pytest.raises(RuntimeError) as error:
        store.initialize()
    assert private not in str(error.value)
