import re
import sqlite3
import time
from pathlib import Path

from app.webapp.migrate_legacy import migrate

from fastapi.testclient import TestClient

from app.webapp import product
from app.webapp import product_store as store


def test_original_team_sessions_and_invitations_survive_multi_coach_migration(tmp_path, monkeypatch):
    database = tmp_path / "old-version.db"
    legacy_schema = (Path(__file__).parent/"fixtures/legacy_web.sql").read_text().replace("    coach_account_id INTEGER REFERENCES accounts(id),\n", "")
    legacy_schema = re.sub(r"^    (training_context|coach_method|sessions_per_week|session_minutes) .+\n", "", legacy_schema, flags=re.M)
    legacy_schema += "CREATE UNIQUE INDEX one_coach ON accounts(role) WHERE role = 'coach';"
    with sqlite3.connect(database) as db:
        db.executescript(legacy_schema)
        db.execute(
            "INSERT INTO accounts (id, login, password_hash, name, role) VALUES (1, ?, ?, ?, 'coach')",
            ("original", product.password_hash("original-coach-passphrase"), "Первый тренер"),
        )
        db.execute("INSERT INTO athletes (id, name, sport, goal) VALUES (7, 'Существующий', 'Бег', 'Старт')")
        db.execute(
            "INSERT INTO accounts (id, login, password_hash, name, role, athlete_id) VALUES (9, ?, ?, ?, 'athlete', 7)",
            ("original-athlete", product.password_hash("original-athlete-passphrase"), "Существующий"),
        )
        db.execute(
            "INSERT INTO athletes (id, name, sport, goal, invite_hash, invite_expires) VALUES (8, ?, ?, ?, ?, ?)",
            ("Ожидающий", "Бег", "Подготовка", product.digest("legacy-invitation-code"), int(time.time()) + 3000),
        )
        db.execute(
            "INSERT INTO access_sessions VALUES (?, 1, ?)",
            (product.digest("legacy-session-token"), int(time.time()) + 3000),
        )
        db.execute(
            "INSERT INTO workouts (id, athlete_id, date, title, minutes) VALUES (11, 7, ?, 'Старое занятие', 30)",
            (store.today().isoformat(),),
        )
        db.execute(
            """INSERT INTO workout_logs (id, athlete_id, workout_id, date, title, status, rpe, notes)
               VALUES (21, 7, 11, ?, 'Старое занятие', 'Выполнено', 4, 'Старая заметка')""",
            (store.today().isoformat(),),
        )

    assert migrate(database)["status"] == "imported"
    assert migrate(database)["status"] == "already_imported"
    with TestClient(product.app, base_url="http://localhost") as client:
        client.cookies.set(product.COOKIE, "legacy-session-token")
        assert "Существующий" in client.get("/").text
        assert "Старая заметка" in client.get("/athletes/7?tab=journal").text
        assert client.get("/athletes/8").status_code == 200
        with TestClient(product.app, base_url="http://localhost") as second:
            page = second.get("/register")
            token = re.search(r'name="csrf" value="([^"]+)"', page.text).group(1)
            registered = second.post("/register", data={
                "csrf": token, "name": "Новый тренер", "login": "new-coach", "password": "new-coach-passphrase",
            })
            assert registered.status_code == 200 and "Существующий" not in registered.text
            assert second.get("/athletes/7").status_code == 404
        with TestClient(product.app, base_url="http://localhost") as invited:
            page = invited.get("/activate")
            token = re.search(r'name="csrf" value="([^"]+)"', page.text).group(1)
            activated = invited.post("/activate", data={
                "csrf": token, "name": "Ожидающий спортсмен", "code": "legacy-invitation-code",
                "login": "invited", "password": "invited-athlete-passphrase",
            })
            assert activated.status_code == 200 and activated.url.path == "/athletes/8"
        store.initialize()
        assert client.get("/athletes/7").status_code == 200
    with store.connection() as db:
        assert [(row["id"],row["coach_account_id"]) for row in db.execute("SELECT id, coach_account_id FROM athletes ORDER BY id")] == [(7, 1), (8, 1)]
        assert db.execute("SELECT COUNT(*) AS count FROM legacy_imports").fetchone()["count"] == 1
        athlete = db.execute("SELECT * FROM athletes WHERE id = 7").fetchone()
        assert athlete["coach_method"] == athlete["training_context"] == ""
        assert athlete["sessions_per_week"] == 3 and athlete["session_minutes"] == 45


def test_import_refuses_to_overwrite_a_nonempty_postgres_database(tmp_path):
    import pytest
    source=tmp_path/'legacy.db'
    with sqlite3.connect(source) as old:
        old.executescript((Path(__file__).parent/'fixtures/legacy_web.sql').read_text())
    store.initialize()
    with store.connection() as db,store.write(db):
        db.execute("INSERT INTO accounts (name,login,password_hash,role) VALUES ('Существующий','existing','hash','coach')")
    with pytest.raises(ValueError,match='содержит данные'):
        migrate(source)
    with store.connection() as db:
        assert db.execute('SELECT name FROM accounts').fetchone()['name']=='Существующий'
        assert db.execute('SELECT COUNT(*) AS count FROM legacy_imports').fetchone()['count']==0


def test_invalid_source_rolls_back_every_imported_table(tmp_path):
    import pytest,psycopg
    source=tmp_path/'invalid.db'
    with sqlite3.connect(source) as old:
        old.executescript((Path(__file__).parent/'fixtures/legacy_web.sql').read_text())
        old.execute("INSERT INTO accounts (id,name,login,password_hash,role) VALUES (1,'Тренер','coach','hash','coach')")
        old.execute("INSERT INTO athletes (id,coach_account_id,name,sport,goal) VALUES (1,1,'Пример','Бег','Форма')")
        old.execute('PRAGMA ignore_check_constraints=ON')
        old.execute("INSERT INTO workouts (athlete_id,date,title,minutes) VALUES (1,'2026-11-20','Некорректная',0)")
    with pytest.raises(psycopg.errors.CheckViolation):
        migrate(source)
    with store.connection() as db:
        for table in ('accounts','athletes','workouts','legacy_imports'):
            assert db.execute(f'SELECT COUNT(*) AS count FROM {table}').fetchone()['count']==0
