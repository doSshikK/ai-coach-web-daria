import json
from datetime import date

import pytest

from app.webapp import product, product_store as store, sample_team


@pytest.fixture
def config(monkeypatch):
    monkeypatch.delenv(sample_team.SETTING, raising=False)
    store.initialize()
    with store.connection() as db:
        db.execute("""INSERT INTO accounts (id,login,name,password_hash,role,coach_method)
            VALUES (2,'owner-test','Наш тренер','original','coach','Сохранённая методика')""")
        db.execute("SELECT setval(pg_get_serial_sequence('accounts','id'),2,true)")
        db.execute("INSERT INTO accounts (login,name,password_hash,role) VALUES ('other-coach','Другой тренер','original','coach')")
    people = json.loads(sample_team.FIXTURE.read_text())["people"]
    hashed = product.password_hash("fictional-athlete-password")
    value = dict(dataset_id=sample_team.DATASET, coach_id=2, coach_login="owner-test",
                 base_date="2026-12-17", accounts={p["key"]: dict(login="test-" + p["key"], password_hash=hashed)
                                                for p in people})
    monkeypatch.setenv(sample_team.SETTING, json.dumps(value))
    return value


def test_complete_team_is_coherent_and_restart_never_resets_edits(config):
    store.initialize()
    with store.connection() as db:
        assert db.execute("SELECT count(*) AS n FROM athletes").fetchone()["n"] == 10
        assert db.execute("SELECT count(*) AS n FROM workouts").fetchone()["n"] == 70
        assert db.execute("SELECT count(*) AS n FROM workout_logs").fetchone()["n"] == 54
        assert db.execute("SELECT count(*) AS n FROM checkins").fetchone()["n"] == 140
        assert db.execute("SELECT count(*) AS n FROM analyses").fetchone()["n"] == 0
        assert db.execute("SELECT count(*) AS n FROM accounts WHERE role='athlete'").fetchone()["n"] == 10
        assert db.execute("SELECT count(*) AS n FROM athletes WHERE coach_account_id<>2").fetchone()["n"] == 0
        assert db.execute("SELECT password_hash,coach_method FROM accounts WHERE id=2").fetchone() == {
            "password_hash": "original", "coach_method": "Сохранённая методика"}
        assert db.execute("SELECT count(*) AS n FROM workout_logs WHERE status='Пропущено' AND rpe IS NULL").fetchone()["n"] == 1
        for athlete in db.execute("SELECT * FROM athletes").fetchall():
            snapshot = store.snapshot(db, athlete, date(2026, 12, 17))
            assert len(snapshot["wellbeing_log"]) == 7
            assert len(snapshot["training_log"]) == athlete["sessions_per_week"]
            assert "Сохранённая методика" in snapshot["coach_method"]
            assert bool(snapshot["current_plan"]) == (athlete["name"].split()[0] in {
                "Петров", "Соколова", "Морозов", "Кузнецова", "Волков", "Орлов"})
            if athlete["name"].startswith(("Смирнов", "Захарова")):
                assert not snapshot["current_plan"]
                assert any(c["pain"] or c["fatigue"] >= 8 for c in snapshot["wellbeing_log"])
        db.execute("UPDATE athletes SET goal='Исправленная тренером цель' WHERE name LIKE 'Дмитриева%'")
        db.execute("UPDATE accounts SET password_hash='changed' WHERE login='test-maria'")
    store.initialize()
    with store.connection() as db:
        assert db.execute("SELECT count(*) AS n FROM athletes").fetchone()["n"] == 10
        assert db.execute("SELECT goal FROM athletes WHERE name LIKE 'Дмитриева%'").fetchone()["goal"] == "Исправленная тренером цель"
        assert db.execute("SELECT password_hash FROM accounts WHERE login='test-maria'").fetchone()["password_hash"] == "changed"


def test_invalid_last_account_cannot_partially_import_or_leak_config(config, monkeypatch):
    config["accounts"]["olga"]["password_hash"] = "private-invalid-value"
    monkeypatch.setenv(sample_team.SETTING, json.dumps(config))
    with pytest.raises(RuntimeError) as error:
        store.initialize()
    assert "private-invalid-value" not in str(error.value)
    with store.connection() as db:
        assert db.execute("SELECT count(*) AS n FROM athletes").fetchone()["n"] == 0


@pytest.mark.parametrize("mode", ["wrong-owner", "taken-login"])
def test_import_refuses_wrong_owner_or_existing_login(config, monkeypatch, mode):
    if mode == "wrong-owner":
        config["coach_login"] = "someone-else"
        monkeypatch.setenv(sample_team.SETTING, json.dumps(config))
    else:
        with store.connection() as db:
            db.execute("INSERT INTO accounts (login,name,password_hash,role) VALUES ('test-olga','Существующий тренер','keep-me','coach')")
    with pytest.raises(RuntimeError):
        store.initialize()
    with store.connection() as db:
        assert db.execute("SELECT count(*) AS n FROM athletes").fetchone()["n"] == 0
        if mode == "taken-login":
            assert db.execute("SELECT password_hash FROM accounts WHERE login='test-olga'").fetchone()["password_hash"] == "keep-me"


def test_program_upgrade_keeps_user_edits_history_accounts_and_method(config,monkeypatch):
    from app.webapp import sample_program_upgrade
    monkeypatch.setattr(store, 'today', lambda: date(2026, 12, 17))
    store.initialize()
    with store.connection() as db:
        db.execute("UPDATE athletes SET goal='Моя отредактированная цель' WHERE name LIKE 'Дмитриева%'")
        db.execute("UPDATE workouts SET instructions='Своя программа тренера' WHERE id=(SELECT min(w.id) FROM workouts w JOIN athletes a ON a.id=w.athlete_id WHERE a.name LIKE 'Петров%' AND w.date>'2026-12-17')")
    monkeypatch.setenv(sample_program_upgrade.SETTING,json.dumps(dict(coach_id=2,coach_login='owner-test',base_date='2026-12-17')))
    store.initialize()
    with store.connection() as db:
        assert db.execute("SELECT count(*) AS n FROM athletes WHERE training_profile<>'{}'").fetchone()['n']==9
        assert db.execute("SELECT goal FROM athletes WHERE name LIKE 'Дмитриева%'").fetchone()['goal']=='Моя отредактированная цель'
        assert db.execute("SELECT count(*) AS n FROM workouts WHERE prescription<>'{}'").fetchone()['n']==15
        assert db.execute("SELECT count(*) AS n FROM workouts WHERE instructions='Своя программа тренера'").fetchone()['n']==1
        for table,count in [('athletes',10),('workouts',70),('workout_logs',54),('checkins',140)]:
            assert db.execute(f'SELECT count(*) AS n FROM {table}').fetchone()['n']==count
        assert db.execute('SELECT coach_method FROM accounts WHERE id=2').fetchone()['coach_method']=='Сохранённая методика'
        db.execute("UPDATE athletes SET goal='Ещё одно изменение' WHERE name LIKE 'Соколова%'")
    store.initialize()
    with store.connection() as db:
        assert db.execute("SELECT goal FROM athletes WHERE name LIKE 'Соколова%'").fetchone()['goal']=='Ещё одно изменение'
