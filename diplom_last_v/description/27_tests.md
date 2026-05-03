# tests/test_core_metrics.py — Автоматические тесты

## За что отвечает файл

Тесты проверяют три уровня проекта:
1. чистые формулы из `core/metrics.py`;
2. утилиты Telegram-вывода из `app/bot/utils.py`;
3. лёгкие интеграционные сценарии БД на in-memory SQLite.

Запускаются командой `pytest` и не обращаются к реальному Telegram, LLM или внешней Strava.

## Как запустить

```bash
cd diplom_last_v
source .venv/bin/activate
pytest tests/ -v
```

## Подготовка окружения

```python
os.environ.setdefault("GROQ_API_KEY", "test-key")
os.environ.setdefault("TELEGRAM_BOT_TOKEN", "123:test")
os.environ.setdefault("SQLITE_FALLBACK", "1")
```

Эти значения нужны, чтобы импорт конфигурации не требовал реальные секреты. `.env` при тестах не меняется.

## Unit-тесты метрик

Проверяются:
- `wellness_score()` — расчёт балла самочувствия и зажимание значений;
- `wellness_label()` — текстовые диапазоны;
- `training_load()` — сумма RPE;
- `acwr()` и `acwr_zone()` — отношение острой и хронической нагрузки;
- `training_monotony()` — монотонность нагрузки.

Эти тесты быстрые, потому что функции не зависят от БД.

## Тесты Telegram-утилит

```python
def test_format_for_telegram_rewrites_markdown_table():
```

Проверяет важное замечание преподавателя: Markdown-таблицы вида `|---|---|` больше не отправляются как таблицы, а превращаются в читабельные строки для Telegram.

```python
def test_extract_plan_workouts_skips_rest_days():
```

Проверяет, что текст плана разбирается на отдельные `PlannedWorkout`, а дни отдыха не попадают в таблицу `plan_workouts`.

## Интеграционные сценарии БД

Для БД используется in-memory SQLite:

```python
engine = create_async_engine("sqlite+aiosqlite:///:memory:")
await conn.run_sync(Base.metadata.create_all)
```

Это не настоящая продакшн-БД, но она проверяет ORM-модели, связи и репозиторные функции без внешней инфраструктуры.

Покрытые сценарии:

| Тест | Что проверяет |
|------|---------------|
| `test_repo_creates_unique_coach_key_and_finds_coach` | создание тренера, генерация `coach_key`, поиск тренера по ключу |
| `test_repo_accepts_coach_join_request_and_attaches_athlete` | заявка спортсмена к тренеру и привязка после принятия |
| `test_repo_plan_workouts_are_created_and_logged_by_workout` | сохранение `PlanWorkout` и привязка журнала к выбранной тренировке |
| `test_repo_nutrition_plan_and_coach_access_filter` | сохранение `NutritionPlan` и фильтр доступа тренера к своему спортсмену |

## Что важно сказать на защите

- Тесты уже проверяют не только формулы, но и ключевые сценарии замечаний преподавателя.
- БД-тесты не используют реальные токены и не требуют запущенный PostgreSQL.
- WebApp access-фильтр проверяется на уровне репозитория через `get_athlete_for_coach()`.
- Для полного production-покрытия можно добавить моки Telegram API и тест HMAC-проверки `Telegram.WebApp.initData`.

## Ключевые термины

- **pytest** — Python-фреймворк для тестирования.
- **Unit test** — тест одной функции в изоляции.
- **Integration test** — тест совместной работы нескольких слоёв, например ORM-моделей и репозитория.
- **In-memory SQLite** — временная база в памяти процесса, исчезает после теста.
- **Regression testing** — проверка, что старые баги не вернулись.
