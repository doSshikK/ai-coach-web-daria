import pytest
from fastapi.testclient import TestClient

from app.webapp import product
from app.webapp import product_config
from app.webapp.product_config import WebSettings


def test_hosting_requires_explicit_host_and_persistent_secret(monkeypatch, tmp_path):
    monkeypatch.setattr(product_config, "dotenv_values", lambda _: {})
    for name in ("RENDER", "RENDER_EXTERNAL_HOSTNAME", "AI_COACH_ALLOWED_HOSTS", "AI_COACH_CSRF_SECRET"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AI_COACH_ENV", "production")
    with pytest.raises(RuntimeError, match="HOSTS"):
        product_config.load_settings()
    monkeypatch.setenv("RENDER_EXTERNAL_HOSTNAME", "ai-coach-example.onrender.com")
    with pytest.raises(RuntimeError, match="CSRF_SECRET"):
        product_config.load_settings()
    monkeypatch.setenv("AI_COACH_CSRF_SECRET", "a-test-deployment-secret-32-characters")
    config = product_config.load_settings()
    assert config == product_config.load_settings()
    assert config.production and "ai-coach-example.onrender.com" in config.allowed_hosts
    monkeypatch.setenv("AI_COACH_ALLOWED_HOSTS", "*")
    with pytest.raises(RuntimeError, match="HOSTS"):
        product_config.load_settings()


def test_https_sign_in_survives_app_restart_and_rejects_untrusted_hosts(monkeypatch):
    config = WebSettings(True, ("localhost",), b"same-test-secret-for-both-deployments")
    monkeypatch.setattr(product, "WEB_SETTINGS", config)
    monkeypatch.setattr(product, "CSRF_SECRET", config.csrf_secret)
    with TestClient(product.app, base_url="https://localhost") as first:
        page = first.get("/register")
        assert page.status_code == 200 and "Secure" in page.headers["set-cookie"]
        csrf = first.cookies.get(product.CSRF_COOKIE)
        response = first.post("/register", data={
            "csrf": csrf, "name": "Тестовый тренер", "login": "hosting-test", "password": "hosting-passphrase",
        }, follow_redirects=False)
        assert response.status_code == 303 and "Secure" in response.headers["set-cookie"]
        saved = dict(first.cookies)
    # A new app lifespan simulates a deploy: accounts and sessions live in Postgres.
    with TestClient(product.app, base_url="https://localhost", cookies=saved) as second:
        assert "Тестовый тренер" in second.get("/settings").text
        result = second.post("/profile", data={"csrf": csrf, "name": "Новый тренер"})
        assert result.status_code == 200 and "Профиль сохранён" in result.text
        assert second.get("/", headers={"host": "untrusted.example"}).status_code == 400
