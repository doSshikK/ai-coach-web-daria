import csv
from datetime import timedelta
import hashlib
import io
import re
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient
import pytest

from app.core import coach_agent
from app.core.coach_agent import Assessment, Observation, Adjustment, Session, WeekPlan, Block
from program_fixtures import PROFILE, Assessment, Adjustment, Session, WeekPlan
from app.webapp import product
from app.webapp import product_store as store


class BrowserClient(TestClient):
    def post(self, url, *, data=None, **kwargs):
        if not self.cookies.get(product.CSRF_COOKIE):
            self.get("/login")
        token = self.cookies.get(product.CSRF_COOKIE)
        return super().post(url, data={"csrf": token, **(data or {})}, **kwargs)


def test_login_assets_use_current_content_versions(tmp_path, monkeypatch):
    with TestClient(product.app, base_url="http://localhost") as client:
        page = client.get("/login")
        assert page.headers["cache-control"] == "no-store"
        for filename in ("product.css", "product.js", "theme.css", "theme.js"):
            resource = re.search(rf'/static/{re.escape(filename)}\?v=([a-f0-9]+)', page.text)
            assert resource is not None
            response = client.get(resource.group(0), headers={"If-None-Match": '"old-version"'})
            assert response.status_code == 200
            assert resource.group(1) == hashlib.sha256(response.content).hexdigest()[:12]
            assert response.headers["cache-control"] == "no-cache"
            if filename == "product.css":
                assert b".auth-roles" in response.content and b".auth-actions" in response.content


@pytest.fixture
def signed_in(tmp_path, monkeypatch):
    with (
        BrowserClient(product.app, base_url="http://localhost") as coach,
        BrowserClient(product.app, base_url="http://localhost") as athlete,
    ):
        assert "Больше внимания" in coach.get("/").text
        setup = coach.post("/register", data={
            "name": "Тестовый тренер", "login": "coach-test", "password": "test-coach-passphrase",
        })
        assert setup.status_code == 200 and "Спортсмены" in setup.text
        assert "HttpOnly" in setup.history[0].headers["set-cookie"]
        created = coach.post("/athletes", data={
            **PROFILE,
            "name": "Тестовый спортсмен", "sport": "Бег", "goal": "Подготовка к 10 км",
            "training_context": "Взрослый бегун, полгода тренировок, ограничений нет.",
            "coach_method": "Чередовать бег и восстановление. Без повышения длительности.",
        })
        assert created.status_code == 200, created.text
        profile = created.url.path
        invitation = coach.post(f"{profile}/invite")
        code = re.search(r'id="invite-code" readonly value="([^"]+)"', invitation.text).group(1)
        credentials = {"name": "Тестовый спортсмен", "code": code, "login": "athlete-test", "password": "test-athlete-passphrase"}
        activated = athlete.post("/activate", data=credentials)
        assert activated.status_code == 200 and "Кабинет спортсмена" in activated.text
        assert coach.post("/activate", data=credentials).status_code == 400

        today = store.today()
        response = coach.post(f"{profile}/workouts", data={
            "day": (today + timedelta(days=1)).isoformat(), "title": "Интервалы",
            "minutes": 40, "recovery_title": "Лёгкая ходьба", "recovery_minutes": 20,
            "recovery_instructions": "Спокойный темп",
        })
        assert response.status_code == 200 and "Интервалы" in response.text
        response = athlete.post(f"{profile}/journal", data={
            "day": today.isoformat(), "title": "Лёгкий бег", "status": "Выполнено",
            "rpe": 5, "notes": "Устали ноги после тренировки",
        })
        assert response.status_code == 200 and "Тренировка записана" in response.text
        assert athlete.post(f"{profile}/checkins", data={
            "day": today.isoformat(), "fatigue": 5, "sleep_quality": 6,
        }).status_code == 200
        yield coach, athlete, profile, today


def test_coach_approval_is_the_only_way_to_replace_a_workout(signed_in, monkeypatch):
    coach, athlete, profile, today = signed_in
    model = AsyncMock(return_value=Assessment(
        summary="По заметкам стоит сократить ближайшее занятие.", needs_review=False, questions=[],
        signals=[Observation(observation="После бега отмечена усталость ног.", dates=[today])],
        adjustments=[Adjustment(session_id=1, title="Лёгкая ходьба",
                                blocks=[Block(title="Ходьба", minutes=n, description="Спокойный темп") for n in (5, 10, 5)],
                                reason="В журнале отмечена усталость.")],
    ))
    monkeypatch.setattr(coach_agent, "request_draft", model)

    draft = coach.post(f"{profile}/analysis")
    assert draft.status_code == 200 and "Утвердить замену" in draft.text and "Лёгкая ходьба" in draft.text
    assert "Сводка по спортсмену" in draft.text
    initial_plan = athlete.get(f"{profile}?tab=plan").text
    assert "Интервалы" in initial_plan and "Лёгкая ходьба" not in initial_plan
    review = f"{profile}/analyses/1/review"
    assert athlete.post(review, data={"review": "approved"}).status_code == 403

    assert athlete.post(f"{profile}/checkins", data={
        "day": today.isoformat(), "fatigue": 6, "sleep_quality": 6,
    }).status_code == 200
    assert coach.post(review, data={"review": "approved"}).status_code == 409
    assert "Утвердить замену" not in coach.get(f"{profile}?tab=analysis").text

    assert coach.post(f"{profile}/analysis").status_code == 200
    approved = coach.post(f"{profile}/analyses/2/review", data={"review": "approved"})
    assert approved.status_code == 200 and "Утверждено" in approved.text
    plan = athlete.get(f"{profile}?tab=plan").text
    assert "Лёгкая ходьба" in plan and "Спокойная ходьба" in plan and "Интервалы" not in plan
    assert coach.post(f"{profile}/analyses/2/review", data={"review": "approved"}).status_code == 200
    assert model.await_count == 2


def test_access_boundaries_and_safety_handoff(signed_in, monkeypatch):
    coach, athlete, profile, today = signed_in
    model = AsyncMock()
    monkeypatch.setattr(coach_agent, "request_draft", model)
    coach.post("/athletes", data={"name": "Другой спортсмен", "sport": "Бег", "goal": "Подготовка"})
    assert athlete.get("/athletes/2?tab=journal").status_code == 404
    assert athlete.get(f"{profile}?tab=analysis").status_code == 403
    assert coach.post(f"{profile}/checkins", data={
        "day": today.isoformat(), "fatigue": 5, "sleep_quality": 6,
    }).status_code == 403

    assert athlete.post(f"{profile}/checkins", data={
        "day": today.isoformat(), "fatigue": 6, "sleep_quality": 6, "has_pain": "true",
    }).status_code == 200
    result = coach.post(f"{profile}/analysis")
    assert result.status_code == 200 and "Проверка тренером" in result.text
    assert "В опросе отмечена боль" in result.text and "Утвердить замену" not in result.text
    assert coach.post(f"{profile}/analyses/1/review", data={"review": "approved"}).status_code == 409
    assert coach.post(f"{profile}/analyses/1/review", data={"review": "acknowledged"}).status_code == 200
    model.assert_not_awaited()
    assert coach.post("/logout", data={"csrf": "invalid"}).status_code == 403
    assert "Спортсмены" in coach.get("/").text
    assert coach.post("/logout", data={"confirm": "yes"}).url.path == "/"
    assert coach.get(profile, follow_redirects=False).status_code == 303
    login = coach.post("/login", data={"login": "coach-test", "password": "test-coach-passphrase"})
    assert "Тестовый спортсмен" in login.text


def test_calendar_prefills_log_and_counts_completed_workouts(signed_in):
    coach, athlete, profile, today = signed_in
    coach.post(f"{profile}/workouts", data={
        "day": today.isoformat(), "title": "Занятие на сегодня", "minutes": 25,
    })
    calendar = athlete.get(f"{profile}?tab=calendar")
    assert "Занятие на сегодня" in calendar.text
    assert f'datetime="{today}" aria-current="date"' in calendar.text
    assert "planned=2#log-workout" in calendar.text
    journal_form = athlete.get(f"{profile}?tab=journal&planned=2")
    assert re.search(r'<option value="2"\s+selected>', journal_form.text)
    recorded = athlete.post(f"{profile}/journal", data={
        "day": today.isoformat(), "workout_id": 2, "status": "Выполнено", "rpe": 4,
    })
    assert recorded.status_code == 200
    assert 'aria-labelledby="progress-heading"' in athlete.get(profile).text
    assert 'value="1" aria-labelledby="progress-heading"' in athlete.get(profile).text
    assert "planned=2#log-workout" not in athlete.get(f"{profile}?tab=calendar").text
    assert "Занятие на сегодня" not in athlete.get(f"{profile}?tab=calendar&week=1").text


def test_journal_csv_scopes_rows_and_keeps_spreadsheet_text(signed_in):
    coach, athlete, profile, today = signed_in
    athlete.post(f"{profile}/journal", data={
        "day": today.isoformat(), "title": "Силовая", "status": "Выполнено",
        "rpe": 7, "notes": "=1+1\nМногословная заметка",
    })
    coach.post("/athletes", data={"name": "Другой спортсмен", "sport": "Ходьба", "goal": "Форма"})
    assert athlete.get("/athletes/2/journal.csv").status_code == 404
    download = athlete.get(f"{profile}/journal.csv")
    assert download.status_code == 200
    assert download.headers["content-disposition"] == 'attachment; filename="ai-coach-journal-1.csv"'
    rows = list(csv.DictReader(io.StringIO(download.content.decode("utf-8-sig")), delimiter=";"))
    assert any(row["Заметки"] == "'=1+1\nМногословная заметка" for row in rows)
    assert any(row["Тип"] == "Самочувствие" and row["Усталость"] == "5" for row in rows)


def test_new_coaches_register_and_only_access_their_own_team(signed_in, monkeypatch):
    coach, athlete, profile, today = signed_in
    model = AsyncMock()
    monkeypatch.setattr(coach_agent, "request_draft", model)
    with BrowserClient(product.app, base_url="http://localhost") as other:
        duplicate = other.post("/register", data={
            "name": "Другой тренер", "login": "COACH-TEST", "password": "another-coach-passphrase",
        })
        assert duplicate.status_code == 409 and "логин уже занят" in duplicate.text
        assert not other.cookies.get(product.COOKIE)
        registration = other.post("/register", data={
            "name": "Другой тренер", "login": "another-coach", "password": "another-coach-passphrase",
        })
        assert registration.status_code == 200 and "Кабинет тренера создан" in registration.text
        assert "Тестовый спортсмен" not in registration.text

        for tab in ("overview", "calendar", "plan", "journal", "analysis"):
            assert other.get(f"{profile}?tab={tab}").status_code == 404
        assert other.get(f"{profile}/journal.csv").status_code == 404
        for route, data in (
            ("/profile", {"name": "Изменён спортсмен", "sport": "Бег", "goal": "Другая цель"}),
            ("/invite", {}),
            ("/workouts", {"day": today.isoformat(), "title": "Чужая правка", "minutes": 30}),
            ("/workouts/1", {"day": today.isoformat(), "title": "Чужая правка", "minutes": 30}),
            ("/workouts/1/delete", {}),
            ("/analysis", {}),
            ("/analyses/1/review", {"review": "approved"}),
        ):
            assert other.post(profile + route, data=data).status_code == 404, route
        model.assert_not_awaited()
        own = other.post("/athletes", data={"name": "Своя команда", "sport": "Плавание", "goal": "Техника"})
        assert own.status_code == 200 and "Своя команда" in own.text
        assert coach.get(own.url.path).status_code == 404
        assert athlete.get(own.url.path).status_code == 404
        assert "Своя команда" not in coach.get("/").text
        assert "Тестовый спортсмен" in coach.get(profile).text


def test_role_selection_and_invite_retry(signed_in):
    coach, athlete, profile, today = signed_in
    athlete.post("/logout", data={"confirm": "yes"})
    coach_login = athlete.get("/login?role=coach")
    assert 'aria-label="Выбор роли"' in coach_login.text
    assert "Зарегистрироваться тренером" in coach_login.text
    athlete_login = athlete.get("/login?role=athlete")
    assert "Активировать по коду тренера" in athlete_login.text
    wrong_role = athlete.post("/login", data={
        "role": "coach", "login": "athlete-test", "password": "test-athlete-passphrase",
    })
    assert wrong_role.status_code == 401 and 'name="role" value="coach"' in wrong_role.text
    assert not athlete.cookies.get(product.COOKIE)
    correct = athlete.post("/login", data={
        "role": "athlete", "login": "athlete-test", "password": "test-athlete-passphrase",
    })
    assert correct.status_code == 200 and "Кабинет спортсмена" in correct.text

    created = coach.post("/athletes", data={"name": "Новый спортсмен", "sport": "Бег", "goal": "Форма"})
    invitation = coach.post(f"{created.url.path}/invite")
    code = re.search(r'id="invite-code" readonly value="([^"]+)"', invitation.text).group(1)
    with BrowserClient(product.app, base_url="http://localhost") as newcomer:
        taken = newcomer.post("/activate", data={
            "name": "Новый спортсмен", "code": code, "login": "coach-test", "password": "new-athlete-passphrase",
        })
        assert taken.status_code == 409
        assert 'aria-label="Аккаунт спортсмена"' in taken.text
        accepted = newcomer.post("/activate", data={
            "name": "Новый спортсмен", "code": code, "login": "new-athlete", "password": "new-athlete-passphrase",
        })
        assert accepted.status_code == 200 and "Новый спортсмен" in accepted.text
        assert accepted.url.path == created.url.path
        assert newcomer.get(profile).status_code == 404


def test_generated_week_requires_review_and_is_applied_once(signed_in, monkeypatch):
    coach, athlete, profile, today = signed_in
    assert coach.post(f"{profile}/workouts/1/delete").status_code == 200
    model = AsyncMock(return_value=WeekPlan(
        summary="Три лёгких занятия с днями отдыха.", needs_review=False, questions=[],
        signals=[Observation(observation="В журнале отмечена усталость после бега.", dates=[today])],
        sessions=[Session(day_offset=day, title=f"Бег с ходьбой {day}",
                          blocks=[Block(title="Разминка", minutes=5, description="Ходьба"),
                                  Block(title="Основная часть", minutes=15, description="Бег с ходьбой"),
                                  Block(title="Завершение", minutes=5, description="Ходьба")],
                          reason="Доступное время и восстановление по методике тренера.") for day in (1, 3, 5)],
    ))
    monkeypatch.setattr(coach_agent, "request_draft", model)
    draft = coach.post(f"{profile}/analysis", data={"mode": "plan"})
    assert draft.status_code == 200 and "Утвердить неделю" in draft.text
    assert "Бег с ходьбой 1" in draft.text and "Разминка · около 3 мин" in draft.text
    assert "Марш с подъёмом коленей" in draft.text
    assert "Бег с ходьбой" not in athlete.get(f"{profile}?tab=plan").text
    assert athlete.post(f"{profile}/analysis", data={"mode": "plan"}).status_code == 403
    assert athlete.post(f"{profile}/analyses/1/review", data={"review": "approved"}).status_code == 403
    assert coach.post(f"{profile}/analyses/1/review", data={"review": "approved"}).status_code == 200
    assert coach.post(f"{profile}/analyses/1/review", data={"review": "approved"}).status_code == 200
    with store.connection() as db:
        sessions = db.execute("SELECT date, title, minutes FROM workouts WHERE athlete_id = 1 ORDER BY date").fetchall()
        assert len(sessions) == 3 and all(35 <= row["minutes"] <= 45 for row in sessions)
    plan = athlete.get(f"{profile}?tab=plan").text
    assert "Бег с ходьбой 1" in plan and "Основная часть" in plan
    again = coach.post(f"{profile}/analysis", data={"mode": "plan"})
    assert "План на неделю уже существует" in again.text
    assert model.await_count == 1  # The fitter extends the structured draft before publication.


def test_profile_change_invalidates_draft_and_model_failure_preserves_plan(signed_in, monkeypatch):
    coach, athlete, profile, today = signed_in
    model = AsyncMock(return_value=Assessment(
        summary="Сохранить занятия.", needs_review=False, questions=[], adjustments=[],
        signals=[Observation(observation="Есть запись о тренировке.", dates=[today])],
    ))
    monkeypatch.setattr(coach_agent, "request_draft", model)
    assert coach.post(f"{profile}/analysis").status_code == 200
    updated = coach.post(f"{profile}/profile", data={
        "name": "Тестовый спортсмен", "sport": "Бег", "goal": "Новая цель",
        "training_context": "Опытный бегун без ограничений.", "coach_method": "Только ходьба.",
        "session_minutes": 20, "sessions_per_week": 2,
    })
    assert updated.status_code == 200 and "Только ходьба" in updated.text
    assert coach.post(f"{profile}/analyses/1/review", data={"review": "approved"}).status_code == 409
    model.side_effect = ValueError("Invalid model JSON")
    failed = coach.post(f"{profile}/analysis", data={"request_notes": "Сохранить знакомые упражнения"})
    assert failed.status_code == 503 and "Не удалось получить анализ" in failed.text
    assert "Сводка по спортсмену" in failed.text and "Среднее усилие (RPE)" in failed.text
    assert "Сохранить знакомые упражнения</textarea>" in failed.text
    assert "Invalid model JSON" not in failed.text and ">Запустить анализ</button>" in failed.text
    assert "Интервалы" in athlete.get(f"{profile}?tab=plan").text
    with store.connection() as db:
        assert db.execute("SELECT COUNT(*) AS count FROM analyses").fetchone()["count"] == 1


def test_athlete_summary_uses_records_without_model_and_distinguishes_unreported_sessions(signed_in, monkeypatch):
    coach, athlete, profile, today = signed_in
    model = AsyncMock(side_effect=AssertionError("Opening the summary should not call the model"))
    monkeypatch.setattr(coach_agent, "request_draft", model)
    with store.connection() as db:
        for offset, state, report in (
            (0, "sent", None), (1, "sent", "Выполнено"), (2, "legacy", "Частично"),
            (3, "sent", "Пропущено"), (4, "sent", None), (5, "archived", None),
            (6, "draft", None),
        ):
            day = today - timedelta(days=offset)
            title = f"Занятие {offset}"
            workout = db.execute(
                """INSERT INTO workouts (athlete_id, date, title, minutes, publication_state)
                   VALUES (1, %s, %s, 30, %s) RETURNING id""", (day, title, state),
            ).fetchone()
            if report:
                db.execute(
                    """INSERT INTO workout_logs (athlete_id, workout_id, date, title, status, rpe)
                       VALUES (1, %s, %s, %s, %s, %s)""",
                    (workout["id"], day, title, report, 7 if report != "Пропущено" else None),
                )
        db.execute(
            """INSERT INTO checkins (athlete_id, date, fatigue, sleep_quality, pulse, pain, pain_location, pain_intensity)
               VALUES (1, %s, 8, 4, 68, 'Тянет при движении', 'Колено', 3),
                      (1, %s, 3, 8, 64, '', '', NULL)""",
            (today - timedelta(days=1), today - timedelta(days=7)),
        )
    prior = athlete.post(profile + "/measurements", data={
        "day": str(today - timedelta(days=14)), "weight_kg": "78,3", "waist_cm": "86,5",
    })
    latest = athlete.post(profile + "/measurements", data={
        "day": str(today), "weight_kg": "77,8", "waist_cm": "85,5",
    })
    assert prior.status_code == latest.status_code == 200
    page = coach.get(profile, params={"tab": "analysis", "summary_days": "7"})
    assert page.status_code == 200 and "Сводка по спортсмену" in page.text
    summary = page.context["athlete_summary"]
    assert summary["counts"] == {"Выполнено": 1, "Частично": 1, "Пропущено": 1,
                                 "Без отчёта": 1, "Сегодня без отчёта": 1}
    assert summary["extra_count"] == 1
    assert summary["effort"]["average"] == 6.3 and summary["effort"]["delta"] is None
    assert summary["fatigue"]["delta"] == 3.5 and summary["pulse"]["average"] == 68
    assert summary["high_fatigue"] == summary["low_sleep"] == 1
    assert "Колено" in page.text and "Тянет при движении" in page.text
    assert summary["measurements"][0]["delta"] is None
    longer = coach.get(profile, params={"tab": "analysis", "summary_days": "30"}).context["athlete_summary"]
    measurements = {row["label"]: row for row in longer["measurements"]}
    assert measurements["Вес"]["value"] == 77.8 and measurements["Вес"]["delta"] == -.5
    assert measurements["Талия"]["delta"] == -1 and measurements["Грудь"]["value"] is None
    assert athlete.get(profile, params={"tab": "analysis"}).status_code == 403
    model.assert_not_awaited()


def test_new_data_during_generation_prevents_saving_outdated_draft(signed_in, monkeypatch):
    coach, athlete, profile, today = signed_in
    async def concurrent_change(week, mode):
        with store.connection() as db, store.write(db):
            db.execute("UPDATE checkins SET fatigue = 6 WHERE athlete_id = 1")
        return Assessment(summary="Данные были пригодны для разбора.", needs_review=False, questions=[], adjustments=[],
                          signals=[Observation(observation="В журнале есть выполненное занятие.", dates=[today])])
    monkeypatch.setattr(coach_agent, "request_draft", concurrent_change)
    response = coach.post(f"{profile}/analysis")
    assert response.status_code == 409
    with store.connection() as db:
        assert db.execute("SELECT COUNT(*) AS count FROM analyses").fetchone()["count"] == 0
        assert db.execute("SELECT title FROM workouts WHERE id = 1").fetchone()["title"] == "Интервалы"


def test_journal_creates_separate_entries_and_checkin_updates_same_day(signed_in):
    coach,athlete,profile,today=signed_in
    data={'day':today.isoformat(),'title':'Лёгкий бег','status':'Выполнено','rpe':3,'notes':'Повторная запись'}
    assert athlete.post(f'{profile}/journal',data=data).status_code==200
    assert athlete.post(f'{profile}/checkins',data={'day':today.isoformat(),'fatigue':4,'sleep_quality':8}).status_code==200
    with store.connection() as db:
        logs=db.execute('SELECT rpe,notes FROM workout_logs WHERE athlete_id=1').fetchall()
        assert len(logs)==2
        assert any(row['rpe']==3 and row['notes']=='Повторная запись' for row in logs)
        assert db.execute('SELECT COUNT(*) AS count FROM checkins WHERE athlete_id=1').fetchone()['count']==1


def test_parallel_approvals_insert_a_generated_week_once(signed_in,monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    coach,athlete,profile,today=signed_in
    coach.post(f'{profile}/workouts/1/delete')
    response=WeekPlan(summary='Три лёгких занятия.',needs_review=False,questions=[],
        signals=[Observation(observation='В журнале есть запись об усталости.',dates=[today])],
        sessions=[Session(day_offset=offset,title='Бег с ходьбой',reason='По методике тренера.',
            blocks=[Block(title='Ходьба',minutes=5,description='Спокойный темп') for _ in range(3)]) for offset in (1,3,5)])
    monkeypatch.setattr(coach_agent,'request_draft',AsyncMock(return_value=response))
    assert coach.post(f'{profile}/analysis',data={'mode':'plan'}).status_code==200
    def approve(_):return coach.post(f'{profile}/analyses/1/review',data={'review':'approved'}).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert list(pool.map(approve,range(2)))==[200,200]
    with store.connection() as db:
        assert db.execute('SELECT COUNT(*) AS count FROM workouts WHERE athlete_id=1').fetchone()['count']==3


def test_exit_requires_confirmation_and_cancel_keeps_session(signed_in):
    coach,athlete,profile,today=signed_in
    for client in (coach,athlete):
        token=client.cookies.get(product.COOKIE)
        page=client.get('/logout')
        assert page.status_code==200 and 'Выйти из аккаунта?' in page.text
        assert client.cookies.get(product.COOKIE)==token
        unconfirmed=client.post('/logout')
        assert unconfirmed.status_code==200 and 'Да, выйти' in unconfirmed.text
        assert client.cookies.get(product.COOKIE)==token
        assert client.get(profile).status_code==200
        assert client.post('/logout',data={'confirm':'yes'}).url.path=='/'
        assert not client.cookies.get(product.COOKIE)


def test_full_names_are_validated_and_profile_can_be_updated(signed_in):
    coach,athlete,profile,today=signed_in
    invalid=coach.post('/athletes',data={'name':'Алина','sport':'Бег','goal':'5 км'})
    assert invalid.status_code==422 and 'фамилию и имя' in invalid.text
    assert coach.get('/athletes/new').status_code==200
    assert athlete.get('/athletes/new').status_code==403
    assert athlete.get('/profile').status_code==403
    response=coach.post('/profile',data={'name':'  Митцева   Дарья  '})
    assert response.status_code==200 and 'Митцева Дарья' in response.text
    assert 'ФИО тренера' in response.text
    with store.connection() as db:
        assert db.execute('SELECT name FROM accounts WHERE id=1').fetchone()['name']=='Митцева Дарья'
    data={'name':'Смирнова Алина Сергеевна','sport':'Бег','goal':'5 км'}
    assert coach.post(profile+'/profile',data=data).status_code==200
    with store.connection() as db:
        assert db.execute('SELECT name FROM accounts WHERE athlete_id=1').fetchone()['name']==data['name']
    assert data['name'] in athlete.get(profile).text


def test_dashboard_counts_only_fresh_drafts_and_owned_workouts(signed_in,monkeypatch):
    coach,athlete,profile,today=signed_in
    model=AsyncMock(return_value=Assessment(summary='Сохранить лёгкую неделю.',needs_review=False,questions=[],adjustments=[],
        signals=[Observation(observation='Есть запись о тренировке.',dates=[today])]))
    monkeypatch.setattr(coach_agent,'request_draft',model)
    coach.post(profile+'/analysis')
    page=coach.get('/')
    assert page.context['summary']=={'athletes':1,'today_sessions':0,'today_checkins':1,'pending_drafts':1}
    assert 'Посмотреть анализ ИИ' in page.text and 'Интервалы' in page.text
    with BrowserClient(product.app,base_url='http://localhost') as other:
        other.post('/register',data={'name':'Петров Иван','login':'private-coach','password':'private-coach-passphrase'})
        foreign=other.post('/athletes',data={'name':'Секретный Спортсмен','sport':'Бег','goal':'Форма'}).url.path
        other.post(foreign+'/workouts',data={'day':today.isoformat(),'title':'Чужая тренировка','minutes':20})
    page=coach.get('/')
    assert 'Секретный Спортсмен' not in page.text and 'Чужая тренировка' not in page.text
    assert page.context['summary']['athletes']==1
    athlete.post(profile+'/checkins',data={'day':today.isoformat(),'fatigue':6,'sleep_quality':7})
    page=coach.get('/')
    assert page.context['summary']['pending_drafts']==0 and 'Обновить анализ' in page.text


def test_empty_dashboard_has_a_clear_first_step(tmp_path):
    with BrowserClient(product.app,base_url='http://localhost') as client:
        client.post('/register',data={'name':'Иванова Анна','login':'empty-coach','password':'empty-coach-passphrase'})
        page=client.get('/')
        assert 'Добавить первого спортсмена' in page.text and 'href="/athletes/new"' in page.text
        assert 'id="add-athlete"' not in page.text
        assert 'Нет участников' not in page.text


def test_coach_can_permanently_delete_owned_athlete_and_history(signed_in):
    coach, athlete, profile, today = signed_in
    athlete_id = int(profile.rsplit('/', 1)[1])
    target = profile + '/delete'
    keep = coach.post('/athletes', data={'name': 'Другой Спортсмен'}).url.path

    assert target in coach.get(profile).text
    assert target not in athlete.get(profile).text
    assert athlete.get(target).status_code == 403
    assert athlete.post(target, data={'confirm': 'yes'}).status_code == 403
    with BrowserClient(product.app, base_url="http://localhost") as other_coach:
        other_coach.post('/register', data={
            'name': 'Другой Тренер', 'login': 'other-coach', 'password': 'other-coach-passphrase',
        })
        assert other_coach.get(target).status_code == 404
        assert other_coach.post(target, data={'confirm': 'yes'}).status_code == 404

    with store.connection() as db:
        account_id = db.execute(
            "SELECT id FROM accounts WHERE athlete_id = %s", (athlete_id,),
        ).fetchone()['id']
        db.execute(
            """INSERT INTO analyses (athlete_id, snapshot_hash, result, created_at)
               VALUES (%s, 'test', '{}', 0)""", (athlete_id,),
        )
        db.execute(
            """INSERT INTO workout_logs (athlete_id, workout_id, date, title, status)
               SELECT athlete_id, id, date, title, 'Выполнено' FROM workouts WHERE athlete_id = %s""",
            (athlete_id,),
        )

    confirmation = coach.get(target)
    assert 'Тестовый спортсмен' in confirmation.text
    assert 'Удалить навсегда' in confirmation.text
    assert coach.post(target).status_code == 200
    assert TestClient.post(coach, target, data={'confirm': 'yes'}).status_code == 403
    assert coach.get(profile).status_code == 200

    deleted = coach.post(target, data={'confirm': 'yes'})
    assert deleted.url.params['view'] == 'team'
    assert 'Спортсмен и данные его кабинета удалены.' in deleted.text
    assert coach.get(profile).status_code == 404
    assert coach.post(target, data={'confirm': 'yes'}).status_code == 404
    assert coach.get(keep).status_code == 200
    assert athlete.get(profile, follow_redirects=False).headers['location'] == '/login'
    assert 'Проверьте логин' in athlete.post('/login', data={
        'login': 'athlete-test', 'password': 'test-athlete-passphrase',
    }).text

    with store.connection() as db:
        assert db.execute('SELECT id FROM athletes WHERE id = %s', (athlete_id,)).fetchone() is None
        for table in ('accounts', 'analyses', 'checkins', 'workouts', 'workout_logs'):
            assert db.execute(f'SELECT 1 FROM {table} WHERE athlete_id = %s', (athlete_id,)).fetchone() is None
        assert db.execute('SELECT 1 FROM access_sessions WHERE account_id = %s', (account_id,)).fetchone() is None


def test_deleted_athletes_invitation_cannot_activate_an_account(signed_in):
    coach, _, _, _ = signed_in
    profile = coach.post('/athletes', data={'name': 'Приглашённый Спортсмен'}).url.path
    invitation = coach.post(f'{profile}/invite')
    code = re.search(r'id="invite-code" readonly value="([^"]+)"', invitation.text).group(1)

    assert coach.post(f'{profile}/delete', data={'confirm': 'yes'}).status_code == 200

    with BrowserClient(product.app, base_url="http://localhost") as invited:
        response = invited.post('/activate', data={
            'name': 'Приглашённый Спортсмен', 'code': code, 'login': 'removed-athlete',
            'password': 'removed-athlete-passphrase',
        })
        assert response.status_code == 400
        assert 'Код недействителен' in response.text


def test_planned_workout_report_saves_completion_and_wellbeing_together(signed_in):
    coach, athlete, profile, today = signed_in
    overview = athlete.get(profile)
    assert overview.text.count('Отметить самочувствие') == 1
    for title in ('Первое тестовое занятие', 'Второе тестовое занятие'):
        assert coach.post(f'{profile}/workouts', data={
            'day': today.isoformat(), 'title': title, 'minutes': 25,
        }).status_code == 200
    plan = athlete.get(f'{profile}?tab=plan')
    assert '<details class="workout-item" id="workout-1" name="plan-workouts">' in plan.text
    assert 'id="report-1"' not in plan.text  # Tomorrow's workout.
    assert 'id="report-2"' in plan.text
    assert 'name="from_plan" value="true"' in plan.text

    data = {
        'workout_id': 2, 'day': today.isoformat(), 'from_plan': 'true',
        'rpe': 6, 'status': 'Выполнено', 'fatigue': 7, 'has_pain': 'true',
        'pain': 'Появился дискомфорт после упражнения.', 'pain_location': 'Колено', 'pain_intensity': 6, 'pulse': 128,
    }
    assert coach.post(f'{profile}/journal', data={**data, 'sleep_quality': 8}).status_code == 403
    assert athlete.post(f'{profile}/journal', data={**data, 'workout_id': 1, 'sleep_quality': 8}).status_code == 422
    assert athlete.post(f'{profile}/journal', data=data).status_code == 422
    with store.connection() as db:
        assert db.execute('SELECT 1 FROM workout_logs WHERE workout_id = 2').fetchone() is None
        assert db.execute('SELECT fatigue FROM checkins').fetchone()['fatigue'] == 5

    saved = athlete.post(f'{profile}/journal', data={**data, 'sleep_quality': 8})
    assert saved.url.params['tab'] == 'plan' and saved.url.fragment == 'workout-2'
    assert 'Отчёт о тренировке сохранён.' in saved.text
    assert 'id="report-2"' not in saved.text and 'Открыть отчёт' in saved.text

    duplicate = athlete.post(f'{profile}/journal', data={
        **data, 'rpe': 8, 'fatigue': 10, 'sleep_quality': 2, 'pain': 'Другая запись', 'pulse': 160,
    })
    assert 'Отчёт об этой тренировке уже сохранён.' in duplicate.text
    second = athlete.post(f'{profile}/journal', data={
        **data, 'workout_id': 3, 'fatigue': 6, 'sleep_quality': 9, 'pain': '', 'has_pain': 'false',
        'pulse': '', 'pain_location': '', 'pain_intensity': '',
    })
    assert second.status_code == 200
    with store.connection() as db:
        log = db.execute('SELECT title, status, rpe FROM workout_logs WHERE workout_id = 2').fetchall()
        assert log == [{'title': 'Первое тестовое занятие', 'status': 'Выполнено', 'rpe': 6}]
        checkin = db.execute('SELECT fatigue, sleep_quality, pain FROM checkins').fetchall()
        assert checkin == [{'fatigue': 6, 'sleep_quality': 9, 'pain': data['pain']}]

    journal = coach.get(f'{profile}?tab=journal')
    assert 'Первое тестовое занятие' in journal.text and data['pain'] in journal.text
    rows = list(csv.DictReader(io.StringIO(coach.get(f'{profile}/journal.csv').content.decode('utf-8-sig')), delimiter=';'))
    wellbeing = next(row for row in rows if row['Тип'] == 'Самочувствие')
    assert (wellbeing['Где болело'], wellbeing['Сила боли'], wellbeing['Пульс, уд/мин']) == ('Колено', '6', '128')


def test_past_planned_workout_still_has_report_action(signed_in):
    _, athlete, profile, today = signed_in
    yesterday = (today - timedelta(days=1)).isoformat()
    with store.connection() as db:
        db.execute('UPDATE workouts SET date = %s WHERE id = 1', (yesterday,))
    plan = athlete.get(f'{profile}?tab=plan')
    assert 'Прошедшие тренировки' in plan.text and 'id="report-1"' in plan.text
    result = athlete.post(f'{profile}/journal', data={
        'workout_id': 1, 'day': yesterday, 'from_plan': 'true', 'status': 'Пропущено',
    })
    assert result.status_code == 200
    with store.connection() as db:
        assert db.execute('SELECT date, status, rpe FROM workout_logs WHERE workout_id = 1').fetchone() == {
            'date': yesterday, 'status': 'Пропущено', 'rpe': None,
        }
        assert db.execute('SELECT date FROM checkins').fetchall() == [{'date': today.isoformat()}]


def test_pausing_blocks_generation_and_revoking_invalidates_invitation(signed_in, monkeypatch):
    coach, athlete, path, _ = signed_in
    generation = AsyncMock()
    monkeypatch.setattr(product, 'build_report', generation)
    assert athlete.post(path + '/pause', data={'paused': 'true'}).status_code == 403
    assert coach.post(path + '/pause', data={'paused': 'true'}).status_code == 200
    analysis = coach.post(path + '/analysis', data={'mode': 'single'})
    assert analysis.status_code == 200 and 'Генерация тренировок на паузе' in analysis.text
    generation.assert_not_awaited()
    assert coach.post(path + '/pause', data={'paused': 'false'}).status_code == 200

    pending = coach.post('/athletes', data={'name': 'Тестовый Новичок'}).url.path
    invitation = coach.post(pending + '/invite')
    code = re.search(r'id="invite-code" readonly value="([^"]+)"', invitation.text).group(1)
    assert coach.post(pending + '/invite/revoke').status_code == 200
    with BrowserClient(product.app, base_url="http://localhost") as invited:
        result = invited.post('/activate', data={
            'name': 'Тестовый Новичок', 'code': code, 'login': 'revoked-code',
            'password': 'test-new-passphrase',
        })
        assert result.status_code == 400
        assert 'Код недействителен' in result.text


def test_coach_can_copy_and_reuse_own_workout_template(signed_in):
    coach, athlete, path, today = signed_in
    day = str(today + timedelta(days=2))
    assert athlete.post(path + '/workouts/1/template').status_code == 403
    assert coach.post(path + '/workouts/1/template').status_code == 200
    assert coach.post(path + '/workouts/1/copy', data={'day': day}).status_code == 200
    assert coach.post(path + '/workout-templates', data={'day': day, 'template_id': 1}).status_code == 200
    with BrowserClient(product.app, base_url="http://localhost") as other_coach:
        other_coach.post('/register', data=dict(name='Второй Тренер', login='other-template',
                                               password='other-template-passphrase'))
        other = other_coach.post('/athletes', data={'name': 'Тестовый Новичок'}).url.path
        assert other_coach.post(other + '/workout-templates', data={'day': day, 'template_id': 1}).status_code == 404
    with store.connection() as db:
        assert db.execute('SELECT COUNT(*) AS n FROM workouts WHERE title = %s', ('Интервалы',)).fetchone()['n'] == 3


def test_manual_draft_is_private_until_sent_and_can_be_archived(signed_in):
    coach, athlete, path, today = signed_in
    first = str(today + timedelta(days=2))
    moved = str(today + timedelta(days=3))
    created = coach.post(path + '/workouts', data={
        'day': first, 'minutes': 25, 'title': 'Ручной черновик', 'draft': 'true',
    })
    assert 'Ручной черновик' in created.text
    workout_id = int(created.url.fragment.split('-')[1])
    assert 'Ручной черновик' not in athlete.get(path + '?tab=plan').text
    assert 'Ручной черновик' not in athlete.get(path + '/plan.csv').text
    assert 'Ручной черновик' not in athlete.get(path + '/print/plan').text
    assert 'Лёгкий бег' in athlete.get(path + '/print/journal').text

    move = path + '/workout-draft/move'
    assert athlete.post(move, data={'day': moved, 'workout_id': workout_id}).status_code == 403
    assert coach.post(move, data={'day': moved, 'workout_id': workout_id}).status_code == 200
    pub = path + f'/workouts/{workout_id}/publication'
    assert coach.post(pub, data={'action': 'send'}).status_code == 200
    assert f'{moved};Ручной черновик;' in athlete.get(path + '/plan.csv').text
    assert 'Ручной черновик' in athlete.get(path + '/print/plan').text
    assert 'Ручной черновик' in athlete.get(path + '?tab=plan').text
    assert coach.post(move, data={'day': first, 'workout_id': workout_id}).status_code == 409
    assert coach.post(pub, data={'action': 'archive'}).status_code == 200
    assert 'Ручной черновик' not in athlete.get(path + '?tab=plan').text
    assert 'Архив (1)' in coach.get(path + '?tab=plan').text
