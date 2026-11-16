import csv
from datetime import timedelta
import io
import re
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient
import pytest

from app.core.weekly import ModelDecision
from app.webapp import product
from app.webapp import product_store as store


class BrowserClient(TestClient):
    def post(self, url, *, data=None, **kwargs):
        if not self.cookies.get(product.CSRF_COOKIE):
            self.get("/login")
        token = self.cookies.get(product.CSRF_COOKIE)
        return super().post(url, data={"csrf": token, **(data or {})}, **kwargs)


@pytest.fixture
def signed_in(tmp_path, monkeypatch):
    monkeypatch.setenv("AI_COACH_DB", str(tmp_path / "release.db"))
    with (
        BrowserClient(product.app, base_url="http://localhost") as coach,
        BrowserClient(product.app, base_url="http://localhost") as athlete,
    ):
        assert coach.get("/").url.path == "/setup"
        setup = coach.post("/setup", data={
            "name": "Тестовый тренер", "login": "coach-test", "password": "test-coach-passphrase",
        })
        assert setup.status_code == 200 and "Спортсмены" in setup.text
        assert "HttpOnly" in setup.history[0].headers["set-cookie"]
        created = coach.post("/athletes", data={
            "name": "Тестовый спортсмен", "sport": "Бег", "goal": "Подготовка к 10 км",
        })
        assert created.status_code == 200, created.text
        profile = created.url.path
        invitation = coach.post(f"{profile}/invite")
        code = re.search(r'id="invite-code" readonly value="([^"]+)"', invitation.text).group(1)
        credentials = {"code": code, "login": "athlete-test", "password": "test-athlete-passphrase"}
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
    model = AsyncMock(return_value=ModelDecision(option="use_recovery"))
    monkeypatch.setattr(product, "choose_option", model)

    draft = coach.post(f"{profile}/analysis")
    assert draft.status_code == 200 and "Утвердить замену" in draft.text and "Лёгкая ходьба" in draft.text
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
    assert approved.status_code == 200 and "Подтверждён" in approved.text
    plan = athlete.get(f"{profile}?tab=plan").text
    assert "Лёгкая ходьба" in plan and "Спокойный темп" in plan and "Интервалы" not in plan
    assert coach.post(f"{profile}/analyses/2/review", data={"review": "approved"}).status_code == 200
    assert model.await_count == 2


def test_access_boundaries_and_safety_handoff(signed_in, monkeypatch):
    coach, athlete, profile, today = signed_in
    model = AsyncMock()
    monkeypatch.setattr(product, "choose_option", model)
    coach.post("/athletes", data={"name": "Другой", "sport": "Бег", "goal": "Подготовка"})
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
    assert coach.post("/logout").url.path == "/login"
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
    coach.post("/athletes", data={"name": "Другой", "sport": "Ходьба", "goal": "Форма"})
    assert athlete.get("/athletes/2/journal.csv").status_code == 404
    download = athlete.get(f"{profile}/journal.csv")
    assert download.status_code == 200
    assert download.headers["content-disposition"] == 'attachment; filename="ai-coach-journal-1.csv"'
    rows = list(csv.DictReader(io.StringIO(download.content.decode("utf-8-sig")), delimiter=";"))
    assert any(row["Заметки"] == "'=1+1\nМногословная заметка" for row in rows)
    assert any(row["Тип"] == "Самочувствие" and row["Усталость"] == "5" for row in rows)
