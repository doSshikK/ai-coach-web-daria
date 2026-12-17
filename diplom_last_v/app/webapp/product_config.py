"""Server configuration shared by local and hosted web versions."""

from dataclasses import dataclass
import os
from pathlib import Path
import re
import secrets

from dotenv import dotenv_values


@dataclass(frozen=True)
class WebSettings:
    production: bool
    allowed_hosts: tuple[str, ...]
    csrf_secret: bytes


def load_settings() -> WebSettings:
    values = {**dotenv_values(Path(__file__).resolve().parents[3] / ".env"), **os.environ}
    production = values.get("AI_COACH_ENV") == "production" or values.get("RENDER") == "true"
    hosts = ["127.0.0.1", "localhost"]
    hosts.extend((values.get("AI_COACH_ALLOWED_HOSTS") or "").split(","))
    hosts.append(values.get("RENDER_EXTERNAL_HOSTNAME") or "")
    allowed = []
    for host in hosts:
        host = host.strip().lower()
        if not host:
            continue
        if len(host) > 253 or not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", part)
                                     for part in host.split(".")):
            raise RuntimeError("AI_COACH_ALLOWED_HOSTS должен содержать имена хостов без URL, порта и *.")
        if host not in allowed:
            allowed.append(host)
    if production and len(allowed) == 2:
        raise RuntimeError("Для публикации укажите AI_COACH_ALLOWED_HOSTS или RENDER_EXTERNAL_HOSTNAME.")
    secret = values.get("AI_COACH_CSRF_SECRET") or ""
    if secret and len(secret.encode()) < 32:
        raise RuntimeError("AI_COACH_CSRF_SECRET должен содержать не менее 32 байт.")
    if production and not secret:
        raise RuntimeError("Для публикации задайте постоянный AI_COACH_CSRF_SECRET в настройках сервера.")
    return WebSettings(production, tuple(allowed), secret.encode() if secret else secrets.token_bytes(32))
