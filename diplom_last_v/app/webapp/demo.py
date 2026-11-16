"""Локальный веб-кабинет AI Coach с учебной карточкой спортсмена."""

from datetime import date, timedelta
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.core.metrics import training_load, wellness_score
from app.core.weekly import ModelUnavailable, analyze_snapshot, choose_option

STATIC = Path(__file__).with_name("static") / "demo"

Scenario = Literal["regular", "missing", "review"]
app = FastAPI(title="AI Coach · учебный веб-кабинет")
app.mount("/assets", StaticFiles(directory=STATIC), name="demo-assets")



@app.get("/", include_in_schema=False)
def dashboard() -> FileResponse:
    return FileResponse(STATIC / "index.html")


@app.get("/api/weeks/{scenario}")
def week_snapshot(scenario: Scenario) -> dict:
    end = date(2026, 11, 15)
    training = [
        {"date": "2026-11-09", "title": "Лёгкий бег", "status": "Выполнено", "rpe": 4, "notes": ""},
        {"date": "2026-11-11", "title": "Интервалы", "status": "Выполнено", "rpe": 7, "notes": ""},
        {"date": "2026-11-14", "title": "Длительный бег", "status": "Выполнено", "rpe": 6,
         "notes": "К концу недели ноги тяжелее обычного, боль не беспокоит."},
    ]
    wellbeing = [
        {"date": "2026-11-10", "fatigue": 3, "sleep_quality": 8, "pain": ""},
        {"date": "2026-11-12", "fatigue": 5, "sleep_quality": 7, "pain": ""},
        {"date": "2026-11-15", "fatigue": 6, "sleep_quality": 6, "pain": ""},
    ]
    if scenario == "missing":
        wellbeing = []
    elif scenario == "review":
        wellbeing[-1].update(fatigue=8, sleep_quality=4, pain="После бега появилась боль в колене.")

    return {
        "athlete_id": "demo-01",
        "name": "Алина Смирнова",
        "sport": "Бег",
        "goal": "Подготовиться к забегу на 10 км",
        "period_start": end - timedelta(days=6),
        "analysis_date": end,
        "training_log": training,
        "wellbeing_log": wellbeing,
        "current_plan": [
            {"session_id": "run-17", "date": "2026-11-17", "title": "Интервалы", "minutes": 40},
            {"session_id": "run-19", "date": "2026-11-19", "title": "Лёгкий бег", "minutes": 30},
            {"session_id": "run-22", "date": "2026-11-22", "title": "Длительный бег", "minutes": 45},
        ],
        "coach_rules": {
            "review_fatigue_at": 8,
            "review_sleep_at": 4,
            "recovery_alternative": "Заменить интервалы на восстановительное занятие из плана тренера.",
        },
        "metrics": {
            "total_rpe": round(training_load(record["rpe"] for record in training)),
            "wellness": round(wellness_score(wellbeing[-1]["fatigue"], wellbeing[-1]["sleep_quality"]))
            if wellbeing else None,
        },
    }


@app.post("/api/weeks/{scenario}/analysis")
async def analyze_week(scenario: Scenario) -> dict:
    try:
        return await analyze_snapshot(week_snapshot(scenario), choose_option)
    except ModelUnavailable as error:
        raise HTTPException(503, str(error)) from error
