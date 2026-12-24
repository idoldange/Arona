import os
import json
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from cryptography.fernet import Fernet
from config import FREE_TIER_DAILY_LIMIT, GLOBAL_DAILY_SOFT_LIMIT
from config import BYOK_DB_PATH as DB_PATH
from utils.openai_compat import CAPABILITIES
import dotenv
dotenv.load_dotenv()

_secret = os.getenv("APIKEY_ENCRYPT_SECRET")
if not _secret:
    _secret = Fernet.generate_key().decode()
    print(f"[apikeys] APIKEY_ENCRYPT_SECRET missing, generated: {_secret}")
_fernet = Fernet(_secret.encode() if isinstance(_secret, str) else _secret)

_KEY_RESET_DATE = None


def _conn():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    c = sqlite3.connect(DB_PATH)
    c.execute("""CREATE TABLE IF NOT EXISTS user_credentials (
        user_id INTEGER PRIMARY KEY,
        keys_encrypted BLOB,
        key_index INTEGER DEFAULT 0,
        added_at TEXT
    )""")
    c.execute("""CREATE TABLE IF NOT EXISTS user_quota (
        user_id INTEGER,
        date TEXT,
        message_count INTEGER DEFAULT 0,
        PRIMARY KEY (user_id, date)
    )""")
    c.execute("""CREATE TABLE IF NOT EXISTS user_model_pref (
        user_id INTEGER PRIMARY KEY,
        model TEXT NOT NULL,
        updated_at TEXT
    )""")
    c.execute("""CREATE TABLE IF NOT EXISTS global_quota (

        date TEXT PRIMARY KEY,
        message_count INTEGER DEFAULT 0
    )""")
    c.execute("""CREATE TABLE IF NOT EXISTS user_endpoint_active (
        user_id INTEGER PRIMARY KEY,
        endpoint_id INTEGER NOT NULL
    )""")
    _ensure_endpoint_schema(c)
    # model used for summaries / personalization, per profile; no row = Gemini
    c.execute("CREATE TABLE IF NOT EXISTS user_endpoint_background (endpoint_id INTEGER PRIMARY KEY, model TEXT NOT NULL)")
    return c


def set_background_model(endpoint_id: int, model: "str | None"):
    with _conn() as c:
        if model is None:
            c.execute("DELETE FROM user_endpoint_background WHERE endpoint_id=?", (endpoint_id,))
        else:
            c.execute("INSERT OR REPLACE INTO user_endpoint_background VALUES (?,?)", (endpoint_id, model))


def get_background(user_id: int) -> "dict | None":
    """Endpoint to run background calls on, None = Gemini."""
    ep = get_endpoint(user_id)
    if not ep:
        return None
    with _conn() as c:
        row = c.execute("SELECT b.model, m.vision, m.audio, m.pdf, m.video FROM user_endpoint_background b "
                        "JOIN user_endpoint_model m ON m.endpoint_id=b.endpoint_id AND m.model=b.model "
                        "WHERE b.endpoint_id=?", (ep["id"],)).fetchone()
    if not row:
        return None
    caps = {x: bool(v) for x, v in zip(CAPABILITIES, row[1:])}
    return {**ep, "model": row[0], "caps": {**caps, "tools": False}}


_READY_PATHS: set = set()


def _ensure_endpoint_schema(c):
    """Create endpoint tables, migrating the legacy single-endpoint schema in place."""
    if DB_PATH in _READY_PATHS:
        return
    cols = [r[1] for r in c.execute("PRAGMA table_info(user_endpoint)").fetchall()]
    if cols and "id" not in cols:
        # Legacy schema: user_endpoint keyed by user_id (one endpoint per user) and
        # user_endpoint_model keyed by user_id. Move to per-profile ids and keep the
        # old endpoint active so existing users see no behaviour change.
        c.execute("ALTER TABLE user_endpoint RENAME TO user_endpoint_legacy")
        has_models = bool(c.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='user_endpoint_model'"
        ).fetchone())
        if has_models:
            c.execute("ALTER TABLE user_endpoint_model RENAME TO user_endpoint_model_legacy")
        c.execute("""CREATE TABLE user_endpoint (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            base_url TEXT NOT NULL,
            key_encrypted BLOB,
            model TEXT NOT NULL
        )""")
        c.execute("""CREATE TABLE user_endpoint_model (
            endpoint_id INTEGER NOT NULL,
            model TEXT NOT NULL,
            vision INTEGER, audio INTEGER, pdf INTEGER, video INTEGER, tools INTEGER,
            PRIMARY KEY (endpoint_id, model)
        )""")
        for uid, base_url, key_enc, model in c.execute(
                "SELECT user_id, base_url, key_encrypted, model FROM user_endpoint_legacy").fetchall():
            cur = c.execute(
                "INSERT INTO user_endpoint (user_id, base_url, key_encrypted, model) VALUES (?,?,?,?)",
                (uid, base_url, key_enc, model))
            eid = cur.lastrowid
            if has_models:
                for row in c.execute(
                        "SELECT model, vision, audio, pdf, video, tools FROM user_endpoint_model_legacy WHERE user_id=?",
                        (uid,)).fetchall():
                    c.execute("INSERT OR IGNORE INTO user_endpoint_model VALUES (?,?,?,?,?,?,?)",
                              (eid, *row))
            c.execute("INSERT OR REPLACE INTO user_endpoint_active (user_id, endpoint_id) VALUES (?,?)",
                      (uid, eid))
        if has_models:
            c.execute("DROP TABLE user_endpoint_model_legacy")
        c.execute("DROP TABLE user_endpoint_legacy")
    else:
        c.execute("""CREATE TABLE IF NOT EXISTS user_endpoint (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            base_url TEXT NOT NULL,
            key_encrypted BLOB,
            model TEXT NOT NULL
        )""")
        c.execute("""CREATE TABLE IF NOT EXISTS user_endpoint_model (
            endpoint_id INTEGER NOT NULL,
            model TEXT NOT NULL,
            vision INTEGER, audio INTEGER, pdf INTEGER, video INTEGER, tools INTEGER,
            PRIMARY KEY (endpoint_id, model)
        )""")
    _READY_PATHS.add(DB_PATH)


def add_endpoint(user_id: int, base_url: str, key: str, models: dict[str, dict],
                 activate: bool = True) -> int:
    """Add (or update the profile with the same base_url for) an endpoint.

    models = {name: caps}; the first one becomes that profile's active model.
    The profile is made active unless activate=False. Returns the endpoint id.
    """
    first = next(iter(models))
    with _conn() as c:
        row = c.execute(
            "SELECT id, key_encrypted FROM user_endpoint WHERE user_id=? AND base_url=? ORDER BY id LIMIT 1",
            (user_id, base_url)).fetchone()
        if row:
            eid, old_key = row
            key_blob = _fernet.encrypt(key.encode()) if key else old_key
            c.execute("UPDATE user_endpoint SET key_encrypted=?, model=? WHERE id=?",
                      (key_blob, first, eid))
            c.execute("DELETE FROM user_endpoint_model WHERE endpoint_id=?", (eid,))
        else:
            cur = c.execute(
                "INSERT INTO user_endpoint (user_id, base_url, key_encrypted, model) VALUES (?,?,?,?)",
                (user_id, base_url, _fernet.encrypt(key.encode()), first))
            eid = cur.lastrowid
        for name, caps in models.items():
            c.execute("INSERT INTO user_endpoint_model VALUES (?,?,?,?,?,?,?)",
                      (eid, name, *[int(bool(caps.get(x))) for x in CAPABILITIES]))
        if activate:
            c.execute(
                "INSERT INTO user_endpoint_active (user_id, endpoint_id) VALUES (?,?) "
                "ON CONFLICT(user_id) DO UPDATE SET endpoint_id=excluded.endpoint_id",
                (user_id, eid))
    return eid


def set_endpoint(user_id: int, base_url: str, key: str, models: dict[str, dict]):
    """Backward-compatible: add/update a profile and make it active."""
    return add_endpoint(user_id, base_url, key, models, activate=True)


def _active_endpoint_id(c, user_id: int) -> "int | None":
    row = c.execute(
        "SELECT a.endpoint_id FROM user_endpoint_active a "
        "JOIN user_endpoint e ON e.id=a.endpoint_id AND e.user_id=a.user_id "
        "WHERE a.user_id=?", (user_id,)).fetchone()
    return row[0] if row else None


def list_endpoints(user_id: int) -> list[dict]:
    """All saved endpoint profiles for user_id (no decrypted keys)."""
    with _conn() as c:
        active_id = _active_endpoint_id(c, user_id)
        rows = c.execute(
            "SELECT id, base_url, model, key_encrypted FROM user_endpoint WHERE user_id=? ORDER BY id",
            (user_id,)).fetchall()
    return [{"id": r[0], "base_url": r[1], "model": r[2], "has_key": bool(r[3]),
             "active": r[0] == active_id} for r in rows]


def get_endpoint(user_id: int, endpoint_id: "int | None" = None) -> "dict | None":
    """Active custom endpoint (or a specific profile) with decrypted key/models, or None.

    Returns None when no endpoint is active (i.e. user is on Gemini default), even if
    saved profiles exist.
    """
    with _conn() as c:
        if endpoint_id is None:
            row = c.execute(
                "SELECT e.id, e.base_url, e.key_encrypted, e.model FROM user_endpoint e "
                "JOIN user_endpoint_active a ON a.endpoint_id=e.id AND a.user_id=e.user_id "
                "WHERE e.user_id=?", (user_id,)).fetchone()
        else:
            row = c.execute(
                "SELECT id, base_url, key_encrypted, model FROM user_endpoint WHERE id=? AND user_id=?",
                (endpoint_id, user_id)).fetchone()
        if not row:
            return None
        rows = c.execute(
            "SELECT model, vision, audio, pdf, video, tools FROM user_endpoint_model "
            "WHERE endpoint_id=? ORDER BY rowid", (row[0],)).fetchall()
    models = {r[0]: {x: bool(v) for x, v in zip(CAPABILITIES, r[1:])} for r in rows}
    return {"id": row[0], "base_url": row[1],
            "key": _fernet.decrypt(row[2]).decode() if row[2] else "",
            "model": row[3], "caps": models.get(row[3], {}), "models": list(models)}


def set_active_endpoint(user_id: int, endpoint_id: "int | None") -> bool:
    """Make endpoint_id active, or pass None for Gemini default. Returns success."""
    with _conn() as c:
        if endpoint_id is None:
            c.execute("DELETE FROM user_endpoint_active WHERE user_id=?", (user_id,))
            return True
        row = c.execute("SELECT id FROM user_endpoint WHERE id=? AND user_id=?",
                        (endpoint_id, user_id)).fetchone()
        if not row:
            return False
        c.execute(
            "INSERT INTO user_endpoint_active (user_id, endpoint_id) VALUES (?,?) "
            "ON CONFLICT(user_id) DO UPDATE SET endpoint_id=excluded.endpoint_id",
            (user_id, endpoint_id))
        return True


def set_endpoint_model(user_id: int, model: str, endpoint_id: "int | None" = None) -> bool:
    with _conn() as c:
        eid = endpoint_id if endpoint_id is not None else _active_endpoint_id(c, user_id)
        if eid is None:
            return False
        return c.execute("UPDATE user_endpoint SET model=? WHERE id=? AND user_id=?",
                         (model, eid, user_id)).rowcount > 0


def set_endpoint_caps(user_id: int, model: str, enabled: list[str],
                      endpoint_id: "int | None" = None) -> bool:
    with _conn() as c:
        eid = endpoint_id if endpoint_id is not None else _active_endpoint_id(c, user_id)
        if eid is None:
            return False
        return c.execute(
            "UPDATE user_endpoint_model SET vision=?, audio=?, pdf=?, video=?, tools=? "
            "WHERE endpoint_id=? AND model=?",
            (*[int(x in enabled) for x in CAPABILITIES], eid, model)).rowcount > 0


def remove_endpoint(user_id: int, endpoint_id: "int | None" = None) -> bool:
    """Remove one profile (endpoint_id given) or all profiles for the user (None).

    Removing the active profile clears the active selection, so the user falls back
    to Gemini default. Returns True if anything was removed.
    """
    with _conn() as c:
        if endpoint_id is None:
            ids = [r[0] for r in c.execute("SELECT id FROM user_endpoint WHERE user_id=?",
                                           (user_id,)).fetchall()]
            for eid in ids:
                c.execute("DELETE FROM user_endpoint_model WHERE endpoint_id=?", (eid,))
            c.execute("DELETE FROM user_endpoint WHERE user_id=?", (user_id,))
            c.execute("DELETE FROM user_endpoint_active WHERE user_id=?", (user_id,))
            return bool(ids)
        row = c.execute("SELECT id FROM user_endpoint WHERE id=? AND user_id=?",
                        (endpoint_id, user_id)).fetchone()
        if not row:
            return False
        c.execute("DELETE FROM user_endpoint_model WHERE endpoint_id=?", (endpoint_id,))
        c.execute("DELETE FROM user_endpoint WHERE id=?", (endpoint_id,))
        c.execute("DELETE FROM user_endpoint_active WHERE user_id=? AND endpoint_id=?",
                  (user_id, endpoint_id))
        return True


def _enc(keys: list[str]) -> bytes:
    return _fernet.encrypt(json.dumps(keys).encode())


def _clean(k: str) -> str:
    return k.strip().strip('"\'').strip()


def _dec(blob: bytes) -> list[str]:
    keys = json.loads(_fernet.decrypt(blob).decode())
    return [_clean(k) for k in keys if _clean(k)]


def _today() -> str:
    pacific = datetime.now(timezone.utc) - timedelta(hours=8)
    return pacific.date().isoformat()


def add_keys(user_id: int, raw: str) -> list[str]:
    new_keys = [_clean(k) for k in raw.split(",") if _clean(k)]
    existing = get_keys(user_id) or []
    keys = existing + new_keys
    with _conn() as c:
        c.execute(
            "INSERT INTO user_credentials (user_id, keys_encrypted, key_index, added_at) VALUES (?,?,0,?) "
            "ON CONFLICT(user_id) DO UPDATE SET keys_encrypted=excluded.keys_encrypted",
            (user_id, _enc(keys), time.strftime("%Y-%m-%d %H:%M:%S"))
        )
    with _conn() as c:
        c.execute("UPDATE user_credentials SET key_index=0 WHERE user_id=?", (user_id,))
    return keys


def remove_key(user_id: int, index: int) -> "str | None":
    keys = get_keys(user_id) or []
    if index < 1 or index > len(keys):
        return None
    removed = keys.pop(index - 1)
    with _conn() as c:
        if keys:
            c.execute("UPDATE user_credentials SET keys_encrypted=?, key_index=0 WHERE user_id=?", (_enc(keys), user_id))
        else:
            c.execute("UPDATE user_credentials SET keys_encrypted=NULL, key_index=0 WHERE user_id=?", (user_id,))
    return removed


def mask_key(key: str) -> str:
    if len(key) <= 8:
        return "****"
    return f"{key[:4]}...{key[-4:]}"


def remove_keys(user_id: int):
    with _conn() as c:
        c.execute("UPDATE user_credentials SET keys_encrypted=NULL, key_index=0 WHERE user_id=?", (user_id,))


def get_keys(user_id: int):
    with _conn() as c:
        row = c.execute("SELECT keys_encrypted FROM user_credentials WHERE user_id=?", (user_id,)).fetchone()
    if not row or not row[0]:
        return None
    return _dec(row[0])


def rotate_key(user_id: int):
    with _conn() as c:
        row = c.execute("SELECT keys_encrypted, key_index FROM user_credentials WHERE user_id=?", (user_id,)).fetchone()
        if not row or not row[0]:
            return
        keys = _dec(row[0])
        new_idx = (row[1] + 1) % len(keys)
        c.execute("UPDATE user_credentials SET key_index=? WHERE user_id=?", (new_idx, user_id))


def has_own_key(user_id: int) -> bool:
    return bool(get_keys(user_id))


def check_quota(user_id: int, ignore_own_key: bool = False) -> bool:
    """Check whether user_id can still send a free-tier message today.

    By default, users with their own stored key(s) always pass (unlimited).
    Pass ignore_own_key=True to check the *free-tier* limit itself regardless of
    whether the user has own keys stored — used when a BYOK user's own keys have
    all failed for this request and the bot needs to know whether it's allowed to
    fall back to the shared free key pool.
    """
    if not ignore_own_key and (has_own_key(user_id) or get_endpoint(user_id)):
        return True
    with _conn() as c:
        row = c.execute("SELECT message_count FROM user_quota WHERE user_id=? AND date=?", (user_id, _today())).fetchone()
    used = row[0] if row else 0
    if used >= FREE_TIER_DAILY_LIMIT:
        return False
    if GLOBAL_DAILY_SOFT_LIMIT:
        with _conn() as c:
            g = c.execute("SELECT message_count FROM global_quota WHERE date=?", (_today(),)).fetchone()
        if g and g[0] >= GLOBAL_DAILY_SOFT_LIMIT:
            return False
    return True


def increment_quota(user_id: int, ignore_own_key: bool = False):
    """Record one free-tier message used today.

    By default a no-op for users with their own stored key(s) (unlimited, nothing to
    track). Pass ignore_own_key=True to force the increment anyway — used when a BYOK
    user actually fell back to a shared free key for this request, so that usage still
    counts against their free-tier allowance.
    """
    if not ignore_own_key and (has_own_key(user_id) or get_endpoint(user_id)):
        return
    today = _today()
    with _conn() as c:
        c.execute(
            "INSERT INTO user_quota (user_id, date, message_count) VALUES (?,?,1) "
            "ON CONFLICT(user_id, date) DO UPDATE SET message_count=message_count+1",
            (user_id, today)
        )
        c.execute(
            "INSERT INTO global_quota (date, message_count) VALUES (?,1) "
            "ON CONFLICT(date) DO UPDATE SET message_count=message_count+1",
            (today,)
        )


def get_quota_status(user_id: int, ignore_own_key: bool = False):
    """Return (used, limit) for the free-tier allowance.

    By default returns (None, None) for users with their own stored key(s) (unlimited).
    Pass ignore_own_key=True to get the underlying free-tier usage numbers regardless
    (e.g. to report how much of the free-tier fallback a BYOK user has used today).
    """
    if not ignore_own_key and (has_own_key(user_id) or get_endpoint(user_id)):
        return None, None
    with _conn() as c:
        row = c.execute("SELECT message_count FROM user_quota WHERE user_id=? AND date=?", (user_id, _today())).fetchone()
    used = row[0] if row else 0
    return used, FREE_TIER_DAILY_LIMIT


def check_daily_reset():
    global _KEY_RESET_DATE
    today = _today()
    if _KEY_RESET_DATE != today:
        _KEY_RESET_DATE = today


def delete_all(user_id: int):
    with _conn() as c:
        c.execute("DELETE FROM user_credentials WHERE user_id=?", (user_id,))
        c.execute("DELETE FROM user_quota WHERE user_id=?", (user_id,))
        c.execute("DELETE FROM user_model_pref WHERE user_id=?", (user_id,))
    remove_endpoint(user_id)
    from utils import gen_settings  # imported here: gen_settings imports this module
    gen_settings.delete(user_id)


def get_model_pref(user_id: int) -> "str | None":
    with _conn() as c:
        row = c.execute("SELECT model FROM user_model_pref WHERE user_id=?", (user_id,)).fetchone()
    return row[0] if row and row[0] else None


def set_model_pref(user_id: int, model: str):
    with _conn() as c:
        c.execute(
            "INSERT INTO user_model_pref (user_id, model, updated_at) VALUES (?,?,?) "
            "ON CONFLICT(user_id) DO UPDATE SET model=excluded.model, updated_at=excluded.updated_at",
            (user_id, model, time.strftime("%Y-%m-%d %H:%M:%S")),
        )


def clear_model_pref(user_id: int):
    with _conn() as c:
        c.execute("DELETE FROM user_model_pref WHERE user_id=?", (user_id,))


import aiohttp

GEMINI_VALIDATE_URL = "https://generativelanguage.googleapis.com/v1beta/models"
_REJECT_STATUSES = (400, 401, 403)


async def validate_key(session: aiohttp.ClientSession, key: str) -> tuple[bool, "str | None"]:
    """Check a Gemini key via models.list (does not touch generation quota).

    Returns (is_valid, reason). is_valid is False only on 400/401/403
    (bad/revoked/unauthorized key). Anything else — 429, 5xx, timeout,
    network error — is treated as valid so a transient issue never blocks
    a working key.
    """
    try:
        async with session.get(
            GEMINI_VALIDATE_URL,
            params={"key": key},
            timeout=aiohttp.ClientTimeout(total=10),
        ) as resp:
            if resp.status in _REJECT_STATUSES:
                reason = f"HTTP {resp.status}"
                try:
                    data = await resp.json()
                    msg = data.get("error", {}).get("message")
                    if msg:
                        reason = f"{resp.status}: {msg}"
                except Exception:
                    pass
                return False, reason
            return True, None
    except Exception:
        return True, None


def split_raw_keys(raw: str) -> list[str]:
    return [_clean(k) for k in raw.split(",") if _clean(k)]


_MODEL_EXCLUDE = (
    "embedding", "tts", "image", "live", "audio", "native", "robotics",
    "computer-use", "learnlm", "aqa",
    # Non-chat Gemini models whose name doesn't contain the words above
    "nano-banana",   # image generation
    "transcribe",    # speech-to-text
    "omni",          # omni-modal (image/audio output), not chat LLM
)


async def list_models(session: aiohttp.ClientSession, keys: list[str]) -> tuple["list[str] | None", "str | None"]:
    """List chat-capable Gemini models usable with the given key(s).

    Tries keys in order and returns (models, None) from the first one that works,
    or (None, reason) if every key failed. Models are returned without the
    'models/' prefix, newest names first. Never cached: called on every !arona model.
    """
    last_reason = "no key available"
    for key in keys:
        models: set[str] = set()
        page_token = None
        try:
            while True:
                params = {"key": key, "pageSize": 1000}
                if page_token:
                    params["pageToken"] = page_token
                async with session.get(GEMINI_VALIDATE_URL, params=params, timeout=aiohttp.ClientTimeout(total=15)) as resp:
                    if resp.status != 200:
                        last_reason = f"HTTP {resp.status}"
                        models = set()
                        break
                    data = await resp.json()
                for m in data.get("models", []):
                    name = str(m.get("name", "")).removeprefix("models/")
                    if not name.startswith("gemini-"):
                        continue
                    if "generateContent" not in m.get("supportedGenerationMethods", []):
                        continue
                    if any(x in name for x in _MODEL_EXCLUDE):
                        continue
                    models.add(name)
                page_token = data.get("nextPageToken")
                if not page_token:
                    break
        except Exception as e:
            last_reason = f"{type(e).__name__}"
            continue
        if models:
            return sorted(models, reverse=True), None
    return None, last_reason