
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
