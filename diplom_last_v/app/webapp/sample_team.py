"""Explicit, one-time import of a fictional team for a product demonstration.

No HTTP endpoint is exposed. The private import setting is removed after use;
the durable marker prevents subsequent starts from resetting edited data.
Called only inside product_store.initialize's locked transaction.
"""

from datetime import date, timedelta
import json
import logging
import os
from pathlib import Path
import re

from psycopg.types.json import Jsonb

SETTING = "AI_COACH_SAMPLE_TEAM_IMPORT"
DATASET = "defense-team-2026-12-17-v1"
FIXTURE = Path(__file__).parent / "fixtures" / "defense_team.json"
INVALID = "Некорректная настройка загрузки команды; приватные значения не выводятся."


def prepare(config: dict) -> list[dict]:
    # Apply the same field constraints used by the normal product forms.
    from app.webapp.product import ProfileForm, WorkoutForm, JournalForm, CheckinForm, Credentials

    try:
        if (set(config) != {"dataset_id", "coach_id", "coach_login", "base_date", "accounts"}
                or config["dataset_id"] != DATASET or type(config["coach_id"]) is not int
                or config["coach_id"] <= 0 or not isinstance(config["coach_login"], str)
                or not re.fullmatch(r"[a-z0-9_.-]{3,40}", config["coach_login"])):
            raise ValueError()
        base = date.fromisoformat(config["base_date"])
        fixture = json.loads(FIXTURE.read_text())
        if fixture["id"] != DATASET or fixture["fictional"] is not True or len(fixture["people"]) != 10:
            raise ValueError()
        keys = {person["key"] for person in fixture["people"]}
        if len(keys) != 10 or set(config["accounts"]) != keys:
            raise ValueError()
        prepared, logins = [], set()
        for person in fixture["people"]:
            profile = ProfileForm.model_validate(person["profile"]).model_dump()
            account = config["accounts"][person["key"]]
            if (set(account) != {"login", "password_hash"}
                    or not isinstance(account["password_hash"], str)
                    or not re.fullmatch(r"[a-f0-9]{32}:[a-f0-9]{128}", account["password_hash"])):
                raise ValueError()
            login = Credentials(login=account["login"], password="validation-only").login
            if login in logins or login == config["coach_login"]:
                raise ValueError()
            logins.add(login)
            count = profile["sessions_per_week"]
            templates = person["templates"]
            if (len(templates) != count or len(person["past_offsets"]) != count * 2
                    or len(person["notes"]) != count or len(person["rpe"]) != count
                    or len(person["fatigue"]) != 7 or len(person["sleep"]) != 7
                    or len(person["future_offsets"]) not in (0, count)):
                raise ValueError()
            workouts, logs, dates = [], [], set()
            for index, offset in enumerate(person["past_offsets"] + person["future_offsets"]):
                past = index < len(person["past_offsets"])
                if type(offset) is not int or (past and not -13 <= offset <= 0) or (not past and not 1 <= offset <= 7):
                    raise ValueError()
                day = base + timedelta(days=offset)
                if day in dates:
                    raise ValueError()
                dates.add(day)
                template_index = index % count
                workout = WorkoutForm(day=day, **templates[template_index])
                if workout.minutes > profile["session_minutes"]:
                    raise ValueError()
                workouts.append(workout)
                if past:
                    status = person.get("statuses", {}).get(str(index), "Выполнено")
                    logs.append(JournalForm(
                        day=day, title=workout.title, status=status,
                        rpe=None if status == "Пропущено" else person.get("entry_rpe", {}).get(str(index), person["rpe"][template_index]),
                        notes=person.get("status_notes", {}).get(str(index), person["notes"][template_index]),
                    ))
            ordered_dates = sorted(dates)
            if any((right - left).days <= profile["min_rest_days"]
                   for left, right in zip(ordered_dates, ordered_dates[1:])):
                raise ValueError()
            checkins = []
            for offset in range(-13, 1):
                recent = offset >= -6
                pain = person.get("pain", "") if offset >= -1 else ""
                checkins.append(CheckinForm(
                    day=base + timedelta(days=offset),
                    fatigue=person["fatigue"][offset + 6] if recent else 3,
                    sleep_quality=person["sleep"][offset + 6] if recent else 8,
                    has_pain=bool(pain), pain=pain,
                ))
            # The illustrative safety cases must not contain a prescribed next week.
            unsafe = any(c.pain or c.fatigue >= profile["fatigue_limit"]
                         or c.sleep_quality <= profile["sleep_limit"] for c in checkins[-7:])
            if unsafe and person["future_offsets"]:
                raise ValueError()
            prepared.append(dict(profile=profile, account={**account, "login": login},
                                 workouts=workouts, logs=logs, checkins=checkins))
        return prepared
    except (ValueError, TypeError, KeyError, AttributeError, OSError):
        raise RuntimeError(INVALID) from None


def import_team(db) -> None:
    raw = os.environ.get(SETTING)
    if not raw:
        return
    try:
        config = json.loads(raw)
        if not isinstance(config, dict):
            raise ValueError()
        people = prepare(config)
    except (ValueError, TypeError):
        raise RuntimeError(INVALID) from None
    owner = db.execute("SELECT id, login, role FROM accounts WHERE id=%s FOR UPDATE",
                       (config["coach_id"],)).fetchone()
    if owner != {"id": config["coach_id"], "login": config["coach_login"], "role": "coach"}:
        raise RuntimeError("Владелец команды не совпадает. Существующие данные не изменены.")
    db.execute("""CREATE TABLE IF NOT EXISTS sample_team_imports (
        dataset_id TEXT NOT NULL,
        coach_id BIGINT NOT NULL REFERENCES accounts(id),
        counts JSONB NOT NULL,
        imported_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        PRIMARY KEY (dataset_id, coach_id)
    )""")
    if db.execute("SELECT 1 FROM sample_team_imports WHERE dataset_id=%s AND coach_id=%s",
                  (DATASET, owner["id"])).fetchone():
        return
    if db.execute("SELECT 1 FROM accounts WHERE login=ANY(%s)",
                  ([p["account"]["login"] for p in people],)).fetchone():
        raise RuntimeError("Один из логинов команды занят. Существующие данные не изменены.")
    counts = dict(athletes=0, workouts=0, reports=0, checkins=0)
    athlete_ids = []
    for person in people:
        p = person["profile"]
        athlete_id = db.execute("""INSERT INTO athletes
            (coach_account_id,name,sport,goal,training_context,coach_method,sessions_per_week,
             session_minutes,ai_session_limit,min_rest_days,fatigue_limit,sleep_limit)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
            (owner["id"], p["name"], p["sport"], p["goal"], p["training_context"], p["coach_method"],
             p["sessions_per_week"], p["session_minutes"], p["ai_session_limit"], p["min_rest_days"],
             p["fatigue_limit"], p["sleep_limit"])).fetchone()["id"]
        db.execute("""INSERT INTO accounts (login,password_hash,name,role,athlete_id)
            VALUES (%s,%s,%s,'athlete',%s)""",
            (person["account"]["login"], person["account"]["password_hash"], p["name"], athlete_id))
        athlete_ids.append(athlete_id)
        counts["athletes"] += 1
        for index, workout in enumerate(person["workouts"]):
            workout_id = db.execute("""INSERT INTO workouts
                (athlete_id,date,title,minutes,instructions,recovery_title,recovery_minutes,recovery_instructions)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                (athlete_id, *workout.fields())).fetchone()["id"]
            counts["workouts"] += 1
            if index < len(person["logs"]):
                log = person["logs"][index]
                db.execute("""INSERT INTO workout_logs (athlete_id,workout_id,date,title,status,rpe,notes)
                    VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                    (athlete_id, workout_id, log.day.isoformat(), log.title, log.status, log.rpe, log.notes))
                counts["reports"] += 1
        for checkin in person["checkins"]:
            db.execute("""INSERT INTO checkins (athlete_id,date,fatigue,sleep_quality,pain)
                VALUES (%s,%s,%s,%s,%s)""",
                (athlete_id, checkin.day.isoformat(), checkin.fatigue, checkin.sleep_quality, checkin.pain))
            counts["checkins"] += 1
    db.execute("INSERT INTO sample_team_imports (dataset_id,coach_id,counts) VALUES (%s,%s,%s)",
               (DATASET, owner["id"], Jsonb({**counts, "athlete_ids": athlete_ids})))
    logging.getLogger(__name__).warning("Fictional team imported once: %s", counts)
