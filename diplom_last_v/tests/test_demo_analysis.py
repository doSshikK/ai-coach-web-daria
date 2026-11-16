from unittest.mock import AsyncMock

from fastapi.testclient import TestClient
import pytest

from app.core.weekly import ModelDecision
from app.webapp import demo


# Пустыми считаются явно отсутствующие данные учебной карточки.
@pytest.mark.parametrize(
    "missing, checkin, option, expected, has_draft",
    [
        pytest.param([], {}, "keep_plan", "draft_ready", False, id="ordinary-week"),
        pytest.param([], {}, "use_recovery", "draft_ready", True, id="recovery-option"),
        pytest.param([], {}, "review_required", "review_required", False, id="model-flags-note"),
        pytest.param(["wellbeing_log"], {}, None, "needs_input", False, id="missing-checkins"),
        pytest.param(["training_log"], {}, None, "needs_input", False, id="missing-log"),
        pytest.param(["current_plan"], {}, None, "needs_input", False, id="missing-plan"),
        pytest.param(["coach_rules"], {}, None, "needs_input", False, id="missing-rules"),
        pytest.param([], {"pain": "Появилась боль"}, None, "review_required", False, id="pain-only"),
        pytest.param([], {"fatigue": 8}, None, "review_required", False, id="fatigue-at-threshold"),
        pytest.param([], {"sleep_quality": 4}, None, "review_required", False, id="sleep-at-threshold"),
        pytest.param(["coach_rules"], {"pain": "Появилась боль"}, None, "review_required", False,
                     id="pain-takes-priority-over-missing-rules"),
    ],
)
def test_week_analysis(monkeypatch, missing, checkin, option, expected, has_draft):
    week = demo.week_snapshot("regular")
    week["wellbeing_log"][-1].update(checkin)
    for field in missing:
        week[field] = type(week[field])()
    monkeypatch.setattr(demo, "week_snapshot", lambda scenario: week)
    decision = ModelDecision(option=option) if option else None
    model = AsyncMock(return_value=decision)
    monkeypatch.setattr(demo, "choose_option", model)

    with TestClient(demo.app) as client:
        response = client.post("/api/weeks/regular/analysis")
    assert response.status_code == 200
    result = response.json()
    assert result["status"] == expected
    assert result["missing_fields"] == missing
    assert len(result["questions"]) == len(missing)
    assert bool(result["draft_adjustments"]) == has_draft
    assert result["handoff"]["required"] is True
    assert result["handoff"]["recipient"] == "coach"
    if option:
        model.assert_awaited_once()
    else:
        model.assert_not_awaited()


def test_invalid_model_response(monkeypatch):
    model = AsyncMock(side_effect=ValueError("Invalid output"))
    monkeypatch.setattr(demo, "choose_option", model)

    with TestClient(demo.app) as client:
        response = client.post("/api/weeks/regular/analysis")
    assert response.status_code == 503
    assert "повторите анализ" in response.json()["detail"]
