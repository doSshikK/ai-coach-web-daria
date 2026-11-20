# AI Coach — помощник тренера и спортсмена

## Рабочий веб-кабинет

Локальная версия с отдельными кабинетами тренеров и спортсменов. Каждый тренер видит свою команду. На Mac откройте `Запустить AI Coach.command` или запустите из корня репозитория:

```sh
./'Запустить AI Coach.command'
```

Для работы с кодом откройте `Открыть код в OpenCode.command`: официальный OpenCode запускается в папке этого проекта.

1. Перейдите в [веб-кабинет на порту 8081](http://127.0.0.1:8081/), выберите «Я тренер» и откройте «Регистрация». Если аккаунт уже есть, используйте «Вход».
2. Добавьте спортсмена и создайте одноразовое приглашение. Спортсмен выбирает «Я спортсмен» → «По приглашению», вводит код и задаёт логин и пароль. При следующих посещениях ему достаточно выбрать «Вход». Для двух одновременных входов используйте разные профили браузера.
3. В настройках карточки укажите опыт, оборудование, ограничения, количество занятий, доступное время и методику тренера. Спортсмен записывает тренировки и самочувствие в журнале. ИИ использует последние 7 дней.
4. В разделе «Анализ» выберите «Составить план с ИИ», если следующие 7 дней свободны, или «Проанализировать неделю» для существующего плана. Модель пишет наблюдения, объясняет причины и предлагает содержание занятий. Правки существующего плана не увеличивают длительность занятий.
5. Проверьте черновик и записи, на которые он ссылается. Утвердите неделю или замену — только тогда спортсмен увидит изменения в плане и календаре. При изменении анкеты, журнала, даты анализа или плана нужен новый черновик. Отклонённый черновик ничего не меняет.

В «Календаре» видны тренировки и выполнение плана по неделям. Тренер может добавить занятие на выбранный день, а спортсмен — открыть форму записи из расписания. На странице команды есть поиск по имени и виду спорта и фильтр по последнему самочувствию. Выгрузка журнала в CSV находится во вкладке «Журнал».

Для подключения Groq откройте `Подключить ИИ.command`. Перейдите по локальной ссылке из терминала, вставьте API Key из своего аккаунта Groq и нажмите «Сохранить и проверить API». Ключ записывается только в корневой `.env`, не возвращается странице и не выводится в журнал. Приложение переключается на Groq после успешного ответа.

Сервис использует официальный адрес `https://api.groq.com/openai/v1` и структурированный JSON-ответ. Проверка TLS включена. [Быстрый старт Groq](https://console.groq.com/docs/quickstart), [структурированный ответ](https://console.groq.com/docs/structured-outputs).

Для локального режима укажите `AI_COACH_LLM_PROVIDER=ollama` и `OLLAMA_COACH_MODEL=qwen3:8b` в `.env`. Для Groq — `AI_COACH_LLM_PROVIDER=groq`, `GROQ_API_KEY`, `AI_COACH_GROQ_MODEL=openai/gpt-oss-20b`. Сайт читает выбор при запросе; при ошибке сервиса показывает сообщение и сохраняет прежний план. Облачные проверки и демонстрации проводят на вымышленных данных, без персональных сведений.
Пороги самочувствия и отметка о боли проверяются программой перед обращением к модели. Неполные данные возвращаются списком вопросов. Это отдельно отмечается в результате как «Проверка данных и условий». Выводы модели и содержание занятий проверяет тренер; автоматические проверки подтверждают формат и границы, но не достоверность каждого текстового вывода.

Данные веб-кабинета хранятся в PostgreSQL 18. Строка подключения — `AI_COACH_DATABASE_URL` в корневом `.env`. Пользователь приложения имеет отдельные рабочую и тестовую базы. Даты хранятся как DATE, результаты ИИ — JSONB; изменения и утверждения выполняются в транзакциях. Автоматического переключения на SQLite нет.

Старый файл `diplom_last_v/data/web.db` остаётся исходной копией после переноса. Для однократного переноса резервной копии в пустую PostgreSQL-базу из папки `diplom_last_v` выполните `PYTHONPATH=. .venv/bin/python scripts/migrate_web_to_postgres.py /путь/к/резервной-копии.db`. Скрипт сохраняет идентификаторы, пароли, приглашения и сессии, сравнивает все перенесённые строки и отказывается перезаписывать непустую базу. Для новой резервной копии PostgreSQL используйте `pg_dump` версии сервера; пример безопасной команды — `PYTHONPATH=. .venv/bin/python scripts/backup_web_postgres.py /путь/к/копии.dump`.

Команда `Проверить готовность.command` проверяет шесть пунктов со слайда: запуск и ответ OpenCode, Git, паспорт, пять примеров, настоящий ответ API и исключение `.env` из Git. Результат сохраняется в `readiness-result.json` без ключей и строки подключения.
Пять вымышленных случаев с ожидаемым поведением находятся в `examples/coach-golden.json`. Живая проверка модели из папки `diplom_last_v`: `PYTHONPATH=. .venv/bin/python scripts/check_coach_golden.py`. Она проверяет поведение в этих случаях; качество всех возможных рекомендаций требует отдельной оценки тренером.

Сервер привязан к `127.0.0.1`. Кабинеты и приглашения доступны на компьютере, где запущен AI Coach. Учебная демонстрация ниже запускается отдельно на порту 8080.

## Учебный веб-кабинет

Веб-кабинет тренера открывается на `localhost`. В нём можно разобрать три вымышленных сценария и посмотреть, как агент предлагает черновик или передаёт решение тренеру. Данные учебной карточки загружаются из примеров в коде.

Запустите Ollama с моделью `lfm2.5-thinking:latest`. Если модели ещё нет, загрузите её командой `ollama pull lfm2.5-thinking`. Затем из корня репозитория выполните:

```sh
cd diplom_last_v
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m uvicorn app.webapp.demo:app --host 127.0.0.1 --port 8080
```

Если зависимости уже установлены, активируйте готовое окружение и запустите `uvicorn`. Кабинет доступен по адресу [http://127.0.0.1:8080](http://127.0.0.1:8080/). Локальный API Ollama работает без ключа. При необходимости имя установленной модели можно указать в переменной `OLLAMA_MODEL` в корневом `.env`.

OpenCode подключается к этой же модели по конфигурации из `opencode.json`. Из корня проекта на Mac запустите `"$HOME/.opencode/bin/opencode"`. Учебные случаи и ожидаемые результаты описаны в `diplom_last_v/tests/test_demo_analysis.py`.

## Дипломная версия с Telegram

[![Python](https://img.shields.io/badge/Python-3.10+-blue.svg)](https://python.org)
[![aiogram](https://img.shields.io/badge/aiogram-3-green.svg)](https://docs.aiogram.dev)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.110-teal.svg)](https://fastapi.tiangolo.com)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-15-blue.svg)](https://www.postgresql.org)
[![License](https://img.shields.io/badge/License-MIT-green.svg)]()

AI-ассистент спортивного тренера:
**Telegram-бот** + **Web Mini-App-дашборд** + **PostgreSQL** + **расписание** +
**Strava** + **оплата в чате**.

**Дипломная работа** · Python · aiogram 3 · FastAPI · SQLAlchemy async · APScheduler · OpenRouter/Groq.

Код актуальной версии диплома находится в папке `diplom_last_v/`. README вынесен в корень, чтобы GitHub показывал описание проекта на главной странице репозитория.

---

## 🎯 Что делает

| Возможность | Где |
|------------|------|
| Ролевая модель (тренер / спортсмен) | бот, БД |
| Тренер настраивает всё через чат (бренд, лого, программа, цена) | `/settings` |
| БД со знаниями о спортсменах (планы, отдельные тренировки, питание, журнал) | PostgreSQL |
| Методика тренера попадает в system-prompt агента | `core/agent.py`, `core/prompts.py` |
| Спортсмен выбирает тренера по уникальному `coach_key`, тренер принимает заявку | `handlers/athlete.py`, `handlers/coach.py` |
| План сохраняется и как полный текст, и как строки `PlanWorkout` по дням | `db/models.py`, `bot/utils.py` |
| Журнал привязан к выбранной тренировке из плана | `handlers/training_log.py` |
| Автоматические опросы по расписанию (wellness) | `scheduler/jobs.py` |
| Интеграция со Strava (OAuth + sync активностей с привязкой к плану) | `integrations/strava.py` |
| Дашборд тренера (графики RPE, список спортсменов) | FastAPI + JS |
| Оплата через чат — Telegram Payments (ЮKassa / Stripe Test) | `integrations/payments.py` |

---

## 🏗 Архитектура

```
┌─────────────────── Telegram user (coach/athlete) ──────────────────┐
│                                                                    │
│   Telegram bot (aiogram 3)        Web Mini-App (Plotly + JS)       │
│            │                              │                        │
│            ▼                              ▼                        │
│  ┌────────────────────┐        ┌───────────────────────┐            │
│  │ handlers (role-    │        │ FastAPI (/coach/data) │            │
│  │ aware: coach/      │◄──────►│  + Strava callback    │            │
│  │ athlete/payments/  │        └──────────┬────────────┘            │
│  │ strava/agent_chat) │                   │                         │
│  └─────────┬──────────┘                   │                         │
│            │                              │                         │
│  ┌─────────▼──────────┐        ┌──────────▼──────────┐             │
│  │ core (LLM agent,   │        │ integrations        │             │
│  │ prompts, metrics)  │        │ (Strava, Payments)  │             │
│  └─────────┬──────────┘        └──────────┬──────────┘             │
│            │                              │                         │
│            ▼                              ▼                         │
│  ┌─────────────────────────────────────────────────────┐           │
│  │    db (SQLAlchemy 2.x async)  →  PostgreSQL         │           │
│  └─────────────────────────────────────────────────────┘           │
│                   ▲                                                 │
│                   │                                                 │
│            APScheduler (daily poll / weekly summary / strava sync) │
└────────────────────────────────────────────────────────────────────┘
```

### Структура кода

```
ai_coach/
├── README.md                   # описание проекта для главной страницы GitHub
├── diplom_last_v/              # актуальная версия дипломного проекта
│   ├── app/
│   │   ├── __init__.py
│   │   ├── main.py             # ★ единая точка входа: бот + web + scheduler
│   │   ├── config.py           # конфиг из .env (fail-fast)
│   │
│   │   ├── bot/                # Telegram-бот (aiogram 3)
│   │   │   ├── main.py         #   build Bot + Dispatcher
│   │   │   ├── keyboards.py    #   reply / inline клавиатуры
│   │   │   ├── states.py       #   FSM (онбординг, опрос, журнал, настройки, заявки)
│   │   │   ├── middlewares.py  #   UserContextMiddleware (роль, профиль)
│   │   │   ├── utils.py        #   chunk_text, Telegram-форматирование, PlanWorkout
│   │   │   └── handlers/
│   │   │       ├── common.py
│   │   │       ├── athlete.py
│   │   │       ├── coach.py
│   │   │       ├── coach_athletes.py
│   │   │       ├── poll.py
│   │   │       ├── training_log.py
│   │   │       ├── payments.py
│   │   │       ├── strava.py
│   │   │       └── agent_chat.py
│   │
│   │   ├── core/               # Домен (LLM-агент, prompts, metrics)
│   │   ├── db/                 # SQLAlchemy models + repo
│   │   ├── integrations/       # Strava, Telegram Payments
│   │   ├── scheduler/          # APScheduler jobs
│   │   └── webapp/             # FastAPI + static dashboard
│   │
│   ├── description/            # объяснение кода для защиты
│   ├── tests/
│   │   └── test_core_metrics.py
│   ├── run.py                  # `python run.py` = python -m app.main
│   └── requirements.txt
│
└── .env                        # локальные секреты, не коммитить
```

---

## ⚙️ Переменные окружения (.env)

Нужно задать минимум:

```ini
# LLM (один из двух)
LLM_PROVIDER=groq                # или openrouter
GROQ_API_KEY=gsk_...

# Telegram
TELEGRAM_BOT_TOKEN=123:AA...
ADMIN_TELEGRAM_ID=123456789      # первый тренер (роль COACH назначится автоматически)

# PostgreSQL
DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/ai_coach
# SQLITE_FALLBACK=1              # включить, если нет Postgres (dev-режим, SQLite+aiosqlite)

# Strava (опционально)
STRAVA_CLIENT_ID=...
STRAVA_CLIENT_SECRET=...
STRAVA_REDIRECT_URI=http://localhost:8080/strava/callback

# Telegram Payments (опционально)
PAYMENTS_PROVIDER_TOKEN=...      # получить у @BotFather → Payments
PAYMENTS_CURRENCY=RUB

# Web Mini-App
WEBAPP_PUBLIC_URL=https://<ngrok-или-домен>   # нужен https для кнопки WebApp в TG
WEBAPP_PORT=8080

# Расписание
SCHEDULER_TIMEZONE=Europe/Moscow
DAILY_POLL_TIME=08:00
```

Для защиты удобно держать локальный `.env` вне коммита. Секреты и реальные токены в git не добавлять.

---

## 🚀 Запуск

### 1. Инсталляция зависимостей

```bash
cd diplom_last_v
python -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

### 2. Подготовка БД

**С PostgreSQL** (рекомендуется):

```bash
# быстрый старт через Docker
docker run --rm -d --name coach-pg \
  -e POSTGRES_PASSWORD=postgres -e POSTGRES_DB=ai_coach \
  -p 5432:5432 postgres:15
```

**Или** без Postgres, в режиме SQLite (dev):

```ini
# .env
SQLITE_FALLBACK=1
```

Таблицы создаются автоматически при старте (`init_db()`).

### 3. Запуск

```bash
cd diplom_last_v
python run.py
```

Запустятся одновременно:
- long polling Telegram-бота;
- FastAPI на `:8080` (с эндпоинтом дашборда и OAuth-callback Strava);
- APScheduler (ежедневные опросы + еженедельная сводка + sync Strava).

---

## 👨‍🏫 Сценарии

### Тренер
1. `/start` (с ID = `ADMIN_TELEGRAM_ID`) — автоматически получает роль COACH.
2. `/settings` — меняет бренд, лого, приветствие, цену подписки и видит уникальный `coach_key`.
3. `/method` или кнопка «📝 Методика» — загружает методику текстом или `.md/.txt`; агент придерживается её при генерации плана.
4. `/requests` — принимает или отклоняет заявки спортсменов, после принятия спортсмен получает welcome-message.
5. `/athletes` — интерактивные карточки спортсменов: планы, питание, журнал, самочувствие.
6. `/broadcast` — массовая рассылка, в том числе произвольный текст.
7. `/dashboard` — ссылка на WebApp-дашборд с графиками RPE.

### Спортсмен
1. `/start` → выбрать роль «спортсмен» → анкета: возраст, один из 4 видов спорта (бег, плавание, баскетбол, велосипед), уровень, цель, частота.
2. Кнопка «👨‍🏫 Тренер» или `/coach` → ввести `coach_key`; тренеру уйдёт заявка.
3. Кнопка «📋 План» или `/plan 2` → агент составляет план с учётом методики тренера; каждая тренировка сохраняется отдельной строкой `PlanWorkout`.
4. «🍎 Питание» или `/nutrition` → рекомендации сохраняются в `NutritionPlan`, чтобы тренер мог их посмотреть.
5. «💪 Самочувствие» или `/checkin` → inline-опрос (усталость/сон + заметка).
6. «📓 Журнал» или `/log` → спортсмен выбирает тренировку из плана и записывает факт выполнения, RPE и заметку.
7. «🔗 Strava» или `/strava` → OAuth, затем `/sync_strava` подтягивает активности в журнал и привязывает их к ближайшей запланированной тренировке.
8. «💳 Подписка» или `/subscribe` → Telegram Payments (ЮKassa/Stripe Test).
9. Любой текст = вопрос к ИИ-тренеру (с памятью последних 6 реплик).

---

## 🧪 Тесты

```bash
cd diplom_last_v
pytest tests/ -q
```

`tests/test_core_metrics.py` проверяет:
- чистые формулы wellness / ACWR / monotony;
- Telegram-форматирование Markdown-таблиц;
- разбор плана на `PlanWorkout`;
- лёгкие интеграционные сценарии БД: `coach_key`, заявки к тренеру, `PlanWorkout` + журнал, `NutritionPlan` и фильтр доступа тренера к спортсмену.

---

## 🛡 Безопасность и ограничения

- `.env` не редактируется и не коммитится. Секреты не пушим в git.
- При первом старте роль COACH получает только пользователь с Telegram ID из `ADMIN_TELEGRAM_ID`.
- В учебном MVP WebApp получает `tid=<telegram_id>` из Telegram WebApp или query-параметра. Endpoint карточки спортсмена проверяет, что этот `tid` принадлежит тренеру спортсмена. Для продакшна нужно добавить проверку `Telegram.WebApp.initData` HMAC-подписью.
- `init_db()` использует `Base.metadata.create_all` — в продакшне замените на Alembic-миграции.
- PDF-вывод удалён: планы и питание отправляются в Telegram как HTML-сообщения, Markdown-таблицы превращаются в читабельные списки.

---

## 🧬 Что важно показать на защите

| Блок | Где смотреть | Что объяснять |
|------|--------------|---------------|
| Ролевая модель и заявки | `diplom_last_v/app/db/models.py`, `diplom_last_v/app/bot/handlers/athlete.py`, `diplom_last_v/app/bot/handlers/coach.py` | `coach_key`, `CoachJoinRequest`, принятие спортсмена тренером |
| Генерация плана | `diplom_last_v/app/bot/handlers/athlete.py`, `diplom_last_v/app/bot/utils.py`, `diplom_last_v/app/db/repo.py` | полный текст плана + отдельные строки `PlanWorkout` |
| Журнал | `diplom_last_v/app/bot/handlers/training_log.py` | спортсмен выбирает тренировку из плана, запись получает `plan_workout_id` |
| Методика тренера | `diplom_last_v/app/core/prompts.py`, `diplom_last_v/app/bot/handlers/coach.py` | тренер загружает методику, агент использует её как контекст |
| Strava | `diplom_last_v/app/integrations/strava.py` | импорт активностей, дедупликация по `external_id`, привязка к ближайшей тренировке |
| WebApp | `diplom_last_v/app/webapp/server.py`, `diplom_last_v/app/webapp/static/app.js` | дашборд тренера и проверка доступа к карточкам спортсменов |

---

## 📜 Лицензия

MIT.

## 👤 Автор

Волошин Данила Александрович · 2026
