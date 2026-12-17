"""One-time import of the existing coach into an empty hosted database."""

import json
import os
import re


def import_owner(db) -> None:
    raw = os.environ.get("AI_COACH_INITIAL_OWNER")
    if not raw:
        return
    try:
        owner = json.loads(raw)
        valid = (isinstance(owner, dict) and set(owner) == {"id", "login", "name", "password_hash"}
                 and type(owner["id"]) is int and 0 < owner["id"] < 2**63
                 and isinstance(owner["login"], str) and re.fullmatch(r"[a-z0-9_.-]{3,40}", owner["login"])
                 and isinstance(owner["name"], str) and 3 <= len(owner["name"]) <= 150
                 and isinstance(owner["password_hash"], str)
                 and re.fullmatch(r"[a-f0-9]{32}:[a-f0-9]{128}", owner["password_hash"]))
        if not valid:
            raise ValueError()
    except (ValueError, TypeError, KeyError):
        raise RuntimeError("Некорректная настройка переноса владельца; её значение не выводится.") from None
    existing = db.execute("SELECT id, role FROM accounts WHERE login=%s", (owner["login"],)).fetchone()
    if existing is not None and existing["id"] == owner["id"] and existing["role"] == "coach":
        return  # A later deploy must never reset an edited profile or password.
    if db.execute("SELECT EXISTS (SELECT 1 FROM accounts) AS present").fetchone()["present"]:
        raise RuntimeError("Перенос владельца разрешён только в пустую базу. Существующие аккаунты не изменены.")
    db.execute("INSERT INTO accounts (id, login, name, password_hash, role) VALUES (%s,%s,%s,%s,'coach')",
               (owner["id"], owner["login"], owner["name"], owner["password_hash"]))
    db.execute("SELECT setval(pg_get_serial_sequence('accounts','id'), (SELECT max(id) FROM accounts), true)")
