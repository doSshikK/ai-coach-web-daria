"""Автономный веб-кабинет тренера и спортсменов."""

from contextlib import asynccontextmanager
import csv
from datetime import date, datetime, timedelta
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
from app.core.coach_agent import build_report, verify_report_limits, DraftConstraintError
from app.core.groq_api import GroqRateLimited
from app.core.llm_settings import GROQ_BACKUP_MODELS, model_label
from app.core.exercise_catalog import (
    ACTIVITIES, BY_ID, CATALOG, EQUIPMENT, EXCLUSION_TEXT_LENGTH, GOALS, LEVELS, PLACES,
    exercise_exclusions, selected_places,
)
from app.core.training_profile import BODY_CIRCUMFERENCES, PRIMARY_GOAL_LENGTH, TrainingProfile, profile_goal_fields
from app.core.training_program import ExerciseResult, ProgramContent, materialize, validate_saved_prescription
from app.webapp import product_store as store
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
PRO_PLAN = {"code": "pro", "name": "AI Coach Pro", "price": 990, "period_days": 30}
NOTICES = {
    "registered": "Кабинет тренера создан. Добавьте первого спортсмена.",
    "activated": "Кабинет спортсмена активирован.",
    "profile": "Карточка сохранена.",
    "athlete_deleted": "Спортсмен и данные его кабинета удалены.",
    "intake": "Анкета сохранена. Тренер может использовать её для подготовки плана.",
    "account_profile": "Профиль сохранён.",
    "coach_method": "Основная методика сохранена. Она будет учитываться для всех ваших спортсменов.",
    "password_changed": "Пароль изменён. Входы в этот аккаунт на других устройствах завершены.",
    "sessions_closed": "Другие входы в аккаунт завершены. На этом устройстве вы остались в системе.",
    "plan": "План обновлён.",
    "removed": "Тренировка удалена из плана.",
    "journal": "Тренировка записана в журнал.",
    "workout_report": "Отчёт о тренировке сохранён.",
    "workout_report_exists": "Отчёт об этой тренировке уже сохранён.",
    "checkin": "Самочувствие сохранено.",
    "analysis": "Анализ сохранён. Проверьте результат.",
    "analysis_cached": "Открыт готовый черновик по этим данным. Проверьте и утвердите его либо измените условия запроса.",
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
                            training_equipment=EQUIPMENT, exercise_exclusions=exercise_exclusions,
                            exclusion_text_length=EXCLUSION_TEXT_LENGTH,
                            body_circumferences=BODY_CIRCUMFERENCES,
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
        elif data["status"] == "draft_ready" and data.get("method_check", {}).get("status") != "passed":
            reason, title = "method", "Нужна проверка методики"
            message = "Повторите разбор: этому черновику нужна дополнительная проверка методики перед утверждением."
        elif data.get("kind") == "plan" and data["status"] == "needs_input" and (
            {"training_log", "wellbeing_log", "coach_method"} & set(data.get("missing_fields", []))
        ):
            reason, title = "plan_requirements", "Условия составления плана обновились"
            message = "Первый черновик можно составить по анкете. Запустите составление плана снова."
    return {**dict(row), "payload": data, "fresh": fresh, "is_latest": is_latest,
            "can_approve": row["review"] == "pending" and data["status"] == "draft_ready" and not reason,
            "blocked_reason": reason, "blocked_title": title, "blocked_message": message,
            "refresh_mode": "plan" if data.get("kind") == "plan" else "analysis"}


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


class JournalForm(BaseModel):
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
    has_pain: bool = False
    pain: Detail = ""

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
        if any((self.fatigue, self.sleep_quality, self.has_pain, self.pain)) and (
            self.fatigue is None or self.sleep_quality is None
        ):
            raise ValueError("Для отметки самочувствия укажите усталость и качество сна.")
        return self


class CheckinForm(BaseModel):
    day: date
    fatigue: Rating
    sleep_quality: Rating
    has_pain: bool = False
    pain: Detail = ""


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
def add_athlete(form: Annotated[ProfileForm, Form()], db: DB, account: Account):
    coach = require(account, "coach")
    with store.write(db):
        athlete_id = db.execute(
            """INSERT INTO athletes (name, sport, goal, fatigue_limit, sleep_limit, coach_account_id,
                                    training_context, coach_method, sessions_per_week, session_minutes,
                                    ai_session_limit, min_rest_days, training_profile)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
            (form.name, form.sport_label(), form.goal, form.fatigue_limit, form.sleep_limit, coach["id"],
             form.training_context, form.coach_method, form.sessions_per_week, form.session_minutes,
             form.ai_session_limit, form.min_rest_days, Jsonb(form.profile_data())),
        ).fetchone()["id"]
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
    return redirect(profile_url(athlete_id, "intake"), "intake")


@app.get('/exercises')
def exercises_page(request: Request, account: Account):
    require(account,'coach')
    return render(request,'exercises.html',account=account)


@app.post("/athletes/{athlete_id}/invite")
def invite(request: Request, athlete_id: int, db: DB, account: Account):
    require(account, "coach")
    code = secrets.token_urlsafe(18)
    with store.write(db, athlete_id):
        athlete = athlete_for(db, account, athlete_id)
        if athlete["active"]:
            raise HTTPException(409, "Кабинет этого спортсмена уже активирован.")
        db.execute(
            "UPDATE athletes SET invite_hash = %s, invite_expires = %s WHERE id = %s",
            (digest(code), int(time.time()) + INVITE_AGE, athlete_id),
        )
    activation_url = str(request.url.replace(path="/activate", query=""))
    return render(request, "invite.html", account=account, athlete=athlete, code=code, url=activation_url)


@app.get("/athletes/{athlete_id}")
def athlete_page(
    request: Request, athlete_id: int, db: DB, account: Account,
    tab: Literal["overview", "calendar", "plan", "journal", "analysis", "intake"] = "overview",
    week: Annotated[int, Query(ge=-52, le=52)] = 0,
    day: date | None = None,
    planned: int | None = None,
    edit_log: int | None = None,
    checkin_day: date | None = None,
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
    if tab in ("overview", "analysis"):
        profile = TrainingProfile.model_validate(athlete["training_profile"])
        context["intake_ready"] = not profile.questions()
    if tab == "overview":
        context["week"] = store.snapshot(db, athlete, today)
        reports,_=store.journal_entries(db,athlete_id,today)
        progress_values={}
        for report in reports:
            for entry in report.get('exercise_results',[]):
                if entry['exercise_id'] in BY_ID:
                    progress_values.setdefault(entry['exercise_id'],[]).append({**entry,'date':report['date'],'rpe':report['rpe']})
        context['exercise_progress']=[dict(name=BY_ID[key]['name'],latest=rows[0],previous=rows[1] if len(rows)>1 else None) for key,rows in progress_values.items()]
        monday = today - timedelta(days=today.weekday())
        scheduled = store.training_week(db, athlete_id, monday)
        workouts = [item for entry in scheduled for item in entry["workouts"]]
        context.update(
            progress=sum(item["status"] == "Выполнено" for item in workouts),
            partial=sum(item["status"] == "Частично" for item in workouts),
            scheduled=len(workouts),
            upcoming=db.execute("""SELECT w.* FROM workouts w WHERE w.athlete_id=%s AND w.date>=%s
                                  AND NOT EXISTS(SELECT 1 FROM workout_logs l WHERE l.workout_id=w.id)
                                  ORDER BY w.date,w.id LIMIT 1""", (athlete_id,today.isoformat())).fetchone(),
        )
    elif tab == "calendar":
        monday = today - timedelta(days=today.weekday()) + timedelta(weeks=week)
        context.update(
            calendar=store.training_week(db, athlete_id, monday), week_offset=week, weekdays=WEEKDAYS,
            last_plannable=(today + timedelta(days=366)).isoformat(),
        )
    elif tab == "plan":
        context["plan_day"] = (day if day and today <= day <= today + timedelta(days=366) else today).isoformat()
        workouts = db.execute(
            """SELECT w.*, l.id AS log_id, l.date AS log_date, l.status AS log_status
               FROM workouts AS w LEFT JOIN workout_logs AS l ON l.workout_id = w.id AND l.athlete_id = w.athlete_id
               WHERE w.athlete_id = %s AND w.date >= %s ORDER BY w.date, w.id""",
            (athlete_id, today.isoformat() if coach else context["history_start"]),
        ).fetchall()
        context["workouts"] = [workout for workout in workouts if workout["date"] >= today.isoformat()]
        context["past_workouts"] = [
            workout for workout in reversed(workouts) if workout["date"] < today.isoformat()
        ]
    elif tab == "journal":
        args = (athlete_id, context["history_start"], today.isoformat())
        context["journal"], context["checkins"] = store.journal_entries(db, athlete_id, today)
        context["recent_plan"] = db.execute(
            "SELECT * FROM workouts WHERE athlete_id = %s AND date BETWEEN %s AND %s ORDER BY date DESC, id DESC", args,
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
    elif tab == "analysis":
        context["week"] = store.snapshot(db, athlete, today)
        latest_hash = store.fingerprint(context["week"])
        context["analyses"] = [
            analysis_presentation(row, latest_hash, index == 0, today)
            for index, row in enumerate(db.execute(
                """SELECT id, result, created_at, review, snapshot_hash FROM analyses
                   WHERE athlete_id = %s ORDER BY id DESC LIMIT 20""", (athlete_id,),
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


def journal_csv_rows(base: tuple, results: list, type_index: int) -> list:
    # Keep one workout row; child exercise rows do not inflate workout counts.
    rows=[base+('',)*len(EXERCISE_CSV_HEADERS)]
    for result in results:
        detail=list(base)
        detail[type_index]='Упражнение'
        name=BY_ID.get(result['exercise_id'],{}).get('name',result['exercise_id'])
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
        records.extend(journal_csv_rows(base,row['exercise_results'],3))
    for row in db.execute(
        f"""SELECT a.name, a.sport, c.date, c.fatigue, c.sleep_quality, c.pain
            FROM checkins c JOIN athletes a ON a.id=c.athlete_id
            WHERE {scope} AND c.date BETWEEN %s AND %s ORDER BY c.date DESC, a.id""",
        (owner, start, end),
    ):
        records.append((row["date"], csv_text(row["name"]), csv_text(row["sport"]), "Самочувствие",
                        "", "", "", row["fatigue"], row["sleep_quality"], "", csv_text(row["pain"]))+('',)*len(EXERCISE_CSV_HEADERS))
    content = io.StringIO(newline="")
    writer = csv.writer(content, delimiter=";")
    writer.writerow(("Дата", "Спортсмен", "Вид спорта", "Тип", "Название", "Выполнение", "RPE", "Усталость", "Качество сна", "Заметки", "Боль")+EXERCISE_CSV_HEADERS)
    writer.writerows(sorted(records, key=lambda row: row[0], reverse=True))
    return Response(content.getvalue().encode("utf-8-sig"), media_type="text/csv",
                    headers={"Content-Disposition": 'attachment; filename="ai-coach-journal-30-days.csv"'})


@app.get("/athletes/{athlete_id}/journal.csv")
def export_journal(athlete_id: int, db: DB, account: Account):
    athlete_for(db, account, athlete_id)
    journal, checkins = store.journal_entries(db, athlete_id, store.today())
    content = io.StringIO(newline="")
    writer = csv.writer(content, delimiter=";")
    writer.writerow(("Дата", "Тип", "Название", "Выполнение", "RPE", "Усталость", "Качество сна", "Заметки", "Боль")+EXERCISE_CSV_HEADERS)
    records=[]
    for item in journal:
        base=(item['date'],'Тренировка',csv_text(item['title']),item['status'],item['rpe'],'','',csv_text(item['notes']),'')
        records.extend(journal_csv_rows(base,item['exercise_results'],1))
    records.extend((item['date'],'Самочувствие','','','',item['fatigue'],item['sleep_quality'],'',csv_text(item['pain']))+('',)*len(EXERCISE_CSV_HEADERS) for item in checkins)
    writer.writerows(sorted(records, key=lambda row: row[0], reverse=True))
    return Response(
        content.getvalue().encode("utf-8-sig"), media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="ai-coach-journal-{athlete_id}.csv"'},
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
        if form.recovery_minutes is not None and form.recovery_minutes>value['minutes']:
            raise ValueError('Вариант восстановления не должен быть длиннее рассчитанной тренировки.')
        return value['minutes'],value['instructions'],value['prescription']
    except (ValueError,TypeError,KeyError) as error:
        message = str(error) if isinstance(error,ValueError) and not hasattr(error,'errors') else 'Проверьте упражнения и параметры программы.'
        raise HTTPException(422,message) from None


@app.post("/athletes/{athlete_id}/workouts")
def add_workout(athlete_id: int, form: Annotated[WorkoutForm, Form()], db: DB, account: Account):
    require(account, "coach")
    athlete = athlete_for(db, account, athlete_id)
    check_workout_date(form.day)
    with store.write(db, athlete_id):
        minutes,instructions,prescription=workout_content(form,db,athlete)
        db.execute(
            """INSERT INTO workouts (date, title, minutes, instructions, recovery_title,
                                     recovery_minutes, recovery_instructions, athlete_id, prescription)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
             (form.day.isoformat(),form.title,minutes,instructions,form.recovery_title,form.recovery_minutes,
              form.recovery_instructions,athlete_id,Jsonb(prescription)),
        )
    return redirect(profile_url(athlete_id, "plan"), "plan")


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
               WHERE athlete_id = %s AND id = %s AND date >= %s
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
            """DELETE FROM workouts WHERE athlete_id = %s AND id = %s AND date >= %s
                 AND NOT EXISTS (SELECT 1 FROM workout_logs WHERE workout_id = workouts.id)""",
            (athlete_id, workout_id, store.today().isoformat()),
        ).rowcount
        if not deleted:
            raise HTTPException(409, "Тренировка уже прошла или связана с журналом.")
    return redirect(profile_url(athlete_id, "plan"), "removed")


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
                "SELECT title, date, prescription FROM workouts WHERE id = %s AND athlete_id = %s", (form.workout_id, athlete_id),
            ).fetchone()
            if workout is None:
                raise HTTPException(404, "Тренировка не найдена в вашем плане.")
            if workout["date"] > store.today().isoformat():
                raise HTTPException(422, "Запись можно добавить после наступления даты тренировки.")
            if form.from_plan and workout["date"] != form.day.isoformat():
                raise HTTPException(409, "Дата тренировки изменилась. Откройте план ещё раз.")
            title = workout["title"]
            allowed={r['exercise_id'] for r in workout['prescription'].get('exercises',[]) if r['phase']=='main'}
            if any(r['exercise_id'] not in allowed for r in exercise_results):
                raise HTTPException(422,'Результаты должны относиться к упражнениям выбранной тренировки.')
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
                has_pain=form.has_pain, pain=form.pain,
            ), keep_pain=True)
    return redirect(plan_url, "workout_report") if form.from_plan else redirect(journal_url, "journal")


def save_checkin(db: psycopg.Connection, athlete_id: int, form: CheckinForm, *, keep_pain: bool = False):
    pain = form.pain or ("В опросе отмечена боль." if form.has_pain else "")
    db.execute(
        """INSERT INTO checkins (athlete_id, date, fatigue, sleep_quality, pain) VALUES (%s, %s, %s, %s, %s)
           ON CONFLICT (athlete_id, date) DO UPDATE SET fatigue = excluded.fatigue,
               sleep_quality = excluded.sleep_quality,
               pain = CASE WHEN %s AND excluded.pain = '' THEN checkins.pain ELSE excluded.pain END""",
        (athlete_id, form.day.isoformat(), form.fatigue, form.sleep_quality, pain, keep_pain),
    )


@app.post("/athletes/{athlete_id}/checkins")
def add_checkin(athlete_id: int, form: Annotated[CheckinForm, Form()], db: DB, account: Account):
    require(account, "athlete")
    athlete_for(db, account, athlete_id)
    check_log_date(form.day)
    with store.write(db, athlete_id):
        save_checkin(db, athlete_id, form)
    return redirect(profile_url(athlete_id, "journal") + f"&checkin_day={form.day.isoformat()}#checkin-form", "checkin")


@app.post("/athletes/{athlete_id}/analysis")
async def run_analysis(
    request: Request, athlete_id: int, db: DB, account: Account,
    mode: Annotated[Literal["analysis", "plan"], Form()] = "analysis",
    request_notes: Annotated[str, Form(max_length=1600)] = "",
):
    require(account, "coach")
    athlete = athlete_for(db, account, athlete_id)
    end = store.today()
    week = store.snapshot(db, athlete, end)
    snapshot_hash = store.fingerprint(week)
    request_notes = request_notes.strip()
    request_week = {**week, "request_notes": request_notes} if request_notes else week
    previous=db.execute('SELECT snapshot_hash,result,review,created_at FROM analyses WHERE athlete_id=%s ORDER BY id DESC LIMIT 1',
                        (athlete_id,)).fetchone()
    configured_model = model_label()
    usable_models = {configured_model, GROQ_BACKUP_MODELS.get(configured_model, configured_model)}
    if (previous and previous['review']=='pending' and previous['snapshot_hash']==snapshot_hash
            and previous['created_at']>=int(time.time())-300
            and previous['result'].get('status')=='draft_ready'
            and previous['result'].get('kind')==mode
            and previous['result'].get('model') in usable_models
            and previous['result'].get('request_notes','')==request_notes
            and previous['result'].get('method_check',{}).get('status')=='passed'):
        return redirect(profile_url(athlete_id,'analysis'),'analysis_cached')
    try:
        result = await build_report(request_week, mode)
    except ModelUnavailable as error:
        quota = isinstance(error, GroqRateLimited)
        request.state.analysis_retry = {"mode": mode, "notes": request_notes, "quota": quota}
        return athlete_page(request, athlete_id, db, account, tab="analysis")
    with store.write(db, athlete_id):
        current = store.snapshot(db, athlete_for(db, account, athlete_id), store.today())
        if store.fingerprint(current) != snapshot_hash:
            raise HTTPException(409, "Данные обновились во время анализа. Запустите его ещё раз.")
        latest = db.execute(
            "SELECT snapshot_hash, result, review FROM analyses WHERE athlete_id = %s ORDER BY id DESC LIMIT 1",
            (athlete_id,),
        ).fetchone()
        payload = {**result, "request_notes": request_notes} if request_notes else result
        if not latest or (latest["snapshot_hash"], latest["result"], latest["review"]) != (
            snapshot_hash, payload, "pending",
        ):
            db.execute(
                "INSERT INTO analyses (athlete_id, snapshot_hash, result, created_at) VALUES (%s, %s, %s, %s)",
                (athlete_id, snapshot_hash, Jsonb(payload), int(time.time())),
            )
    return redirect(profile_url(athlete_id, "analysis"), "analysis")


@app.post("/athletes/{athlete_id}/analyses/{analysis_id}/review")
def review_analysis(
    athlete_id: int, analysis_id: int, db: DB, account: Account,
    review: Annotated[Literal["approved", "declined", "acknowledged"], Form()],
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
        if analysis["review"] != "pending":
            return redirect(profile_url(athlete_id, "analysis"), analysis["review"])
        result = analysis["result"]
        if review == "approved":
            latest = db.execute("SELECT MAX(id) AS id FROM analyses WHERE athlete_id = %s", (athlete_id,)).fetchone()["id"]
            if latest != analysis_id:
                raise HTTPException(409, "Есть более новый разбор. Откройте последний результат перед утверждением.")
            if result["status"] != "draft_ready":
                raise HTTPException(409, "Сначала проверьте причину передачи и обновите данные.")
            if result.get("method_check", {}).get("status") != "passed":
                raise HTTPException(409, "Повторите анализ, чтобы проверить черновик по методике перед утверждением.")
            end = store.today()
            current = store.snapshot(db, athlete, end)
            if store.fingerprint(current) != analysis["snapshot_hash"]:
                raise HTTPException(409, "Данные или план изменились. Запустите новый анализ перед утверждением.")
            try:
                verify_report_limits(current, result)
            except DraftConstraintError as error:
                raise HTTPException(409, f"Черновик нарушает ограничения: {error} Запустите новый разбор.") from error
            if result.get("draft_sessions"):
                if current["current_plan"]:
                    raise HTTPException(409, "В расписании уже есть занятия. Сначала обновите черновик.")
                for session in result["draft_sessions"]:
                    db.execute(
                        """INSERT INTO workouts (athlete_id, date, title, minutes, instructions, prescription)
                           VALUES (%s, %s, %s, %s, %s, %s)""",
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
        db.execute(
            "UPDATE analyses SET review = %s, reviewed_at = %s WHERE id = %s",
            (review, int(time.time()), analysis_id),
        )
    return redirect(profile_url(athlete_id, "analysis"), review)
