"""SQLite-хранилище автономного кабинета."""

from contextlib import contextmanager
from datetime import date, datetime, timedelta
import hashlib
import json
import os
from pathlib import Path
import sqlite3
from zoneinfo import ZoneInfo

from app.core.metrics import training_load, wellness_score

DEFAULT_DB = Path(__file__).resolve().parents[2] / "data" / "web.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS athletes (
    id INTEGER PRIMARY KEY,
    coach_account_id INTEGER REFERENCES accounts(id),
    name TEXT NOT NULL,
    sport TEXT NOT NULL,
    goal TEXT NOT NULL,
    training_context TEXT NOT NULL DEFAULT '',
    coach_method TEXT NOT NULL DEFAULT '',
    sessions_per_week INTEGER NOT NULL DEFAULT 3 CHECK (sessions_per_week BETWEEN 1 AND 7),
    session_minutes INTEGER NOT NULL DEFAULT 45 CHECK (session_minutes BETWEEN 1 AND 600),
    fatigue_limit INTEGER NOT NULL DEFAULT 8 CHECK (fatigue_limit BETWEEN 1 AND 10),
    sleep_limit INTEGER NOT NULL DEFAULT 4 CHECK (sleep_limit BETWEEN 1 AND 10),
    invite_hash TEXT UNIQUE,
    invite_expires INTEGER
);
CREATE TABLE IF NOT EXISTS accounts (
    id INTEGER PRIMARY KEY,
    login TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    name TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('coach', 'athlete')),
    athlete_id INTEGER UNIQUE REFERENCES athletes(id),
    CHECK ((role = 'coach' AND athlete_id IS NULL) OR (role = 'athlete' AND athlete_id IS NOT NULL))
);
CREATE TABLE IF NOT EXISTS access_sessions (
    token_hash TEXT PRIMARY KEY,
    account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    expires INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS workouts (
    id INTEGER PRIMARY KEY,
    athlete_id INTEGER NOT NULL REFERENCES athletes(id),
    date TEXT NOT NULL,
    title TEXT NOT NULL,
    minutes INTEGER NOT NULL CHECK (minutes BETWEEN 1 AND 600),
    instructions TEXT NOT NULL DEFAULT '',
    recovery_title TEXT NOT NULL DEFAULT '',
    recovery_minutes INTEGER CHECK (recovery_minutes BETWEEN 1 AND 600),
    recovery_instructions TEXT NOT NULL DEFAULT '',
    CHECK ((recovery_title = '' AND recovery_minutes IS NULL) OR
           (recovery_title <> '' AND recovery_minutes IS NOT NULL AND recovery_minutes <= minutes))
);
CREATE INDEX IF NOT EXISTS workouts_by_athlete ON workouts(athlete_id, date);
CREATE TABLE IF NOT EXISTS workout_logs (
    id INTEGER PRIMARY KEY,
    athlete_id INTEGER NOT NULL REFERENCES athletes(id),
    workout_id INTEGER REFERENCES workouts(id),
    date TEXT NOT NULL,
    title TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('Выполнено', 'Частично', 'Пропущено')),
    rpe INTEGER CHECK (rpe BETWEEN 0 AND 10),
    notes TEXT NOT NULL DEFAULT '',
    UNIQUE (athlete_id, workout_id)
);
CREATE INDEX IF NOT EXISTS logs_by_athlete ON workout_logs(athlete_id, date);
CREATE UNIQUE INDEX IF NOT EXISTS unplanned_log ON workout_logs(athlete_id, date, title) WHERE workout_id IS NULL;
CREATE TABLE IF NOT EXISTS checkins (
    athlete_id INTEGER NOT NULL REFERENCES athletes(id),
    date TEXT NOT NULL,
    fatigue INTEGER NOT NULL CHECK (fatigue BETWEEN 1 AND 10),
    sleep_quality INTEGER NOT NULL CHECK (sleep_quality BETWEEN 1 AND 10),
    pain TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (athlete_id, date)
);
CREATE TABLE IF NOT EXISTS analyses (
    id INTEGER PRIMARY KEY,
    athlete_id INTEGER NOT NULL REFERENCES athletes(id),
    snapshot_hash TEXT NOT NULL,
    result TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    review TEXT NOT NULL DEFAULT 'pending' CHECK (review IN ('pending', 'approved', 'declined', 'acknowledged')),
    reviewed_at INTEGER
);
CREATE INDEX IF NOT EXISTS analyses_by_athlete ON analyses(athlete_id, id DESC);
"""


def path() -> Path:
    return Path(os.environ.get("AI_COACH_DB", DEFAULT_DB)).expanduser()


def connect() -> sqlite3.Connection:
    db = sqlite3.connect(path(), check_same_thread=False, timeout=5)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    return db


def initialize() -> None:
    target = path()
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        descriptor = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        pass
    else:
        os.close(descriptor)
    with connection() as db:
        db.execute("PRAGMA journal_mode = WAL")
        db.executescript(SCHEMA)
        with write(db):
            columns = {column["name"] for column in db.execute("PRAGMA table_info(athletes)")}
            for name, definition in {
                "training_context": "TEXT NOT NULL DEFAULT ''",
                "coach_method": "TEXT NOT NULL DEFAULT ''",
                "sessions_per_week": "INTEGER NOT NULL DEFAULT 3 CHECK (sessions_per_week BETWEEN 1 AND 7)",
                "session_minutes": "INTEGER NOT NULL DEFAULT 45 CHECK (session_minutes BETWEEN 1 AND 600)",
            }.items():
                if name not in columns:
                    db.execute(f"ALTER TABLE athletes ADD COLUMN {name} {definition}")
            if "coach_account_id" not in columns:
                coaches = db.execute("SELECT id FROM accounts WHERE role = 'coach' ORDER BY id").fetchall()
                if db.execute("SELECT 1 FROM athletes LIMIT 1").fetchone() and len(coaches) != 1:
                    raise RuntimeError("Не удалось определить владельца существующей команды.")
                db.execute("ALTER TABLE athletes ADD COLUMN coach_account_id INTEGER REFERENCES accounts(id)")
                if coaches:
                    db.execute("UPDATE athletes SET coach_account_id = ?", (coaches[0]["id"],))
            db.execute("DROP INDEX IF EXISTS one_coach")
            db.execute("CREATE INDEX IF NOT EXISTS athletes_by_coach ON athletes(coach_account_id)")


@contextmanager
def connection():
    db = connect()
    try:
        yield db
    finally:
        db.close()


@contextmanager
def write(db: sqlite3.Connection):
    with db:
        db.execute("BEGIN IMMEDIATE")
        yield


def timezone() -> ZoneInfo:
    return ZoneInfo(os.environ.get("AI_COACH_TIMEZONE", "Asia/Yekaterinburg"))


def today() -> date:
    return datetime.now(timezone()).date()


def training_week(db: sqlite3.Connection, athlete_id: int, monday: date) -> list[dict]:
    days = {
        (monday + timedelta(days=index)).isoformat(): [] for index in range(7)
    }
    workouts = db.execute(
        """SELECT w.id, w.date, w.title, w.minutes, l.status
           FROM workouts AS w LEFT JOIN workout_logs AS l ON l.workout_id = w.id
           WHERE w.athlete_id = ? AND w.date BETWEEN ? AND ? ORDER BY w.date, w.id""",
        (athlete_id, monday.isoformat(), (monday + timedelta(days=6)).isoformat()),
    )
    for workout in workouts:
        days[workout["date"]].append(workout)
    return [{"date": day, "workouts": entries} for day, entries in days.items()]


def journal_entries(db: sqlite3.Connection, athlete_id: int, end: date) -> tuple[list, list]:
    dates = (athlete_id, (end - timedelta(days=30)).isoformat(), end.isoformat())
    journal = db.execute(
        "SELECT * FROM workout_logs WHERE athlete_id = ? AND date BETWEEN ? AND ? ORDER BY date DESC, id DESC",
        dates,
    ).fetchall()
    checkins = db.execute(
        "SELECT * FROM checkins WHERE athlete_id = ? AND date BETWEEN ? AND ? ORDER BY date DESC", dates,
    ).fetchall()
    return journal, checkins


def snapshot(db: sqlite3.Connection, athlete: sqlite3.Row, end: date) -> dict:
    start = end - timedelta(days=6)
    args = (athlete["id"], start.isoformat(), end.isoformat())
    journal = [
        dict(row) for row in db.execute(
            """SELECT date, title, status, rpe, notes FROM workout_logs
               WHERE athlete_id = ? AND date BETWEEN ? AND ? ORDER BY date, id""", args,
        )
    ]
    checkins = [
        dict(row) for row in db.execute(
            """SELECT date, fatigue, sleep_quality, pain FROM checkins
               WHERE athlete_id = ? AND date BETWEEN ? AND ? ORDER BY date""", args,
        )
    ]
    plan = [
        dict(row) for row in db.execute(
            """SELECT id AS session_id, date, title, minutes, instructions,
                      recovery_title, recovery_minutes, recovery_instructions
               FROM workouts WHERE athlete_id = ? AND date > ? AND date <= ? ORDER BY date, id""",
            (athlete["id"], end.isoformat(), (end + timedelta(days=7)).isoformat()),
        )
    ]
    recovery = next((session for session in plan if session["recovery_title"]), None)
    return {
        "athlete_id": f"athlete-{athlete['id']}",
        "goal": athlete["goal"],
        "sport": athlete["sport"],
        "training_context": athlete["training_context"],
        "coach_method": athlete["coach_method"],
        "sessions_per_week": athlete["sessions_per_week"],
        "session_minutes": athlete["session_minutes"],
        "analysis_date": end.isoformat(),
        "training_log": journal,
        "wellbeing_log": checkins,
        "current_plan": plan,
        "coach_rules": {
            "review_fatigue_at": athlete["fatigue_limit"],
            "review_sleep_at": athlete["sleep_limit"],
            "recovery_alternative": (
                f"{recovery['recovery_title']} · {recovery['recovery_minutes']} мин"
                if recovery else ""
            ),
            "recovery_session_id": recovery["session_id"] if recovery else None,
        },
        "metrics": {
            "total_rpe": round(training_load(row["rpe"] for row in journal if row["rpe"] is not None)),
            "wellness": round(wellness_score(checkins[-1]["fatigue"], checkins[-1]["sleep_quality"]))
            if checkins else None,
        },
    }


def fingerprint(week: dict) -> str:
    encoded = json.dumps(week, ensure_ascii=False, sort_keys=True).encode()
    return hashlib.sha256(encoded).hexdigest()
