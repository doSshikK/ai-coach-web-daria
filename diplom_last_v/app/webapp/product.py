"""Автономный веб-кабинет тренера и спортсменов."""

import asyncio
from contextlib import asynccontextmanager
import csv
from datetime import date, datetime, time as clock_time, timedelta, timezone
import hashlib
import hmac
import io
import json
from pathlib import Path
import secrets
import psycopg
from psycopg.types.json import Jsonb
import time
import unicodedata
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, Form, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import AfterValidator, BaseModel, Field, StringConstraints, field_validator, model_validator
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.core.weekly import ModelUnavailable
from app.core import coach_agent
from app.core.coach_agent import build_report, verify_report_limits, DraftConstraintError, session_place
from app.core.groq_api import GroqRateLimited
from app.core.health_review import assess_health
from app.core.llm_settings import GROQ_BACKUP_MODELS, model_label
from app.core.exercise_catalog import (
    ACTIVITIES, BY_ID, CATALOG, EQUIPMENT, EXCLUSION_TEXT_LENGTH, GOALS, LEVELS, PLACES,
    exercise_exclusions, selected_places,
)
from app.core.training_profile import BODY_CIRCUMFERENCES, PRIMARY_GOAL_LENGTH, Circumference, TrainingProfile, profile_goal_fields
from app.core.training_program import ExerciseResult, ProgramContent, duration_target, materialize, validate_saved_prescription
from app.webapp import product_store as store
from app.webapp.athlete_summary import athlete_summary as summarize_athlete
from app.webapp.product_config import load_settings

HERE = Path(__file__).parent
COOKIE = "aicoach_session"
CSRF_COOKIE = "aicoach_csrf"
WEB_SETTINGS = load_settings()
CSRF_SECRET = WEB_SETTINGS.csrf_secret
SESSION_AGE = 7 * 24 * 60 * 60
INVITE_AGE = 24 * 60 * 60
MONTHS = ("янв.", "февр.", "марта", "апр.", "мая", "июня",
          "июля", "авг.", "сент.", "окт.", "нояб.", "дек.")
TABS = {"overview": "Обзор", "calendar": "Календарь", "plan": "План", "journal": "Журнал",
        "analysis": "Анализ", "intake": "Анкета"}
WEEKDAYS = ("Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс")
PRO_PLAN = {
    "code": "pro",
    "name": "AI Coach Pro",
    "price": 1490,
    "period_days": 30,
    "athlete_limit": 50,
    "included_ai_runs": 150,
    "extra_ai_runs": 100,
    "extra_ai_price": 490,
}
PLAN_POLICY_VERSION = 5
NOTICES = {
    "registered": "Кабинет тренера создан. Добавьте первого спортсмена.",
    "activated": "Кабинет спортсмена активирован.",
    "profile": "Карточка сохранена.",
    "invite_revoked": "Приглашение отозвано.",
    "training_paused": "Генерация тренировок на паузе.",
    "training_resumed": "Генерация тренировок снова доступна.",
    "athlete_deleted": "Спортсмен и данные его кабинета удалены.",
    "intake": "Анкета сохранена. Тренер может использовать её для подготовки плана.",
    "account_profile": "Профиль сохранён.",
    "coach_method": "Основная методика сохранена. Она будет учитываться для всех ваших спортсменов.",
    "password_changed": "Пароль изменён. Входы в этот аккаунт на других устройствах завершены.",
    "sessions_closed": "Другие входы в аккаунт завершены. На этом устройстве вы остались в системе.",
    "plan": "План обновлён.",
    "workout_template": "Шаблон сохранён.",
    "workout_draft": "Черновик тренировки сохранён.",
    "workout_sent": "Тренировка отправлена спортсмену.",
    "workout_archived": "Тренировка перенесена в архив.",
    "removed": "Тренировка удалена из плана.",
    "journal": "Тренировка записана в журнал.",
    "workout_report": "Отчёт о тренировке сохранён.",
    "workout_report_exists": "Отчёт об этой тренировке уже сохранён.",
    "checkin": "Самочувствие сохранено.",
    "measurements": "Замеры сохранены.",
    "analysis": "Анализ сохранён. Проверьте результат.",
    "ai_plan": "Результат сохранён. Проверьте его перед отправкой спортсмену.",
    "analysis_cached": "Открыт готовый черновик по этим данным. Проверьте и утвердите его либо измените условия запроса.",
    "report_cached": "Открыт сохранённый анализ по этим записям.",
    "existing_log": "Отчёт уже существует. Открыто редактирование; прежние данные пока сохранены.",
    "approved": "Решение подтверждено. Спортсмен видит актуальный план.",
    "declined": "Предложение отклонено.",
    "acknowledged": "Результат отмечен как просмотренный.",
}


@asynccontextmanager
async def lifespan(_app):
    store.initialize()
    yield


def csrf_signature(nonce: str) -> str:
    return hmac.new(CSRF_SECRET, nonce.encode(), hashlib.sha256).hexdigest()


def valid_csrf(request: Request) -> str:
    token = request.cookies.get(CSRF_COOKIE, "")
    nonce, _, signature = token.partition(".")
    if len(nonce) == 32 and len(signature) == 64 and signature.isascii() and hmac.compare_digest(
        csrf_signature(nonce), signature,
    ):
        return token
    return ""


async def check_csrf(request: Request):
    if request.method == "POST":
        expected = valid_csrf(request)
        token = (await request.form()).get("csrf", "")
        if not expected or not isinstance(token, str) or not token.isascii() or not hmac.compare_digest(expected, token):
            raise HTTPException(403, "Форма устарела. Откройте кабинет заново и повторите действие.")


app = FastAPI(
    title="AI Coach", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None,
    dependencies=[Depends(check_csrf)],
)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=list(WEB_SETTINGS.allowed_hosts))
app.mount("/static", StaticFiles(directory=HERE / "static" / "product"), name="product")
templates = Jinja2Templates(directory=str(HERE / "product_templates"))
templates.env.globals["coach_model"] = model_label
templates.env.globals.update(profile_goal_fields=profile_goal_fields,primary_goal_length=PRIMARY_GOAL_LENGTH,
                            training_levels=LEVELS,training_places=PLACES,selected_places=selected_places,
                            training_equipment=EQUIPMENT, training_activities=ACTIVITIES, exercise_exclusions=exercise_exclusions,
                            exclusion_text_length=EXCLUSION_TEXT_LENGTH,
                            body_circumferences=BODY_CIRCUMFERENCES,
                            measurement_labels=store.MEASUREMENT_LABELS,
                            exercise_catalog=CATALOG,exercise_by_id=BY_ID)
templates.env.globals["asset_versions"] = {
    filename: hashlib.sha256((HERE / "static" / "product" / filename).read_bytes()).hexdigest()[:12]
    for filename in ("product.css", "product.js", "theme.css", "theme.js")
}


def display_date(value: str) -> str:
    parsed = date.fromisoformat(value)
    return f"{parsed.day} {MONTHS[parsed.month - 1]}"


def display_timestamp(value: int) -> str:
    stamp = datetime.fromtimestamp(value, store.timezone())
    return f"{display_date(stamp.date().isoformat())}, {stamp:%H:%M}"


def week_offset_for(value: str) -> int:
    today = store.today()
    return (date.fromisoformat(value) - (today - timedelta(days=today.weekday()))).days // 7


def greeting_name(full_name: str) -> str:
    """Use a recognizable given name; ambiguous full names get a neutral greeting."""
    # Existing profiles contain both «Дарья Митцева» and «Митцева Дарья Сергеевна».
    # Do not assume the second word is always a given name.
    common_names = set("дарья мария анна алексей александр александра иван артём артем елена илья "
                       "дмитрий андрей михаил сергей максим николай пётр петр павел роман "
                       "екатерина ольга наталья наталия татьяна ирина марина полина алина "
                       "анастасия юлия виктория елизавета софия софья вероника валерия "
                       "кирилл денис никита владимир евгений евгения валентин валентина "
                       "константин галина ксения вера надежда любовь светлана игорь юрий".split())
    parts = full_name.split()
    recognized = [part for part in parts if part.casefold() in common_names]
    if len(recognized) == 1:
        return recognized[0]
    return ""


def analysis_presentation(row: dict, latest_hash: str, is_latest: bool, today: date) -> dict:
    data = row["result"]
    fresh = row["snapshot_hash"] == latest_hash
    has_changes = bool(data.get('draft_sessions') or data.get('draft_adjustments'))
    reason = title = message = ""
    if row["review"] == "pending":
        if not is_latest:
            reason, title = "superseded", "Предыдущий разбор"
            message = "Есть более новый разбор. Для решения откройте последний результат выше."
        elif not fresh:
            reason, title = "stale", "Разбор устарел"
            created_day = datetime.fromtimestamp(row["created_at"], store.timezone()).date()
            message = ("Наступил новый день: изменились периоды журнала и планирования. "
                       "Обновите разбор по данным на сегодня." if created_day != today else
                       "Журнал, план или настройки спортсмена изменились после этого разбора. "
                       "Обновите разбор перед утверждением.")
        elif data['status'] == 'draft_ready' and data.get('health_review') and not data.get('goal_checked'):
            reason, title = 'method', 'Нужно пересобрать черновик'
            message = 'Обновите черновик, чтобы проверить основную часть по цели спортсмена.'
        elif has_changes and data["status"] == "draft_ready" and data.get("method_check", {}).get("status") not in ('passed', 'manual'):
            reason, title = "method", "Нужна проверка методики"
            message = "Повторите разбор: этому черновику нужна дополнительная проверка методики перед утверждением."
        elif data.get("kind") == "plan" and data["status"] == "needs_input" and (
            {"training_log", "wellbeing_log", "coach_method"} & set(data.get("missing_fields", []))
        ):
            reason, title = "plan_requirements", "Условия составления плана обновились"
            message = "Первый черновик можно составить по анкете. Запустите составление плана снова."
    return {**dict(row), "payload": data, "fresh": fresh, "is_latest": is_latest,
            "can_approve": has_changes and row["review"] == "pending" and data["status"] == "draft_ready" and not reason,
            "blocked_reason": reason, "blocked_title": title, "blocked_message": message,
            "refresh_mode": "single" if data.get("single_workout") else "plan" if data.get("kind") == "plan" else "analysis"}


templates.env.filters.update(day=display_date, stamp=display_timestamp, week_offset=week_offset_for)
templates.env.filters["given_name"] = greeting_name
templates.env.globals["workspace_date"] = lambda: f"{WEEKDAYS[store.today().weekday()]}, {display_date(store.today().isoformat())}"


def db_connection():
    try:
        with store.connection() as db:
            yield db
    except psycopg.OperationalError:
        raise HTTPException(503, "PostgreSQL недоступен. Проверьте, что служба базы запущена.") from None


DB = Annotated[psycopg.Connection, Depends(db_connection)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Detail = Annotated[str, StringConstraints(strip_whitespace=True, max_length=800)]
Rating = Annotated[int, Field(ge=1, le=10)]
Minutes = Annotated[int, Field(ge=1, le=600)]


def full_name(value: str) -> str:
    value = unicodedata.normalize("NFC", " ".join(value.split()))
    if len(value.split()) < 2:
        raise ValueError("Укажите фамилию и имя полностью. Отчество — при наличии.")
    for part in value.split():
        letters = part.replace("-", "").replace("'", "").replace("’", "")
        if not letters or not all(char.isalpha() or unicodedata.category(char).startswith("M") for char in letters):
            raise ValueError("В ФИО допустимы буквы, пробелы, дефисы и апострофы.")
    return value


FullName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=150), AfterValidator(full_name)]


class AccountProfileForm(BaseModel):
    name: FullName


class CoachMethodForm(BaseModel):
    coach_method: Annotated[str, StringConstraints(strip_whitespace=True, max_length=4000)] = ""


class PasswordChangeForm(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=8, max_length=128)
    confirm_password: str = Field(min_length=8, max_length=128)

    @model_validator(mode="after")
    def matching_passwords(self):
        if self.new_password != self.confirm_password:
            raise ValueError("Новый пароль и его подтверждение не совпадают.")
        if self.new_password == self.current_password:
            raise ValueError("Новый пароль должен отличаться от текущего.")
        if self.new_password.isspace():
            raise ValueError("Пароль не может состоять только из пробелов.")
        return self


class Credentials(BaseModel):
    login: Annotated[str, StringConstraints(
        strip_whitespace=True, to_lower=True, min_length=3, max_length=40, pattern=r"^[a-zA-Z0-9_.-]+$",
    )]
    password: str = Field(min_length=8, max_length=128)


class LoginForm(Credentials):
    role: Literal["coach", "athlete"] | None = None


class RegistrationForm(Credentials):
    name: FullName


class ActivationForm(Credentials):
    name: FullName
    code: Annotated[str, StringConstraints(strip_whitespace=True, min_length=12, max_length=80)]


class AthleteIntakeForm(TrainingProfile):
    model_config = {'extra':'ignore'}
    goal: Annotated[str, StringConstraints(strip_whitespace=True, max_length=220)] = ''
    age: int | None = Field(default=None, ge=14, le=90)
    weight_kg: float | None = Field(default=None, ge=30, le=250, allow_inf_nan=False)

    def profile_data(self, existing=None):
        if not (self.primary_goal or self.level or self.place or self.places or self.limitations
                or self.age or self.height_cm or self.weight_kg or self.sex
                or any(getattr(self, field) for field in BODY_CIRCUMFERENCES)):
            return {}
        profile = {key: getattr(self, key) for key in TrainingProfile.model_fields}
        previous = existing.get('training_profile', {}) if existing else {}
        if (previous.get('primary_goal') in GOALS
                and (previous['primary_goal'] != 'other' or previous.get('primary_goal_text'))
                and self.primary_goal == 'other'
                and self.primary_goal_text.splitlines() == profile_goal_fields(existing)[0].splitlines()):
            # Keep the older exercise coverage checks when the coach leaves the goals intact.
            profile.update(
                primary_goal=previous['primary_goal'],
                primary_goal_text=previous.get('primary_goal_text', ''),
                secondary_goals=previous.get('secondary_goals', []),
                additional_goals_text=previous.get('additional_goals_text', ''),
            )
        return profile

    @field_validator("places", mode="before")
    @classmethod
    def selected_place_values(cls, value):
        # An empty option marks a submission from the checkbox group, even if none are checked.
        if isinstance(value, list):
            return [place for place in value if place != '']
        return value

    @model_validator(mode="after")
    def complete_intake(self):
        self.goal_outcome = self.goal_outcome or self.goal
        if self.primary_goal=='other' and not self.primary_goal_text:
            raise ValueError('Опишите свою основную цель.')
        if self.activity=='other' and not self.activity_description:
            raise ValueError('Укажите направление занятий своими словами.')
        if self.places == []:
            raise ValueError('Отметьте хотя бы одно место занятий.')
        places = self.places if self.places is not None else [self.place]
        if 'other' in places and not self.place_description:
            raise ValueError('Опишите место занятий.')
        if self.places is not None:
            self.place = ''
            if 'other' not in places:
                self.place_description = ''
        self.goal = self.goal_outcome or (
            self.primary_goal_text if self.primary_goal == 'other' else GOALS.get(self.primary_goal, '')
        )
        return self


class ProfileForm(AthleteIntakeForm):
    name: FullName
    create_invitation: bool = False
    sport: Name = "Тренировки"
    fatigue_limit: Rating = 8
    sleep_limit: Rating = 4
    training_context: Annotated[str, StringConstraints(strip_whitespace=True, max_length=1600)] = ""
    coach_method: Annotated[str, StringConstraints(strip_whitespace=True, max_length=2400)] = ""
    sessions_per_week: int = Field(default=3, ge=1, le=7)
    session_minutes: Minutes = 45
    ai_session_limit: Minutes | None = None
    min_rest_days: int = Field(default=0, ge=0, le=6)

    def sport_label(self):
        if self.activity == 'auto' or not self.profile_data():
            return self.sport
        return self.activity_description if self.activity == 'other' else ACTIVITIES[self.activity]

    @field_validator("ai_session_limit", mode="before")
    @classmethod
    def empty_limit(cls, value):
        return None if value == "" else value

    @model_validator(mode="after")
    def compatible_limits(self):
        if self.ai_session_limit and self.ai_session_limit > self.session_minutes:
            raise ValueError("Максимальная длительность не должна превышать доступное время занятия.")
        if (self.sessions_per_week - 1) * (self.min_rest_days + 1) > 6:
            raise ValueError("Столько занятий с указанными днями отдыха не помещается в 7 дней.")
        return self


class WorkoutForm(BaseModel):
    day: date
    draft: bool = False
    title: Title
    minutes: Minutes
    instructions: Annotated[str,StringConstraints(strip_whitespace=True,max_length=6000)] = ""
    prescription_json: Annotated[str,StringConstraints(max_length=18000)] = ""
    prescription_focus: Annotated[str,StringConstraints(max_length=160)] = ""
    recovery_title: Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)] = ""
    recovery_minutes: Minutes | None = None
    recovery_instructions: Detail = ""

    @field_validator("recovery_minutes", mode="before")
    @classmethod
    def empty_minutes(cls, value):
        return None if value == "" else value

    @model_validator(mode="after")
    def validate_recovery(self):
        if bool(self.recovery_title) != (self.recovery_minutes is not None):
            raise ValueError("Укажите и название, и длительность варианта восстановления.")
        if self.recovery_minutes is not None and self.recovery_minutes > self.minutes:
            raise ValueError("Длительность восстановления не должна превышать длительность занятия.")
        return self

    def fields(self) -> tuple:
        return (self.day.isoformat(), self.title, self.minutes, self.instructions,
                self.recovery_title, self.recovery_minutes, self.recovery_instructions)


class DraftSessionForm(BaseModel):
    session_date: date | None = None
    day: date | None = None
    title: Title | None = None
    remove: bool = False
    prescription_json: Annotated[str, StringConstraints(max_length=18000)] = ''
    prescription_focus: Annotated[str, StringConstraints(max_length=160)] = ''


class WellbeingDetails(BaseModel):
    has_pain: bool = False
    pain: Detail = ""
    pain_location: Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)] = ""
    pain_intensity: Rating | None = None
    pulse: Annotated[int, Field(ge=1, le=300)] | None = None

    @field_validator("pain_intensity", "pulse", mode="before")
    @classmethod
    def empty_measurement(cls, value):
        return None if value == "" else value


class JournalForm(WellbeingDetails):
    day: date
    workout_id: int | None = None
    title: Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)] = ""
    status: Literal["Выполнено", "Частично", "Пропущено"]
    rpe: int | None = Field(default=None, ge=0, le=10)
    notes: Detail = ""
    log_id: int | None = Field(default=None, ge=1)
    submission_key: Annotated[str, StringConstraints(min_length=16, max_length=80)] | None = None
    exercise_results: Annotated[str,StringConstraints(max_length=10000)] = "[]"
    from_plan: bool = False
    fatigue: Rating | None = None
    sleep_quality: Rating | None = None

    @field_validator("workout_id", "rpe", "log_id", "submission_key", "fatigue", "sleep_quality", mode="before")
    @classmethod
    def empty_number(cls, value):
        return None if value == "" else value

    @model_validator(mode="after")
    def validate_entry(self):
        if (self.status != "Пропущено" and self.rpe is None) or (self.workout_id is None and not self.title):
            raise ValueError("Укажите тренировку и усилие для выполненного занятия.")
        if self.from_plan and (self.workout_id is None or self.log_id is not None):
            raise ValueError("Для отчёта из плана выберите назначенную тренировку.")
        if any((self.fatigue, self.sleep_quality, self.has_pain, self.pain, self.pain_location, self.pain_intensity, self.pulse)) and (
            self.fatigue is None or self.sleep_quality is None
        ):
            raise ValueError("Для отметки самочувствия укажите усталость и качество сна.")
        return self


class CheckinForm(WellbeingDetails):
    day: date
    fatigue: Rating
    sleep_quality: Rating


class MeasurementForm(BaseModel):
    day: date
    weight_kg: float | None = Field(default=None, ge=30, le=250, allow_inf_nan=False)
    chest_cm: Circumference | None = None
    waist_cm: Circumference | None = None
    hips_cm: Circumference | None = None
    upper_arm_cm: Circumference | None = None
    thigh_cm: Circumference | None = None
    calf_cm: Circumference | None = None

    @field_validator(*store.MEASUREMENT_LABELS, mode="before")
    @classmethod
    def decimal_measurement(cls, value):
        if isinstance(value, str):
            return value.replace(",", ".") if value.strip() else None
        return value


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def password_hash(password: str, salt: bytes | None = None) -> str:
    salt = secrets.token_bytes(16) if salt is None else salt
    hashed = hashlib.scrypt(password.encode(), salt=salt, n=2**15, r=8, p=1, maxmem=64 * 1024**2)
    return salt.hex() + ":" + hashed.hex()


DUMMY_HASH = password_hash("fixed-placeholder-for-verification")


def render(request: Request, template: str, status: int = 200, **context):
    return templates.TemplateResponse(
        request=request, name=template, status_code=status,
        context={"notice": NOTICES.get(request.query_params.get("notice")), "csrf": request.state.csrf, **context},
    )


def redirect(path: str, notice: str | None = None) -> RedirectResponse:
    path, separator, fragment = path.partition("#")
    if notice:
        path += ("&" if "?" in path else "?") + "notice=" + notice
    if separator:
        path += "#" + fragment
    return RedirectResponse(path, status_code=303)


def profile_url(athlete: int, tab: str = "overview") -> str:
    return f"/athletes/{athlete}?tab={tab}"


def current_account(request: Request, db: DB) -> dict | None:
    token = request.cookies.get(COOKIE, "")
    if not token or len(token) > 128:
        return None
    return db.execute(
        """SELECT a.id, a.name, a.role, a.athlete_id, a.login, a.coach_method FROM access_sessions AS s
           JOIN accounts AS a ON a.id = s.account_id WHERE s.token_hash = %s AND s.expires > %s""",
        (digest(token), int(time.time())),
    ).fetchone()


Account = Annotated[dict | None, Depends(current_account)]


def require(account: dict | None, role: str | None = None) -> dict:
    if account is None:
        raise HTTPException(401)
    if role and account["role"] != role:
        raise HTTPException(403, "Это действие доступно тренеру или спортсмену в его собственном кабинете.")
    return account


def athlete_for(db: psycopg.Connection, account: dict | None, athlete_id: int) -> dict:
    identity = require(account)
    if identity["role"] == "athlete" and identity["athlete_id"] != athlete_id:
        raise HTTPException(404, "Карточка спортсмена не найдена.")
    athlete = db.execute(
        """SELECT a.*, EXISTS(SELECT 1 FROM accounts WHERE athlete_id = a.id) AS active
           FROM athletes AS a WHERE a.id = %s""", (athlete_id,),
    ).fetchone()
    if athlete is None or (identity["role"] == "coach" and athlete["coach_account_id"] != identity["id"]):
        raise HTTPException(404, "Карточка спортсмена не найдена.")
    return athlete


def sign_in(request: Request, db: psycopg.Connection, account_id: int, notice: str | None = None):
    token = secrets.token_urlsafe(32)
    now = int(time.time())
    previous = request.cookies.get(COOKIE, "")
    with store.write(db):
        # A concurrent athlete deletion must finish before an otherwise valid login can start a session.
        account = db.execute("SELECT id FROM accounts WHERE id = %s FOR KEY SHARE", (account_id,)).fetchone()
        if account is None:
            raise HTTPException(401)
        db.execute("DELETE FROM access_sessions WHERE expires <= %s OR token_hash = %s", (now, digest(previous)))
        db.execute(
            "INSERT INTO access_sessions VALUES (%s, %s, %s)", (digest(token), account_id, now + SESSION_AGE),
        )
    response = redirect("/", notice)
    response.set_cookie(
        COOKIE, token, max_age=SESSION_AGE, httponly=True, samesite="strict",
        secure=WEB_SETTINGS.production or request.url.scheme == "https",
    )
    return response


@app.middleware("http")
async def browser_protection(request: Request, call_next):
    token = valid_csrf(request)
    if not token:
        nonce = secrets.token_hex(16)
        request.state.csrf = f"{nonce}.{csrf_signature(nonce)}"
    else:
        request.state.csrf = token
    response = await call_next(request)
    if not token and not request.url.path.startswith("/static/"):
        response.set_cookie(
            CSRF_COOKIE, request.state.csrf, httponly=True, samesite="strict",
            secure=WEB_SETTINGS.production or request.url.scheme == "https",
        )
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
        "base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
    )
    if request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-cache"
    else:
        response.headers["Cache-Control"] = "no-store"
    return response


@app.exception_handler(HTTPException)
async def page_error(request: Request, exc: HTTPException):
    if exc.status_code == 401:
        return redirect("/login")
    return render(request, "error.html", exc.status_code, message=exc.detail)


@app.exception_handler(RequestValidationError)
async def invalid_form(request: Request, exc: RequestValidationError):
    labels = {"name": "ФИО", "login": "Логин", "password": "Пароль", "day": "Дата",
              "title": "Название", "sport": "Вид спорта", "goal": "Цель", "minutes": "Длительность, мин",
              "session_minutes": "Минуты за занятие", "sessions_per_week": "Занятий в неделю",
              "ai_session_limit": "Максимальная длительность занятия", "min_rest_days": "Дни отдыха",
              "rpe": "Усилие RPE", "fatigue": "Усталость", "sleep_quality": "Качество сна",
              "notes": "Заметки", "pain": "Комментарий о боли", "code": "Код приглашения",
              "coach_method": "Методика тренера", "request_notes": "Дополнительные указания",
              "current_password": "Текущий пароль", "new_password": "Новый пароль",
              "confirm_password": "Повтор нового пароля", "primary_goal": "Основная цель",
              "secondary_goals": "Дополнительные цели", "level": "Уровень подготовки",
              "place": "Места занятий", "places": "Места занятий", "equipment": "Оборудование", "limitations": "Ограничения",
              "baseline": "Исходные возможности", "preferences": "Предпочтения",
              "primary_goal_text": "Основная цель", "goal_outcome": "Какой результат и к какому сроку",
              "additional_goals_text": "Другие задачи",
              "equipment_description":"Доступный инвентарь", "activity_description":"Направление занятий",
              "excluded_exercises": "Исключить из программы",
              "age": "Возраст", "height_cm": "Рост", "weight_kg": "Вес", "sex": "Пол",
              **{key: f"Обхват · {label.lower()}" for key, label in BODY_CIRCUMFERENCES.items()},
              "place_description":"Место занятий", "pace_distance_m":"Известная дистанция",
              "pace_seconds":"Время прохождения дистанции", "continuous_distance_m":"Дистанция без остановки",
              "distance_step_m":"Шаг дистанции", "swim_pace_seconds_100m": "Темп на 100 м", "swim_continuous_m": "Непрерывная дистанция"}
    messages = []
    for error in exc.errors():
        if 'secondary_goals' in error['loc'] and error['type']=='too_long':
            messages.append('Выберите не более трёх дополнительных целей.')
            continue
        if error["type"] == "value_error":
            messages.append(str(error["ctx"]["error"]))
            continue
        field = str(error["loc"][-1])
        context = error.get("ctx", {})
        rule = {"missing": "заполните поле", "int_parsing": "введите целое число",
                "date_from_datetime_parsing": "укажите дату в формате ГГГГ-ММ-ДД"}.get(error["type"])
        for key, text in (("ge", "не меньше"), ("le", "не больше"), ("min_length", "минимум символов:"), ("max_length", "максимум символов:")):
            if key in context:
                rule = f"{text} {context[key]}"
        messages.append(f"{labels.get(field, 'Поле формы')}: {rule or 'проверьте допустимое значение'}.")
    message = " ".join(dict.fromkeys(messages))
    if request.url.path in ("/profile", "/account/password"):
        with store.connection() as db:
            account = current_account(request, db)
            if account and (request.url.path != "/profile" or account["role"] == "coach"):
                error_key = "profile_error" if request.url.path == "/profile" else "password_error"
                return render_settings(request, db, account, 422, **{error_key: message})
    return render(request, "error.html", 422, message=message)


@app.get("/health/ready")
def readiness(db: DB):
    db.execute("SELECT 1")
    from app.core.llm_settings import settings
    config=settings()
    return {"app":"ai-coach","database":"postgresql","ai_provider":config.provider,"model":config.model}


@app.get("/")
def home(request: Request, db: DB, account: Account,
         view: Literal["overview", "team", "schedule", "assistant"] = "overview",
         week: Annotated[int, Query(ge=-52, le=52)] = 0):
    if account is None:
        return render(request, "welcome.html", account=None, landing=True)
    if account["role"] == "athlete":
        notice = request.query_params.get("notice")
        tab = "intake" if notice == "activated" else "overview"
        return redirect(profile_url(account["athlete_id"], tab), notice if notice in NOTICES else None)
    today = store.today()
    dashboard = store.coach_dashboard(db, account["id"], today)
    calendar = store.coach_calendar(db, account["id"], today-timedelta(days=today.weekday())+timedelta(weeks=week)) if view == "schedule" else []
    return render(request, "team.html", account=account, today=today.isoformat(),
                  today_label=f"{WEEKDAYS[today.weekday()]}, {display_date(today.isoformat())}",
                  view=view, calendar=calendar, week_offset=week, weekdays=WEEKDAYS, **dashboard)


@app.get("/welcome")
def welcome_page(request: Request):
    return render(request, "welcome.html", account=None, landing=True)


def render_settings(request: Request, db: psycopg.Connection, account: dict, status: int = 200, **errors):
    other_sessions = db.execute(
        "SELECT COUNT(*) AS n FROM access_sessions WHERE account_id=%s AND token_hash<>%s AND expires>%s",
        (account["id"], digest(request.cookies.get(COOKIE, "")), int(time.time())),
    ).fetchone()["n"]
    return render(request, "settings.html", status, account=account, other_sessions=other_sessions, **errors)


@app.get("/settings")
def settings_page(request: Request, db: DB, account: Account):
    require(account)
    return render_settings(request, db, account)


@app.get("/profile")
def coach_profile(account: Account):
    require(account, "coach")
    return redirect("/settings")


@app.get("/account")
def account_settings(account: Account):
    require(account)
    return redirect("/settings")


@app.post("/settings/sessions/close")
def close_other_sessions(request: Request, db: DB, account: Account):
    require(account)
    with store.write(db):
        db.execute("DELETE FROM access_sessions WHERE account_id=%s AND token_hash<>%s",
                   (account["id"], digest(request.cookies.get(COOKIE, ""))))
    return redirect("/settings#sessions-settings", "sessions_closed")


@app.get("/subscription")
def subscription_page(request: Request, account: Account):
    require(account)
    if account["role"] != "coach":
        return redirect("/account")
    return render(request, "subscription.html", account=account, pro_plan=PRO_PLAN)


@app.get("/subscription/checkout")
def subscription_checkout(request: Request, account: Account, plan: Literal["pro"] = "pro"):
    require(account)
    if account["role"] != "coach":
        return redirect("/account")
    # A quote is read-only. No subscription is granted without a confirmed payment.
    return render(request, "checkout.html", account=account, pro_plan=PRO_PLAN)


@app.post("/subscription/demo")
def change_demo_subscription(account: Account):
    require(account, "coach")
    raise HTTPException(410, "Выберите тариф в разделе «Подписка» и откройте оформление заказа.")


@app.post("/account/password")
def change_password(request: Request, form: Annotated[PasswordChangeForm, Form()], db: DB, account: Account):
    require(account)
    with store.write(db):
        stored = db.execute("SELECT password_hash FROM accounts WHERE id=%s FOR UPDATE", (account["id"],)).fetchone()
        expected = stored["password_hash"]
        actual = password_hash(form.current_password, bytes.fromhex(expected.split(":", 1)[0]))
        if not hmac.compare_digest(actual, expected):
            return render_settings(request, db, account, 400, password_error="Текущий пароль указан неверно.")
        db.execute("UPDATE accounts SET password_hash=%s WHERE id=%s", (password_hash(form.new_password), account["id"]))
        db.execute("DELETE FROM access_sessions WHERE account_id=%s AND token_hash<>%s",
                   (account["id"], digest(request.cookies.get(COOKIE, ""))))
    return redirect("/settings#password-settings", "password_changed")


@app.post("/profile")
def save_coach_profile(form: Annotated[AccountProfileForm, Form()], db: DB, account: Account):
    require(account, "coach")
    with store.write(db):
        db.execute("UPDATE accounts SET name = %s WHERE id = %s", (form.name, account["id"]))
    return redirect("/settings#profile-settings", "account_profile")


@app.post("/settings/coach-method")
def save_coach_method(form: Annotated[CoachMethodForm, Form()], db: DB, account: Account):
    require(account, "coach")
    with store.write(db):
        db.execute("UPDATE accounts SET coach_method=%s WHERE id=%s AND role='coach'",
                   (form.coach_method, account["id"]))
    return redirect("/settings#method-settings", "coach_method")


@app.get("/setup")
def setup_page():
    return redirect("/register")


@app.get("/register")
def registration_page(request: Request, account: Account):
    return redirect("/") if account else render(request, "auth.html", mode="register", role="coach")


@app.post("/setup")
@app.post("/register")
def register(request: Request, form: Annotated[RegistrationForm, Form()], db: DB):
    hashed = password_hash(form.password)
    try:
        with store.write(db):
            account = db.execute(
                "INSERT INTO accounts (login, password_hash, name, role) VALUES (%s, %s, %s, 'coach') RETURNING id",
                (form.login, hashed, form.name),
            ).fetchone()["id"]
    except psycopg.IntegrityError:
        return render(
            request, "auth.html", 409, mode="register", role="coach",
            error="Этот логин уже занят. Выберите другой или войдите в свой аккаунт.",
            values={"login": form.login, "name": form.name},
        )
    return sign_in(request, db, account, "registered")


@app.get("/login")
def login_page(request: Request, account: Account, role: Literal["coach", "athlete"] = "coach"):
    return redirect("/") if account else render(request, "auth.html", mode="login", role=role)


@app.post("/login")
def login(request: Request, form: Annotated[LoginForm, Form()], db: DB):
    account = db.execute("SELECT id, password_hash, role FROM accounts WHERE login = %s", (form.login,)).fetchone()
    expected = account["password_hash"] if account else DUMMY_HASH
    actual = password_hash(form.password, bytes.fromhex(expected.split(":", 1)[0]))
    if not (hmac.compare_digest(actual, expected) and account and (form.role is None or account["role"] == form.role)):
        return render(
            request, "auth.html", 401, mode="login", role=form.role or "coach",
            error="Проверьте логин, пароль и выбранную роль.", values={"login": form.login},
        )
    return sign_in(request, db, account["id"])


@app.get("/logout")
def logout_confirmation(request: Request, account: Account):
    if account is None:
        return redirect("/")
    return render(request, "logout.html", account=account)


@app.post("/logout")
def logout(request: Request, db: DB, account: Account, confirm: Annotated[str, Form()] = ""):
    if account is None:
        return redirect("/")
    if confirm != "yes":
        return render(request, "logout.html", account=account)
    with store.write(db):
        db.execute("DELETE FROM access_sessions WHERE token_hash = %s", (digest(request.cookies.get(COOKIE, "")),))
    response = redirect("/")
    response.delete_cookie(COOKIE)
    return response


@app.get("/activate")
def activation_page(request: Request):
    return render(request, "auth.html", mode="activate", role="athlete")


@app.post("/activate")
def activate(request: Request, form: Annotated[ActivationForm, Form()], db: DB):
    hashed = password_hash(form.password)
    try:
        with store.write(db):
            athlete = db.execute(
                "SELECT id, name FROM athletes WHERE invite_hash = %s AND invite_expires > %s FOR UPDATE",
                (digest(form.code), int(time.time())),
            ).fetchone()
            if athlete is None:
                return render(
                    request, "auth.html", 400, mode="activate", role="athlete",
                    error="Код недействителен, истёк или уже использован. Попросите тренера выдать новый.",
                    values={"login": form.login, "name": form.name},
                )
            account = db.execute(
                """INSERT INTO accounts (login, password_hash, name, role, athlete_id)
                   VALUES (%s, %s, %s, 'athlete', %s) RETURNING id""",
                (form.login, hashed, form.name, athlete["id"]),
            ).fetchone()["id"]
            db.execute("UPDATE athletes SET name = %s, invite_hash = NULL, invite_expires = NULL WHERE id = %s", (form.name, athlete["id"]))
    except psycopg.IntegrityError:
        return render(
            request, "auth.html", 409, mode="activate", role="athlete",
            error="Логин занят. Выберите другой.", values={"login": form.login, "name": form.name},
        )
    return sign_in(request, db, account, "activated")


@app.post("/athletes")
def add_athlete(request: Request, form: Annotated[ProfileForm, Form()], db: DB, account: Account):
    coach = require(account, "coach")
    profile = form.profile_data()
    with store.write(db):
        athlete_id = db.execute(
            """INSERT INTO athletes (name, sport, goal, fatigue_limit, sleep_limit, coach_account_id,
                                    training_context, coach_method, sessions_per_week, session_minutes,
                                    ai_session_limit, min_rest_days, training_profile)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
            (form.name, form.sport_label(), form.goal, form.fatigue_limit, form.sleep_limit, coach["id"],
             form.training_context, form.coach_method, form.sessions_per_week, form.session_minutes,
             form.ai_session_limit, form.min_rest_days, Jsonb(profile)),
        ).fetchone()["id"]
        if any(profile.get(key) is not None for key in ('weight_kg', *BODY_CIRCUMFERENCES)):
            store.record_intake_change(db, {'id': athlete_id}, coach['role'])
        if form.create_invitation:
            code = issue_invitation(db, athlete_id)
    if form.create_invitation:
        return show_invitation(request, db, coach, athlete_id, code)
    return redirect(profile_url(athlete_id), "profile")


@app.get("/athletes/new")
def new_athlete(request: Request, account: Account):
    require(account, "coach")
    return render(request, "new_athlete.html", account=account)


@app.get("/athletes/{athlete_id}/delete")
def delete_athlete_confirmation(request: Request, athlete_id: int, db: DB, account: Account):
    require(account, "coach")
    athlete = athlete_for(db, account, athlete_id)
    return render(request, "delete_athlete.html", account=account, athlete=athlete)


@app.post("/athletes/{athlete_id}/delete")
def delete_athlete(
    request: Request, athlete_id: int, db: DB, account: Account, confirm: Annotated[str, Form()] = "",
):
    coach = require(account, "coach")
    if confirm != "yes":
        return delete_athlete_confirmation(request, athlete_id, db, coach)
    if not store.remove_athlete(db, athlete_id, coach["id"]):
        raise HTTPException(404, "Карточка спортсмена не найдена.")
    return redirect("/?view=team", "athlete_deleted")


@app.post("/athletes/{athlete_id}/profile")
def update_profile(athlete_id: int, form: Annotated[ProfileForm, Form()], db: DB, account: Account):
    require(account, "coach")
    with store.write(db, athlete_id):
        existing = athlete_for(db, account, athlete_id)
        if not form.goal:
            raise HTTPException(422, "Укажите основную цель спортсмена.")
        db.execute(
            """UPDATE athletes SET name = %s, sport = %s, goal = %s, fatigue_limit = %s, sleep_limit = %s,
               training_context = %s, coach_method = %s, sessions_per_week = %s, session_minutes = %s,
               ai_session_limit = %s, min_rest_days = %s, training_profile = %s WHERE id = %s""",
            (form.name, form.sport_label(), form.goal, form.fatigue_limit, form.sleep_limit,
             form.training_context, form.coach_method, form.sessions_per_week, form.session_minutes,
             form.ai_session_limit, form.min_rest_days, Jsonb(form.profile_data(existing) or existing.get('training_profile',{})), athlete_id),
        )
        db.execute("UPDATE accounts SET name = %s WHERE athlete_id = %s", (form.name, athlete_id))
        store.record_intake_change(db, existing, account["role"])
    return redirect(profile_url(athlete_id), "profile")


@app.post("/athletes/{athlete_id}/intake")
def update_intake(athlete_id: int, form: Annotated[AthleteIntakeForm, Form()], db: DB, account: Account):
    require(account, "athlete")
    if account["athlete_id"] != athlete_id:
        raise HTTPException(404, "Карточка спортсмена не найдена.")
    with store.write(db, athlete_id):
        existing = athlete_for(db, account, athlete_id)
        profile = form.profile_data(existing)
        if not form.goal or not profile:
            raise HTTPException(422, "Укажите свою основную цель.")
        db.execute(
            "UPDATE athletes SET goal = %s, training_profile = %s WHERE id = %s",
            (form.goal, Jsonb(profile), athlete_id),
        )
        store.record_intake_change(db, existing, account["role"])
    return redirect(profile_url(athlete_id, "intake"), "intake")


@app.post("/athletes/{athlete_id}/measurements")
def add_measurements(athlete_id: int, form: Annotated[MeasurementForm, Form()], db: DB, account: Account):
    require(account, "athlete")
    check_log_date(form.day)
    metrics = form.model_dump(exclude={"day"}, exclude_none=True)
    if not metrics:
        raise HTTPException(422, "Введите хотя бы один замер.")
    with store.write(db, athlete_id):
        athlete = athlete_for(db, account, athlete_id)
        store.save_measurements(db, athlete, form.day, metrics)
    return redirect(profile_url(athlete_id, "journal") + "#measurements", "measurements")


@app.get('/exercises')
def exercises_page(request: Request, account: Account):
    require(account,'coach')
    return render(request,'exercises.html',account=account)


def issue_invitation(db, athlete_id: int) -> str:
    code = secrets.token_urlsafe(18)
    db.execute("UPDATE athletes SET invite_hash = %s, invite_expires = %s WHERE id = %s",
               (digest(code), int(time.time()) + INVITE_AGE, athlete_id))
    return code


def show_invitation(request, db, account, athlete_id, code):
    athlete = athlete_for(db, account, athlete_id)
    url = str(request.url.replace(path='/activate', query=''))
    return render(request, 'invite.html', account=account, athlete=athlete, code=code, url=url)


@app.post("/athletes/{athlete_id}/invite")
def invite(request: Request, athlete_id: int, db: DB, account: Account):
    require(account, "coach")
    with store.write(db, athlete_id):
        athlete_for(db, account, athlete_id)
        # Activation locks the same row before creating the account.
        db.execute("SELECT id FROM athletes WHERE id = %s FOR UPDATE", (athlete_id,))
        if db.execute("SELECT 1 FROM accounts WHERE athlete_id = %s", (athlete_id,)).fetchone():
            raise HTTPException(409, "Кабинет этого спортсмена уже активирован.")
        code = issue_invitation(db, athlete_id)
    return show_invitation(request, db, account, athlete_id, code)


@app.post("/athletes/{athlete_id}/invite/revoke")
def revoke_invitation(athlete_id: int, db: DB, account: Account):
    require(account, "coach")
    with store.write(db, athlete_id):
        athlete_for(db, account, athlete_id)
        db.execute(
            "UPDATE athletes SET invite_hash = NULL, invite_expires = NULL WHERE id = %s", (athlete_id,),
        )
    return redirect(profile_url(athlete_id), "invite_revoked")


@app.post("/athletes/{athlete_id}/pause")
def pause_training(athlete_id: int, db: DB, account: Account, paused: Annotated[bool, Form()]):
    require(account, "coach")
    with store.write(db, athlete_id):
        athlete_for(db, account, athlete_id)
        db.execute("UPDATE athletes SET training_paused = %s WHERE id = %s", (paused, athlete_id))
    return redirect(profile_url(athlete_id), "training_paused" if paused else "training_resumed")


@app.get("/athletes/{athlete_id}")
def athlete_page(
    request: Request, athlete_id: int, db: DB, account: Account,
    tab: Literal["overview", "calendar", "plan", "journal", "analysis", "intake"] = "overview",
    week: Annotated[int, Query(ge=-52, le=52)] = 0,
    day: date | None = None,
    planned: int | None = None,
    edit_log: int | None = None,
    checkin_day: date | None = None,
    summary_days: Literal["7", "30", "90"] = "30",
):
    athlete = athlete_for(db, account, athlete_id)
    coach = account["role"] == "coach"
    if tab == "analysis" and not coach:
        raise HTTPException(403, "Раздел анализа доступен тренеру.")
    if tab == "intake" and coach:
        return redirect(profile_url(athlete_id) + "#profile-settings")
    today = store.today()
    context = {"account": account, "athlete": athlete, "coach": coach, "tab": tab, "tabs": TABS,
               "today": today.isoformat(), "history_start": (today - timedelta(days=30)).isoformat()}
    if tab == "overview" or (tab == "plan" and coach):
        profile = TrainingProfile.model_validate(athlete["training_profile"])
        context["intake_ready"] = not profile.questions()
    if tab == "overview":
        context["week"] = store.snapshot(db, athlete, today)
        context['measurement_progress'] = store.measurement_progress(db, athlete)
        if coach:
            context['intake_history'] = db.execute(
                """SELECT changed_by, saved_at, previous, current FROM athlete_intake_versions
                   WHERE athlete_id = %s ORDER BY id DESC LIMIT 20""", (athlete_id,),
            ).fetchall()
        reports,_=store.journal_entries(db,athlete_id,today)
        progress_values={}
        for report in reports:
            for entry in report.get('exercise_results',[]):
                if entry['completed_sets'] > 0 and (entry['exercise_id'] in BY_ID or entry.get('name')):
                    progress_values.setdefault(entry['exercise_id'],[]).append({**entry,'date':report['date'],'rpe':report['rpe']})
        context['exercise_progress'] = []
        for key, rows in progress_values.items():
            best = {}
            for field, unit in (('weight_kg', 'кг'), ('repetitions', 'повт.'), ('work_seconds', 'сек'), ('distance_m', 'м')):
                maximum = max((row.get(field) or 0 for row in rows), default=0)
                if maximum:
                    best[unit] = maximum
            name = BY_ID[key]['name'] if key in BY_ID else rows[0]['name']
            context['exercise_progress'].append(dict(name=name, latest=rows[0],
                                                     previous=rows[1] if len(rows) > 1 else None, best=best))
        monday = today - timedelta(days=today.weekday())
        scheduled = store.training_week(db, athlete_id, monday)
        workouts = [item for entry in scheduled for item in entry["workouts"]]
        context.update(
            progress=sum(item["status"] == "Выполнено" for item in workouts),
            partial=sum(item["status"] == "Частично" for item in workouts),
            scheduled=len(workouts),
            upcoming=db.execute("""SELECT w.* FROM workouts w WHERE w.athlete_id=%s AND w.date>=%s
                                    AND w.publication_state IN ('legacy','sent')
                                  AND NOT EXISTS(SELECT 1 FROM workout_logs l WHERE l.workout_id=w.id)
                                  ORDER BY w.date,w.id LIMIT 1""", (athlete_id,today.isoformat())).fetchone(),
        )
    elif tab == "calendar":
        monday = today - timedelta(days=today.weekday()) + timedelta(weeks=week)
        context.update(
            calendar=store.training_week(db, athlete_id, monday, include_drafts=coach), week_offset=week, weekdays=WEEKDAYS,
            last_plannable=(today + timedelta(days=366)).isoformat(),
        )
    elif tab == "plan":
        context["plan_day"] = (day if day and today <= day <= today + timedelta(days=366) else today).isoformat()
        workouts = db.execute(
            """SELECT w.*, l.id AS log_id, l.date AS log_date, l.status AS log_status
               FROM workouts AS w LEFT JOIN workout_logs AS l ON l.workout_id = w.id AND l.athlete_id = w.athlete_id
               WHERE w.athlete_id = %s AND w.date >= %s
                 AND (w.publication_state IN ('legacy','sent') OR %s)
               ORDER BY w.date, w.id""",
            (athlete_id, today.isoformat() if coach else context["history_start"], coach),
        ).fetchall()
        context["workouts"] = [workout for workout in workouts if workout["date"] >= today.isoformat()
                               and workout["publication_state"] != "archived"]
        context["archived_workouts"] = [workout for workout in workouts if workout["publication_state"] == "archived"]
        context["past_workouts"] = [
            workout for workout in reversed(workouts) if workout["date"] < today.isoformat()
        ]
        if coach:
            context['workout_templates'] = db.execute(
                "SELECT id, title FROM coach_workout_templates WHERE coach_id = %s ORDER BY id DESC",
                (account["id"],),
            ).fetchall()
    elif tab == "journal":
        args = (athlete_id, context["history_start"], today.isoformat())
        context["journal"], context["checkins"] = store.journal_entries(db, athlete_id, today)
        context["measurement_progress"] = store.measurement_progress(db, athlete)
        context["recent_plan"] = db.execute(
            """SELECT * FROM workouts WHERE athlete_id = %s AND date BETWEEN %s AND %s
               AND publication_state IN ('legacy','sent') ORDER BY date DESC, id DESC""", args,
        ).fetchall()
        context["selected_workout"] = next((item for item in context["recent_plan"] if item["id"] == planned), None)
        selected_log = None
        if edit_log is not None:
            selected_log = db.execute("SELECT * FROM workout_logs WHERE id = %s AND athlete_id = %s",
                                      (edit_log, athlete_id)).fetchone()
            if selected_log is None:
                raise HTTPException(404, "Запись журнала не найдена в вашем кабинете.")
            check_log_date(date.fromisoformat(selected_log["date"]))
            if selected_log["workout_id"]:
                context["selected_workout"] = next((item for item in context["recent_plan"]
                                                   if item["id"] == selected_log["workout_id"]), None)
        elif planned is not None:
            selected_log = db.execute("SELECT * FROM workout_logs WHERE workout_id = %s AND athlete_id = %s",
                                      (planned, athlete_id)).fetchone()
        selected_day = checkin_day or today
        check_log_date(selected_day)
        context.update(
            selected_log=selected_log, submission_key=secrets.token_urlsafe(24), checkin_day=selected_day.isoformat(),
            current_checkin=next((item for item in context["checkins"] if item["date"] == selected_day.isoformat()), None),
        )
    if coach and tab in ("plan", "analysis"):
        if tab == "analysis":
            context["athlete_summary"] = summarize_athlete(db, athlete, today, int(summary_days))
        context["week"] = store.snapshot(db, athlete, today)
        context["last_plannable"] = (today + timedelta(days=366)).isoformat()
        context["analyses"] = [
            analysis_presentation(row, store.fingerprint(store.report_week(db, context["week"], athlete, row['result'])),
                                  index == 0, today)
            for index, row in enumerate(db.execute(
                """SELECT id, result, created_at, review, snapshot_hash FROM analyses
                   WHERE athlete_id = %s AND COALESCE(result->>'kind', 'analysis') = %s
                   ORDER BY id DESC LIMIT 20""", (athlete_id, tab),
            ))
        ]
    status = 503 if getattr(request.state, "analysis_retry", None) else 200
    return render(request, "athlete.html", status, **context)


def csv_text(value: str) -> str:
    # Text starting with formula markers should stay text in spreadsheets.
    markers = ("=", "+", "-", "@", "＝", "＋", "－", "＠")
    if value.lstrip().startswith(markers) or value.startswith(("\t", "\r", "\n")):
        return "'" + value
    return value


EXERCISE_CSV_HEADERS = ('Упражнение', 'Подходы', 'Повторения за подход', 'Вес, кг',
                        'Метры за отрезок', 'Секунд за подход')
WELLBEING_CSV_HEADERS = ('Где болело', 'Сила боли', 'Пульс, уд/мин')



def journal_csv_rows(base: tuple, results: list, type_index: int) -> list:
    # Keep one workout row; child exercise rows do not inflate workout counts.
    rows=[base+('',)*len(EXERCISE_CSV_HEADERS)]
    for result in results:
        detail=list(base)
        detail[type_index]='Упражнение'
        name=BY_ID.get(result['exercise_id'],{}).get('name') or result.get('name') or result['exercise_id']
        facts=[result.get(key) for key in ('completed_sets','repetitions','weight_kg','distance_m','work_seconds')]
        facts=['' if value is None else value for value in facts]
        if facts[2]!='':facts[2]=str(facts[2]).replace('.',',')
        rows.append(tuple(detail)+(csv_text(name),*facts))
    return rows


@app.get("/settings/journal.csv")
def export_settings_journal(db: DB, account: Account):
    require(account)
    end = store.today()
    start = end - timedelta(days=29)
    # Scope is chosen by the authenticated role, never by a submitted account/athlete id.
    scope = "a.coach_account_id = %s" if account["role"] == "coach" else "a.id = %s"
    owner = account["id"] if account["role"] == "coach" else account["athlete_id"]
    records = []
    for row in db.execute(
        f"""SELECT a.name, a.sport, l.date, l.title, l.status, l.rpe, l.notes, l.exercise_results
            FROM workout_logs l JOIN athletes a ON a.id=l.athlete_id
            WHERE {scope} AND l.date BETWEEN %s AND %s ORDER BY l.date DESC, l.id DESC""",
        (owner, start, end),
    ):
        base=(row["date"], csv_text(row["name"]), csv_text(row["sport"]), "Тренировка",
              csv_text(row["title"]), row["status"], row["rpe"], "", "", csv_text(row["notes"]), "")
        records.extend(record + ('', '', '') for record in journal_csv_rows(base, row['exercise_results'], 3))
    for row in db.execute(
        f"""SELECT a.name, a.sport, c.date, c.fatigue, c.sleep_quality, c.pain, c.pain_location, c.pain_intensity, c.pulse
            FROM checkins c JOIN athletes a ON a.id=c.athlete_id
            WHERE {scope} AND c.date BETWEEN %s AND %s ORDER BY c.date DESC, a.id""",
        (owner, start, end),
    ):
        records.append((row["date"], csv_text(row["name"]), csv_text(row["sport"]), "Самочувствие",
                        "", "", "", row["fatigue"], row["sleep_quality"], "", csv_text(row["pain"])) + ('',)*len(EXERCISE_CSV_HEADERS)
                       + (csv_text(row["pain_location"]), row["pain_intensity"], row["pulse"]))
    content = io.StringIO(newline="")
    writer = csv.writer(content, delimiter=";")
    writer.writerow(("Дата", "Спортсмен", "Вид спорта", "Тип", "Название", "Выполнение", "RPE", "Усталость", "Качество сна", "Заметки", "Боль") + EXERCISE_CSV_HEADERS + WELLBEING_CSV_HEADERS)
    writer.writerows(sorted(records, key=lambda row: row[0], reverse=True))
    return Response(content.getvalue().encode("utf-8-sig"), media_type="text/csv",
                    headers={"Content-Disposition": 'attachment; filename="ai-coach-journal-30-days.csv"'})


@app.get("/athletes/{athlete_id}/journal.csv")
def export_journal(athlete_id: int, db: DB, account: Account):
    athlete_for(db, account, athlete_id)
    journal, checkins = store.journal_entries(db, athlete_id, store.today())
    content = io.StringIO(newline="")
    writer = csv.writer(content, delimiter=";")
    writer.writerow(("Дата", "Тип", "Название", "Выполнение", "RPE", "Усталость", "Качество сна", "Заметки", "Боль") + EXERCISE_CSV_HEADERS + WELLBEING_CSV_HEADERS)
    records=[]
    for item in journal:
        base=(item['date'],'Тренировка',csv_text(item['title']),item['status'],item['rpe'],'','',csv_text(item['notes']),'')
        records.extend(record + ('', '', '') for record in journal_csv_rows(base, item['exercise_results'], 1))
    records.extend(
        (item['date'], 'Самочувствие', '', '', '', item['fatigue'], item['sleep_quality'], '', csv_text(item['pain']))
        + ('',) * len(EXERCISE_CSV_HEADERS)
        + (csv_text(item['pain_location']), item['pain_intensity'], item['pulse']) for item in checkins
    )
    writer.writerows(sorted(records, key=lambda row: row[0], reverse=True))
    return Response(
        content.getvalue().encode("utf-8-sig"), media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="ai-coach-journal-{athlete_id}.csv"'},
    )


def published_plan(db, athlete_id):
    return db.execute(
        """SELECT date, title, minutes, instructions, prescription FROM workouts
           WHERE athlete_id = %s AND date >= %s AND publication_state IN ('legacy','sent') ORDER BY date, id""",
        (athlete_id, store.today().isoformat()),
    ).fetchall()


@app.get("/athletes/{athlete_id}/print/{section}")
def printable_athlete_data(
    request: Request, athlete_id: int, section: Literal["plan", "journal"], db: DB, account: Account,
):
    athlete = athlete_for(db, account, athlete_id)
    if section == "plan":
        return render(request, "print_athlete.html", athlete=athlete, section=section,
                      workouts=published_plan(db, athlete_id))
    journal, checkins = store.journal_entries(db, athlete_id, store.today())
    return render(request, "print_athlete.html", athlete=athlete, section=section, journal=journal, checkins=checkins)


def calendar_line(line: str) -> str:
    parts = []
    current = ''
    for char in line:
        if len(current.encode('utf-8')) + len(char.encode('utf-8')) > 75:
            parts.append(current)
            current = ' '
        current += char
    return '\r\n'.join([*parts, current])


@app.get('/athletes/{athlete_id}/training.ics')
def training_reminders(athlete_id: int, db: DB, account: Account):
    require(account, 'athlete')
    athlete = athlete_for(db, account, athlete_id)
    today = store.today()
    workouts = [] if athlete.get('training_paused') else db.execute(
        """SELECT w.id, w.date, w.title FROM workouts w
           WHERE w.athlete_id = %s AND w.date BETWEEN %s AND %s
             AND w.publication_state IN ('legacy','sent')
             AND NOT EXISTS (SELECT 1 FROM workout_logs l WHERE l.workout_id = w.id)
           ORDER BY w.date, w.id""",
        (athlete_id, today, today + timedelta(days=7)),
    ).fetchall()
    tz = store.timezone()
    now = datetime.now(tz)
    stamp = now.astimezone(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    lines = ['BEGIN:VCALENDAR', 'VERSION:2.0', 'PRODID:-//AI Coach//Training Reminders//RU', 'CALSCALE:GREGORIAN']
    for workout in workouts:
        day = date.fromisoformat(workout['date'])
        title = workout['title'].replace('\\', '\\\\').replace(';', '\\;').replace(',', '\\,')
        title = title.replace('\r\n', '\n').replace('\r', '\n').replace('\n', '\\n')
        lines += ['BEGIN:VEVENT', f"UID:workout-{workout['id']}@ai-coach", f'DTSTAMP:{stamp}',
                  f'DTSTART;VALUE=DATE:{day:%Y%m%d}', f'SUMMARY:{title}']
        for day_offset, hour in ((-1, 19), (0, 9)):
            alarm = datetime.combine(day + timedelta(days=day_offset), clock_time(hour), tz)
            if alarm > now:
                lines += ['BEGIN:VALARM', 'ACTION:DISPLAY',
                          f"TRIGGER;VALUE=DATE-TIME:{alarm.astimezone(timezone.utc):%Y%m%dT%H%M%SZ}",
                          f'DESCRIPTION:{title}', 'END:VALARM']
        lines.append('END:VEVENT')
    lines += ['END:VCALENDAR', '']
    return Response('\r\n'.join(map(calendar_line, lines)), media_type='text/calendar',
                    headers={'Content-Disposition': 'attachment; filename="ai-coach-training.ics"',
                             'Cache-Control': 'private, no-store'})


@app.get("/athletes/{athlete_id}/plan.csv")
def export_plan(athlete_id: int, db: DB, account: Account):
    athlete_for(db, account, athlete_id)
    rows = published_plan(db, athlete_id)
    content = io.StringIO(newline="")
    writer = csv.writer(content, delimiter=";")
    writer.writerow(("Дата", "Тренировка", "Минуты", "Место", "Упражнение", "Объём", "Отдых, сек", "Усилие", "Описание"))
    for row in rows:
        program = row["prescription"]
        place = PLACES.get(program.get("place"), "")
        begin = (row["date"], csv_text(row["title"]), row["minutes"], place)
        if program.get("exercises"):
            for item in program["exercises"]:
                writer.writerow((*begin, csv_text(item["name"]), item["volume"], item["rest_seconds"],
                                 item["effort"], csv_text(item["technique"])))
        else:
            writer.writerow((*begin, "", "", "", "", csv_text(row["instructions"])))
    return Response(
        content.getvalue().encode("utf-8-sig"), media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="ai-coach-plan-{athlete_id}.csv"'},
    )


def check_workout_date(day: date):
    today = store.today()
    if not today <= day <= today + timedelta(days=366):
        raise HTTPException(422, "Выберите дату от сегодняшнего дня до года вперёд.")


def workout_content(form, db, athlete):
    if not form.prescription_json:
        return form.minutes, form.instructions, {}
    try:
        exercises=json.loads(form.prescription_json)
        if not isinstance(exercises,list) or not 3<=len(exercises)<=12:
            raise ValueError('Укажите от 3 до 12 конкретных упражнений.')
        week=store.snapshot(db,athlete,store.today())
        profile=TrainingProfile.model_validate(week['training_profile'])
        if profile.questions():
            raise ValueError('Сначала заполните анкету спортсмена: цели, уровень, оборудование и ограничения.')
        program=ProgramContent.model_validate(dict(title=form.title,focus=form.prescription_focus,
                                                  exercises=exercises,reason='Программа отредактирована тренером.'))
        value=materialize(program,week)
        if selected_places(week['training_profile']):
            value['prescription']['place'] = session_place(week['training_profile'], value['prescription'], '')
        if form.recovery_minutes is not None and form.recovery_minutes>value['minutes']:
            raise ValueError('Вариант восстановления не должен быть длиннее рассчитанной тренировки.')
        return value['minutes'],value['instructions'],value['prescription']
    except (ValueError,TypeError,KeyError) as error:
        message = str(error) if isinstance(error,ValueError) and not hasattr(error,'errors') else 'Проверьте упражнения и параметры программы.'
        raise HTTPException(422,message) from None


def insert_workout(db, athlete_id, day, content, state="legacy"):
    return db.execute(
        """INSERT INTO workouts (date, title, minutes, instructions, recovery_title, recovery_minutes,
                                  recovery_instructions, athlete_id, prescription, publication_state)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
        (day.isoformat(), content['title'], content['minutes'], content['instructions'],
         content.get('recovery_title', ''), content.get('recovery_minutes'), content.get('recovery_instructions', ''),
         athlete_id, Jsonb(content.get('prescription', {})), state),
    ).fetchone()['id']


@app.post("/athletes/{athlete_id}/workouts")
def add_workout(athlete_id: int, form: Annotated[WorkoutForm, Form()], db: DB, account: Account):
    require(account, "coach")
    check_workout_date(form.day)
    with store.write(db, athlete_id):
        athlete = athlete_for(db, account, athlete_id)
        minutes, instructions, prescription = workout_content(form, db, athlete)
        inserted = insert_workout(db, athlete_id, form.day, {
            **form.model_dump(), 'minutes': minutes, 'instructions': instructions, 'prescription': prescription,
        }, "draft" if form.draft else "legacy")
    if form.draft:
        return redirect(profile_url(athlete_id, "plan") + f"#workout-{inserted}", "workout_draft")
    return redirect(profile_url(athlete_id, "plan"), "plan")


def copy_workout(db, athlete, day, workout):
    content = dict(workout)
    prescription = content.get('prescription', {})
    if prescription:
        week = store.snapshot(db, athlete, store.today())
        try:
            rebuilt = validate_saved_prescription({
                **prescription, 'title': workout['title'], 'reason': 'Программа выбрана тренером.',
            }, week)
            if selected_places(week['training_profile']):
                rebuilt['prescription']['place'] = session_place(week['training_profile'], rebuilt['prescription'], '')
        except ValueError as error:
            raise HTTPException(422, "Шаблон не подходит под условия этого спортсмена. Проверьте упражнения и длительность.") from error
        content.update(rebuilt)
        if (content.get('recovery_minutes') or 0) > content['minutes']:
            raise HTTPException(422, "Вариант восстановления длиннее рассчитанной тренировки.")
    return insert_workout(db, athlete['id'], day, content, "draft")


@app.post("/athletes/{athlete_id}/workouts/{workout_id}/copy")
def duplicate_workout(athlete_id: int, workout_id: int, db: DB, account: Account, day: Annotated[date, Form()]):
    require(account, "coach")
    check_workout_date(day)
    with store.write(db, athlete_id):
        athlete = athlete_for(db, account, athlete_id)
        workout = db.execute("SELECT * FROM workouts WHERE id = %s AND athlete_id = %s",
                             (workout_id, athlete_id)).fetchone()
        if workout is None:
            raise HTTPException(404, "Тренировка не найдена.")
        copied = copy_workout(db, athlete, day, workout)
    return redirect(profile_url(athlete_id, "plan") + f"#workout-{copied}", "plan")


@app.post("/athletes/{athlete_id}/workouts/{workout_id}/template")
def save_workout_template(athlete_id: int, workout_id: int, db: DB, account: Account):
    coach = require(account, "coach")
    with store.write(db, athlete_id):
        athlete_for(db, account, athlete_id)
        workout = db.execute("SELECT title, minutes, instructions, prescription FROM workouts WHERE id = %s AND athlete_id = %s",
                             (workout_id, athlete_id)).fetchone()
        if workout is None:
            raise HTTPException(404, "Тренировка не найдена.")
        db.execute(
            "INSERT INTO coach_workout_templates (coach_id, title, content) VALUES (%s, %s, %s)",
            (coach['id'], workout['title'], Jsonb(workout)),
        )
    return redirect(profile_url(athlete_id, "plan"), "workout_template")


@app.post("/athletes/{athlete_id}/workout-templates")
def use_workout_template(athlete_id: int, db: DB, account: Account,
                         template_id: Annotated[int, Form()], day: Annotated[date, Form()]):
    coach = require(account, "coach")
    check_workout_date(day)
    with store.write(db, athlete_id):
        athlete = athlete_for(db, account, athlete_id)
        template = db.execute("SELECT content FROM coach_workout_templates WHERE id = %s AND coach_id = %s",
                               (template_id, coach['id'])).fetchone()
        if template is None:
            raise HTTPException(404, "Шаблон не найден.")
        copied = copy_workout(db, athlete, day, template['content'])
    return redirect(profile_url(athlete_id, "plan") + f"#workout-{copied}", "plan")


@app.post("/athletes/{athlete_id}/workouts/{workout_id}")
def update_workout(athlete_id: int, workout_id: int, form: Annotated[WorkoutForm, Form()], db: DB, account: Account):
    require(account, "coach")
    athlete = athlete_for(db, account, athlete_id)
    check_workout_date(form.day)
    with store.write(db, athlete_id):
        minutes,instructions,prescription=workout_content(form,db,athlete)
        updated = db.execute(
            """UPDATE workouts SET date = %s, title = %s, minutes = %s, instructions = %s, recovery_title = %s,
                                   recovery_minutes = %s, recovery_instructions = %s, prescription = %s
               WHERE athlete_id = %s AND id = %s AND date >= %s AND publication_state IN ('legacy','draft')
                 AND NOT EXISTS (SELECT 1 FROM workout_logs WHERE workout_id = workouts.id)""",
            (form.day.isoformat(),form.title,minutes,instructions,form.recovery_title,form.recovery_minutes,
             form.recovery_instructions,Jsonb(prescription),athlete_id,workout_id,store.today().isoformat()),
        ).rowcount
        if not updated:
            raise HTTPException(409, "Прошедшую тренировку или занятие с записью в журнале изменить нельзя.")
    return redirect(profile_url(athlete_id, "plan"), "plan")


@app.post("/athletes/{athlete_id}/workouts/{workout_id}/delete")
def delete_workout(athlete_id: int, workout_id: int, db: DB, account: Account):
    require(account, "coach")
    athlete_for(db, account, athlete_id)
    with store.write(db, athlete_id):
        deleted = db.execute(
            """DELETE FROM workouts WHERE athlete_id = %s AND id = %s AND date >= %s AND publication_state IN ('legacy','draft')
                 AND NOT EXISTS (SELECT 1 FROM workout_logs WHERE workout_id = workouts.id)""",
            (athlete_id, workout_id, store.today().isoformat()),
        ).rowcount
        if not deleted:
            raise HTTPException(409, "Тренировка уже прошла или связана с журналом.")
    return redirect(profile_url(athlete_id, "plan"), "removed")


@app.post("/athletes/{athlete_id}/workouts/{workout_id}/publication")
def workout_publication(
    athlete_id: int, workout_id: int, db: DB, account: Account,
    action: Annotated[Literal["send", "archive"], Form()],
):
    require(account, "coach")
    with store.write(db, athlete_id):
        athlete_for(db, account, athlete_id)
        allowed = ['draft'] if action == 'send' else ['legacy', 'sent']
        state = 'sent' if action == 'send' else 'archived'
        updated = db.execute(
            """UPDATE workouts SET publication_state = %s
               WHERE id = %s AND athlete_id = %s AND date >= %s AND publication_state = ANY(%s)
                 AND NOT EXISTS (SELECT 1 FROM workout_logs WHERE workout_id = workouts.id)""",
            (state, workout_id, athlete_id, store.today().isoformat(), allowed),
        ).rowcount
        if not updated:
            raise HTTPException(409, "Тренировка уже изменилась или связана с отчётом.")
    return redirect(profile_url(athlete_id, "plan"), 'workout_sent' if action == 'send' else 'workout_archived')


@app.post("/athletes/{athlete_id}/workout-draft/move")
def move_workout_draft(
    athlete_id: int, db: DB, account: Account, workout_id: Annotated[int, Form()],
    day: Annotated[date, Form()], week: Annotated[int, Form(ge=-52, le=52)] = 0,
):
    require(account, "coach")
    check_workout_date(day)
    with store.write(db, athlete_id):
        athlete_for(db, account, athlete_id)
        updated = db.execute(
            """UPDATE workouts SET date = %s
               WHERE id = %s AND athlete_id = %s AND publication_state = 'draft' AND date >= %s""",
            (day.isoformat(), workout_id, athlete_id, store.today().isoformat()),
        ).rowcount
        if not updated:
            raise HTTPException(409, "Перенести можно только черновик предстоящей тренировки.")
    return redirect(profile_url(athlete_id, "calendar") + f"&week={week}#workout-{workout_id}", "plan")


def check_log_date(day: date):
    today = store.today()
    if not today - timedelta(days=30) <= day <= today:
        raise HTTPException(422, "Можно добавить запись за сегодняшний день или предыдущие 30 дней.")


@app.post("/athletes/{athlete_id}/journal")
def add_log(athlete_id: int, form: Annotated[JournalForm, Form()], db: DB, account: Account):
    require(account, "athlete")
    athlete_for(db, account, athlete_id)
    check_log_date(form.day)
    journal_url = profile_url(athlete_id, "journal")
    plan_url = f'{profile_url(athlete_id, "plan")}#workout-{form.workout_id}'
    title = form.title
    try:
        raw_results=json.loads(form.exercise_results)
        if not isinstance(raw_results,list) or len(raw_results)>12:
            raise ValueError()
        exercise_results=[ExerciseResult.model_validate(value).model_dump() for value in raw_results]
        if len({r['exercise_id'] for r in exercise_results})!=len(exercise_results):
            raise ValueError()
    except (ValueError,TypeError):
        raise HTTPException(422,'Проверьте фактические подходы и объём упражнений.') from None
    with store.write(db, athlete_id):
        if form.log_id is not None:
            previous = db.execute("SELECT * FROM workout_logs WHERE id = %s AND athlete_id = %s FOR UPDATE",
                                  (form.log_id, athlete_id)).fetchone()
            if previous is None:
                raise HTTPException(404, "Запись журнала не найдена в вашем кабинете.")
            check_log_date(date.fromisoformat(previous["date"]))
            if form.workout_id != previous["workout_id"]:
                raise HTTPException(409, "При редактировании нельзя менять привязку к тренировке. Создайте отдельную запись.")
        if form.workout_id is not None:
            workout = db.execute(
                """SELECT title, date, prescription FROM workouts WHERE id = %s AND athlete_id = %s
                   AND publication_state IN ('legacy','sent')""", (form.workout_id, athlete_id),
            ).fetchone()
            if workout is None:
                raise HTTPException(404, "Тренировка не найдена в вашем плане.")
            if workout["date"] > store.today().isoformat():
                raise HTTPException(422, "Запись можно добавить после наступления даты тренировки.")
            if form.from_plan and workout["date"] != form.day.isoformat():
                raise HTTPException(409, "Дата тренировки изменилась. Откройте план ещё раз.")
            title = workout["title"]
            allowed = {r['exercise_id']: r for r in workout['prescription'].get('exercises', []) if r['phase'] == 'main'}
            if any(r['exercise_id'] not in allowed for r in exercise_results):
                raise HTTPException(422,'Результаты должны относиться к упражнениям выбранной тренировки.')
            for entry in exercise_results:
                exercise = allowed[entry['exercise_id']]
                if exercise.get('custom_exercise'):
                    entry['name'] = exercise['name']
        elif exercise_results:
            raise HTTPException(422,'Выберите тренировку из плана для записи подходов.')
        if form.status=='Пропущено' and exercise_results:
            raise HTTPException(422,'У пропущенной тренировки не может быть выполненных подходов.')
        values = (form.day.isoformat(), title, form.status, None if form.status == "Пропущено" else form.rpe, form.notes)
        if form.log_id is not None:
            db.execute("UPDATE workout_logs SET date = %s, title = %s, status = %s, rpe = %s, notes = %s, exercise_results = %s WHERE id = %s AND athlete_id = %s",
                       (*values, Jsonb(exercise_results), form.log_id, athlete_id))
        else:
            if form.workout_id is not None and db.execute(
                "SELECT 1 FROM workout_logs WHERE athlete_id = %s AND workout_id = %s", (athlete_id, form.workout_id),
            ).fetchone():
                existing_url = plan_url if form.from_plan else f"{journal_url}&planned={form.workout_id}#log-workout"
                return redirect(existing_url, "workout_report_exists" if form.from_plan else "existing_log")
            inserted = db.execute(
                """INSERT INTO workout_logs (athlete_id, workout_id, date, title, status, rpe, notes, submission_key, exercise_results)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                   ON CONFLICT (athlete_id, submission_key) WHERE submission_key IS NOT NULL DO NOTHING""",
                (athlete_id, form.workout_id, *values, form.submission_key, Jsonb(exercise_results)),
            ).rowcount
            if not inserted:
                return redirect(journal_url, "journal")
        if form.fatigue is not None and form.sleep_quality is not None:
            save_checkin(db, athlete_id, CheckinForm(
                day=form.day, fatigue=form.fatigue, sleep_quality=form.sleep_quality,
                has_pain=form.has_pain, pain=form.pain, pain_location=form.pain_location,
                pain_intensity=form.pain_intensity, pulse=form.pulse,
            ), keep_pain=True)
    return redirect(plan_url, "workout_report") if form.from_plan else redirect(journal_url, "journal")


def save_checkin(db: psycopg.Connection, athlete_id: int, form: CheckinForm, *, keep_pain: bool = False):
    marked = form.has_pain or form.pain_location or form.pain_intensity
    pain = form.pain or ("В опросе отмечена боль." if marked else "")
    db.execute(
        """INSERT INTO checkins (athlete_id, date, fatigue, sleep_quality, pain, pain_location, pain_intensity, pulse)
           VALUES (%(athlete)s, %(date)s, %(fatigue)s, %(sleep)s, %(pain)s, %(location)s, %(intensity)s, %(pulse)s)
           ON CONFLICT (athlete_id, date) DO UPDATE SET fatigue = excluded.fatigue,
               sleep_quality = excluded.sleep_quality,
               pain = CASE WHEN %(preserve)s AND excluded.pain = '' THEN checkins.pain ELSE excluded.pain END,
               pain_location = CASE WHEN %(preserve)s AND excluded.pain = '' THEN checkins.pain_location ELSE excluded.pain_location END,
               pain_intensity = CASE WHEN %(preserve)s AND excluded.pain = '' THEN checkins.pain_intensity ELSE excluded.pain_intensity END,
               pulse = CASE WHEN %(preserve)s THEN COALESCE(excluded.pulse, checkins.pulse) ELSE excluded.pulse END""",
        {'athlete': athlete_id, 'date': form.day.isoformat(), 'fatigue': form.fatigue,
         'sleep': form.sleep_quality, 'pain': pain, 'location': form.pain_location,
         'intensity': form.pain_intensity, 'pulse': form.pulse, 'preserve': keep_pain},
    )


@app.post("/athletes/{athlete_id}/checkins")
def add_checkin(athlete_id: int, form: Annotated[CheckinForm, Form()], db: DB, account: Account):
    require(account, "athlete")
    athlete_for(db, account, athlete_id)
    check_log_date(form.day)
    with store.write(db, athlete_id):
        save_checkin(db, athlete_id, form)
    return redirect(profile_url(athlete_id, "journal") + f"&checkin_day={form.day.isoformat()}#checkin-form", "checkin")


def single_workout_week(week: dict) -> dict:
    adjacent = week["adjacent_sessions"]
    if not week.get("workout_date"):
        adjacent = adjacent + week["current_plan"]
    return {**week, "sessions_per_week": 1, "current_plan": [],
            "adjacent_sessions": adjacent}


@app.post("/athletes/{athlete_id}/analysis")
async def run_analysis(
    request: Request, athlete_id: int, db: DB, account: Account,
    mode: Annotated[Literal["analysis", "plan", "single"], Form()] = "analysis",
    request_notes: Annotated[str, Form(max_length=1600)] = "",
    workout_date: Annotated[date | None, Form()] = None,
    requested_minutes: Annotated[Minutes | None, Form()] = None,
    summary_days: Annotated[Literal["7", "30", "90"], Form()] = "30",
):
    require(account, "coach")
    athlete = athlete_for(db, account, athlete_id)
    report_kind = "plan" if mode == "single" else mode
    result_url = profile_url(athlete_id, report_kind)
    if report_kind == "analysis" and summary_days != "30":
        result_url += f"&summary_days={summary_days}"
    if report_kind == "analysis":
        result_url += "#athlete-ai-analysis"
    if athlete.get("training_paused") and report_kind == "plan":
        return redirect(result_url, "training_paused")
    end = store.today()
    basis = {"base_method": account["coach_method"]}
    if report_kind == "plan" and requested_minutes is not None:
        basis["requested_minutes"] = requested_minutes
    if mode == "single" and workout_date:
        check_workout_date(workout_date)
        basis["workout_date"] = workout_date.isoformat()
    week = store.report_week(db, store.snapshot(db, athlete, end), athlete, basis)
    snapshot_hash = store.fingerprint(week)
    request_notes = request_notes.strip()
    request_week = single_workout_week(week) if mode == "single" else week
    if mode == "analysis" and athlete.get("training_paused"):
        request_week = {**request_week, "observations_only": True}
    if request_notes:
        request_week = {**request_week, "request_notes": request_notes}
    previous = db.execute(
        """SELECT snapshot_hash, result, review, created_at FROM analyses
           WHERE athlete_id = %s AND COALESCE(result->>'kind', 'analysis') = %s ORDER BY id DESC LIMIT 1""",
        (athlete_id, report_kind),
    ).fetchone()
    configured_model = model_label()
    usable_models = {configured_model, GROQ_BACKUP_MODELS.get(configured_model, configured_model)}
    previous_result = previous['result'] if previous else {}
    observations = report_kind == 'analysis' and not previous_result.get('draft_adjustments')
    expected_duration = duration_target(week) if report_kind == 'plan' else None
    if (previous and previous['review']=='pending' and previous['snapshot_hash']==snapshot_hash
            and previous['created_at']>=int(time.time())-300
            and previous['result'].get('status')=='draft_ready'
            and previous['result'].get('kind')==report_kind
            and (report_kind != 'analysis' or not week.get('measurement_history') or previous_result.get('measurement_findings'))
            and (not expected_duration or (previous_result.get('plan_policy_version') == PLAN_POLICY_VERSION
                 and previous_result.get('duration_target') == expected_duration
                 and all(item['minutes'] >= expected_duration['near_target_minutes']
                         for item in previous_result.get('draft_sessions', []))))
            and bool(previous['result'].get('single_workout')) == (mode == 'single')
            and previous['result'].get('model') in usable_models
            and previous['result'].get('request_notes','')==request_notes
            and (observations or previous_result.get('method_check', {}).get('status') == 'passed')
            and not (athlete.get('training_paused') and previous_result.get('draft_adjustments'))):
        return redirect(result_url, 'report_cached' if observations else 'analysis_cached')
    try:
        result = {**await build_report(request_week, report_kind), **basis}
        if report_kind == "plan":
            result["plan_policy_version"] = PLAN_POLICY_VERSION
        if mode == "single":
            result["single_workout"] = True
    except ModelUnavailable as error:
        quota = isinstance(error, GroqRateLimited)
        request.state.analysis_retry = {"mode": mode, "notes": request_notes, "quota": quota,
                                        "workout_date": basis.get("workout_date"),
                                        "requested_minutes": basis.get("requested_minutes")}
        return athlete_page(request, athlete_id, db, account, tab=report_kind, summary_days=summary_days)
    with store.write(db, athlete_id):
        athlete = athlete_for(db, account, athlete_id)
        if athlete.get("training_paused") and report_kind == "plan":
            return redirect(result_url, "training_paused")
        current = store.report_week(db, store.snapshot(db, athlete, store.today()), athlete, result)
        if store.fingerprint(current) != snapshot_hash:
            raise HTTPException(409, "Данные обновились во время анализа. Запустите его ещё раз.")
        latest = db.execute(
            """SELECT snapshot_hash, result, review FROM analyses
               WHERE athlete_id = %s AND COALESCE(result->>'kind', 'analysis') = %s ORDER BY id DESC LIMIT 1""",
            (athlete_id, report_kind),
        ).fetchone()
        payload = {**result, "request_notes": request_notes} if request_notes else result
        if not latest or (latest["snapshot_hash"], latest["result"], latest["review"]) != (
            snapshot_hash, payload, "pending",
        ):
            db.execute(
                "INSERT INTO analyses (athlete_id, snapshot_hash, result, created_at) VALUES (%s, %s, %s, %s)",
                (athlete_id, snapshot_hash, Jsonb(payload), int(time.time())),
            )
    return redirect(result_url, "ai_plan" if report_kind == "plan" else "analysis")


@app.post("/athletes/{athlete_id}/analyses/{analysis_id}/sessions")
async def edit_draft_session(
    athlete_id: int, analysis_id: int, db: DB, account: Account,
    form: Annotated[DraftSessionForm, Form()],
):
    coach = require(account, "coach")
    athlete = athlete_for(db, coach, athlete_id)
    row = db.execute(
        """SELECT result, snapshot_hash FROM analyses WHERE id = %s AND athlete_id = %s AND review = 'pending'
           AND id = (SELECT MAX(id) FROM analyses WHERE athlete_id = %s AND result->>'kind' = 'plan')""",
        (analysis_id, athlete_id, athlete_id),
    ).fetchone()
    if not row or athlete.get('training_paused'):
        raise HTTPException(409, "Откройте актуальный черновик.")
    original = row['result']
    if original.get('health_review') and not original.get('goal_checked'):
        raise HTTPException(409, 'Обновите черновик и проверьте основную часть по цели спортсмена.')
    today = store.today()
    snapshot = store.snapshot(db, athlete, today)
    week = store.report_week(db, snapshot, athlete, original)
    if store.fingerprint(week) != row['snapshot_hash']:
        raise HTTPException(409, "Данные изменились. Обновите черновик.")
    sessions = original.get('draft_sessions', [])
    previous = next((entry for entry in sessions if entry['date'] == str(form.session_date)), None)
    if not sessions or (form.session_date and not previous):
        raise HTTPException(422, 'Выберите занятие актуального черновика.')
    candidate = dict(original)
    if original.get('single_workout'):
        if form.day and form.day != form.session_date and not form.remove:
            check_workout_date(form.day)
            candidate['workout_date'] = form.day.isoformat()
            week = store.report_week(db, snapshot, athlete, candidate)
    candidate_hash = store.fingerprint(week)
    if original.get('single_workout'):
        week = single_workout_week(week)
    if original.get('request_notes'):
        week['request_notes'] = original['request_notes']
    if original.get('health_review'):
        week['health_review'] = assess_health(week)
        if not week['health_review'] or week['health_review']['hold']:
            raise HTTPException(409, 'Перед выбором упражнений уточните допустимую нагрузку.')
    try:
        updated_sessions = [entry for entry in sessions if entry is not previous]
        changed = None
        if form.remove:
            if not previous or not updated_sessions:
                raise DraftConstraintError('Чтобы убрать последнее занятие, отклоните черновик.')
        else:
            if len(updated_sessions) >= week['sessions_per_week']:
                raise DraftConstraintError('В черновике уже максимальное число занятий на неделю.')
            if not form.title or not form.day:
                raise DraftConstraintError('Укажите название и дату занятия.')
            if original.get('single_workout') and candidate.get('workout_date'):
                check_workout_date(form.day)
            elif not today < form.day <= today + timedelta(days=7):
                raise DraftConstraintError('Выберите дату на ближайшие 7 дней.')
            program = ProgramContent(title=form.title, focus=form.prescription_focus,
                                     exercises=json.loads(form.prescription_json), reason='Правка тренера.')
            changed = materialize(program, week, allow_coach_exercise=True)
            changed['date'] = form.day.isoformat()
            changed['prescription']['place'] = session_place(week['training_profile'], changed['prescription'],
                                                              original.get('request_notes', ''))
            updated_sessions.append(changed)
        candidate['draft_sessions'] = sorted(updated_sessions, key=lambda entry: entry['date'])
        verify_report_limits(week, candidate)
    except (ValueError, KeyError, TypeError) as error:
        raise HTTPException(422, str(error) if isinstance(error, DraftConstraintError) else
                            "Проверьте упражнения, длительность и даты занятий.") from None
    if original.get('method_check', {}).get('status') != 'manual':
        try:
            async with asyncio.timeout(65):
                review = await coach_agent.review_method(week, candidate)
        except (TimeoutError, ModelUnavailable, ValueError):
            raise HTTPException(503, "Проверка правки недоступна. Повторите попытку.") from None
        if review.verdict != 'passed':
            raise HTTPException(422, ' '.join(review.issues or review.questions))
        candidate['method_check'] = {
            'status': review.verdict, 'checks': review.checks, 'issues': review.issues,
            'model': review._model_used or model_label(), 'source': review._provider_used,
        }
    candidate.setdefault('original_sessions', original['draft_sessions'])
    candidate['draft_edits'] = [*original.get('draft_edits', []), {
        'coach_id': coach['id'], 'saved_at': int(time.time()), 'before': previous, 'after': changed,
    }]
    with store.write(db, athlete_id):
        athlete = athlete_for(db, coach, athlete_id)
        snapshot = store.snapshot(db, athlete, store.today())
        current = store.report_week(db, snapshot, athlete, original)
        if athlete.get('training_paused') or store.fingerprint(current) != row['snapshot_hash']:
            raise HTTPException(409, "Данные изменились. Обновите черновик.")
        if candidate.get('workout_date') != original.get('workout_date'):
            updated_week = store.report_week(db, snapshot, athlete, candidate)
            if store.fingerprint(updated_week) != candidate_hash:
                raise HTTPException(409, "Расписание на выбранную дату изменилось. Обновите черновик.")
        updated = db.execute(
            """UPDATE analyses SET result = %s, snapshot_hash = %s WHERE id = %s AND athlete_id = %s AND review = 'pending'
               AND result = %s AND id = (SELECT MAX(id) FROM analyses WHERE athlete_id = %s AND result->>'kind' = 'plan')""",
            (Jsonb(candidate), candidate_hash, analysis_id, athlete_id, Jsonb(original), athlete_id),
        ).rowcount
        if not updated:
            raise HTTPException(409, "Черновик уже изменился. Откройте последнюю версию.")
    return redirect(profile_url(athlete_id, "plan"), "ai_plan")


@app.post("/athletes/{athlete_id}/analyses/{analysis_id}/review")
def review_analysis(
    athlete_id: int, analysis_id: int, db: DB, account: Account,
    review: Annotated[Literal["approved", "declined", "acknowledged"], Form()],
    confirm_method: Annotated[bool, Form()] = False,
):
    require(account, "coach")
    with store.write(db, athlete_id):
        athlete = athlete_for(db, account, athlete_id)
        analysis = db.execute(
            "SELECT snapshot_hash, result, review FROM analyses WHERE id = %s AND athlete_id = %s FOR UPDATE",
            (analysis_id, athlete_id),
        ).fetchone()
        if analysis is None:
            raise HTTPException(404, "Анализ не найден.")
        result = analysis["result"]
        report_kind = result.get("kind", "analysis")
        result_url = profile_url(athlete_id, report_kind)
        if analysis["review"] != "pending":
            return redirect(result_url, analysis["review"])
        if review == "approved":
            if athlete.get("training_paused"):
                raise HTTPException(409, "Тренировки на паузе.")
            latest = db.execute(
                """SELECT MAX(id) AS id FROM analyses
                   WHERE athlete_id = %s AND COALESCE(result->>'kind', 'analysis') = %s""",
                (athlete_id, report_kind),
            ).fetchone()["id"]
            if latest != analysis_id:
                raise HTTPException(409, "Есть более новый разбор. Откройте последний результат перед утверждением.")
            if result["status"] != "draft_ready":
                raise HTTPException(409, "Сначала проверьте причину передачи и обновите данные.")
            if result.get('health_review') and not result.get('goal_checked'):
                raise HTTPException(409, 'Обновите черновик и проверьте основную часть по цели спортсмена.')
            check = result.get('method_check', {}).get('status')
            if check == 'manual' and not confirm_method:
                message = ('Подтвердите проверку ограничений, допустимости упражнений и нагрузки.'
                           if result.get('health_review') else 'Подтвердите проверку черновика по вашей методике перед отправкой.')
                raise HTTPException(422, message)
            if check not in ('passed', 'manual'):
                raise HTTPException(409, "Повторите анализ, чтобы проверить черновик по методике перед утверждением.")
            end = store.today()
            current = store.report_week(db, store.snapshot(db, athlete, end), athlete, result)
            if store.fingerprint(current) != analysis["snapshot_hash"]:
                raise HTTPException(409, "Данные или план изменились. Запустите новый анализ перед утверждением.")
            try:
                verification_week = single_workout_week(current) if result.get("single_workout") else current
                verify_report_limits(verification_week, result)
            except DraftConstraintError as error:
                raise HTTPException(409, f"Черновик нарушает ограничения: {error} Запустите новый разбор.") from error
            if result.get("draft_sessions"):
                if current["current_plan"] and not result.get("single_workout"):
                    raise HTTPException(409, "В расписании уже есть занятия. Сначала обновите черновик.")
                if result.get("single_workout") and len(result["draft_sessions"]) != 1:
                    raise HTTPException(409, "Составьте черновик на одну тренировку заново.")
                for session in result["draft_sessions"]:
                    db.execute(
                        """INSERT INTO workouts (athlete_id, date, title, minutes, instructions, prescription, publication_state)
                           VALUES (%s, %s, %s, %s, %s, %s, 'sent')""",
                        (athlete_id, session["date"], session["title"], session["minutes"], session["instructions"], Jsonb(session.get('prescription',{}))),
                    )
            for adjustment in result["draft_adjustments"]:
                if "title" in adjustment:
                    updated = db.execute(
                        """UPDATE workouts SET title = %s, minutes = %s, instructions = %s,
                           recovery_title = '', recovery_minutes = NULL, recovery_instructions = '', prescription = %s
                           WHERE id = %s AND athlete_id = %s AND date > %s
                           AND NOT EXISTS (SELECT 1 FROM workout_logs WHERE workout_id = workouts.id)""",
                        (adjustment["title"], adjustment["minutes"], adjustment["instructions"],
                         Jsonb(adjustment.get('prescription',{})),adjustment["session_id"], athlete_id, end.isoformat()),
                    ).rowcount
                    if updated != 1:
                        raise HTTPException(409, "Тренировка изменилась. Запустите новый анализ.")
                    continue
                updated = db.execute(
                    """UPDATE workouts SET title = recovery_title, minutes = recovery_minutes,
                       instructions = recovery_instructions, recovery_title = '', recovery_minutes = NULL,
                       recovery_instructions = '' WHERE id = %s AND athlete_id = %s AND recovery_title <> ''
                       AND date > %s AND NOT EXISTS (SELECT 1 FROM workout_logs WHERE workout_id = workouts.id)""",
                    (adjustment["session_id"], athlete_id, end.isoformat()),
                ).rowcount
                if updated != 1:
                    raise HTTPException(409, "Тренировка изменилась. Запустите новый анализ.")
        reviewed_at = int(time.time())
        db.execute(
            "UPDATE analyses SET review = %s, reviewed_at = %s, result = %s WHERE id = %s",
            (review, reviewed_at, Jsonb({**result, 'decision': {
                'coach_id': account['id'], 'review': review, 'at': reviewed_at,
                **({'method_confirmed': True} if review == 'approved' and check == 'manual' else {}),
                **({'health_confirmed': True} if review == 'approved' and result.get('health_review') else {}),
            }}), analysis_id),
        )
    return redirect(result_url, review)
