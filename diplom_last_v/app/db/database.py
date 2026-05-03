# ============================================================
# app/db/database.py — Engine + async session factory
# ============================================================
# Построено на SQLAlchemy 2.0 (async API).
# • engine         — общий AsyncEngine, создаётся один раз.
# • AsyncSessionLocal — фабрика async-сессий.
# • get_session()  — асинхронный контекстный менеджер сессии
#                    с автокоммитом/откатом.
# • init_db()      — создаёт все таблицы (упрощённая замена Alembic
#                    для dev/учебных целей).
# ============================================================

from __future__ import annotations

import re
from contextlib import asynccontextmanager
from typing import AsyncIterator

from loguru import logger
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from app.config import config


# ── Базовый класс ORM-моделей ────────────────────────────────
class Base(DeclarativeBase):
    """Базовый класс для всех ORM-моделей (SQLAlchemy 2.x declarative)."""
    pass


# ── Async-engine (ленивое создание) ──────────────────────────
# echo=False: SQL в логи не пишем (можно включить при отладке).
# pool_pre_ping=True: проверяем соединение перед использованием,
# что важно для длительно работающего бота (reconnect на reset).
engine = create_async_engine(
    config.effective_database_url,
    echo=False,
    pool_pre_ping=True,
    future=True,
)

# Фабрика сессий. expire_on_commit=False — чтобы объекты оставались
# «живыми» после commit (нужно при возврате ORM-объектов хэндлерам бота).
AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autoflush=False,
)


@asynccontextmanager
async def get_session() -> AsyncIterator[AsyncSession]:
    """
    Асинхронный контекстный менеджер для работы с БД.

    Использование::

        async with get_session() as s:
            user = await s.get(User, 1)

    Автоматически commit при успешном выходе, rollback при исключении.
    """
    session = AsyncSessionLocal()
    try:
        yield session
        await session.commit()
    except Exception:
        await session.rollback()
        raise
    finally:
        await session.close()


async def init_db() -> None:
    """
    Создаёт все таблицы, описанные в моделях (metadata.create_all).

    Для учебного/дипломного проекта этого достаточно.
    В продакшне вместо этого использовать Alembic-миграции.
    """
    # Импортируем модели здесь, чтобы зарегистрировать их в Base.metadata
    from app.db import models  # noqa: F401

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await _run_sqlite_dev_migrations(conn)
    logger.info("DB schema ensured (Base.metadata.create_all)")


async def _run_sqlite_dev_migrations(conn) -> None:
    """
    Мини-миграции для учебного SQLite-режима.
    create_all создаёт новые таблицы, но не добавляет новые колонки
    в уже существующие таблицы, поэтому dev-БД нужно аккуратно дополнять.
    """
    if not config.effective_database_url.startswith("sqlite"):
        return

    if await _has_table(conn, "coach_configs"):
        columns = await _columns(conn, "coach_configs")
        if "coach_key" not in columns:
            await conn.exec_driver_sql("ALTER TABLE coach_configs ADD COLUMN coach_key VARCHAR(64)")
            logger.info("SQLite migration: added coach_configs.coach_key")
        await _backfill_coach_keys(conn)
        await conn.exec_driver_sql(
            "CREATE UNIQUE INDEX IF NOT EXISTS ix_coach_configs_coach_key "
            "ON coach_configs (coach_key)"
        )

    if await _has_table(conn, "training_logs"):
        columns = await _columns(conn, "training_logs")
        if "plan_workout_id" not in columns:
            await conn.exec_driver_sql("ALTER TABLE training_logs ADD COLUMN plan_workout_id INTEGER")
            await conn.exec_driver_sql(
                "CREATE INDEX IF NOT EXISTS ix_training_logs_plan_workout_id "
                "ON training_logs (plan_workout_id)"
            )
            logger.info("SQLite migration: added training_logs.plan_workout_id")


async def _has_table(conn, table_name: str) -> bool:
    result = await conn.exec_driver_sql(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
        (table_name,),
    )
    return result.first() is not None


async def _columns(conn, table_name: str) -> set[str]:
    result = await conn.exec_driver_sql(f"PRAGMA table_info({table_name})")
    return {row[1] for row in result.fetchall()}


def _normalize_coach_key(value: str) -> str:
    key = re.sub(r"[^a-zA-Z0-9а-яА-ЯёЁ]+", "-", value.strip().lower()).strip("-")
    return key[:48] or "coach"


async def _backfill_coach_keys(conn) -> None:
    rows = (
        await conn.exec_driver_sql(
            "SELECT id, coach_id, brand_name, coach_key FROM coach_configs ORDER BY id"
        )
    ).mappings().all()
    used = {
        str(row["coach_key"]).lower()
        for row in rows
        if row["coach_key"] is not None and str(row["coach_key"]).strip()
    }
    for row in rows:
        current = row["coach_key"]
        if current is not None and str(current).strip():
            continue
        base = _normalize_coach_key(str(row["brand_name"] or f"coach-{row['coach_id']}"))
        candidate = base
        suffix = 2
        while candidate.lower() in used:
            candidate = f"{base[:42]}-{suffix}"
            suffix += 1
        used.add(candidate.lower())
        await conn.exec_driver_sql(
            "UPDATE coach_configs SET coach_key=? WHERE id=?",
            (candidate, row["id"]),
        )
