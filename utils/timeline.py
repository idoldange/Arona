"""
utils/timeline.py
~~~~~~~~~~~~~~~~~
Memory Lane: a per-user timeline of relationship moments between Sensei and Arona.

Storage: one SQLite file (TIMELINE_DB_PATH). Rows are scoped to the account ROOT
(via migration_keys.resolve_id), so linked/migrated accounts share one timeline.

Design notes:
  * No side effects on import; call initialize() from startup.
  * Writes are cheap and awaited by tool handlers; event hooks use _spawn() so the
    reply path never blocks on the timeline.
  * All user-facing text lives in TEXTS / discord_ui_timeline.py and is English.
"""

from __future__ import annotations

import asyncio
import os
import time

import aiosqlite

from config import TIMELINE_DB_PATH, DB_DIR
from console import console
from utils.migration_keys import resolve_id

# Config

DB_PATH = TIMELINE_DB_PATH
MSG_BANK_PATH = os.path.join(DB_DIR, "msg_bank.db")

MAX_MOMENTS_PER_USER = 300   # protected kinds (meet/special) are never pruned
PAGE_SIZE = 5
TITLE_LIMIT = 80
BODY_LIMIT = 500

KIND_ICONS = {
    "meet": "🌱",
    "rank_up": "⭐",
    "special": "💫",
    "quote": "💬",
    "gacha": "🎀",
    "chess": "♟️",
    "manual": "✨",
}
_PROTECTED_KINDS = ("meet", "special")

TEXTS = {
    "meet_title": "First meeting",
    "meet_body": "The day Sensei and Arona first talked.",
    "rank_title": "Bond rank: {rank}",
    "rank_body": "Where Sensei and Arona stood when this timeline began.",
}

# Helpers


def _uid(user_id) -> str:
    """Resolve a Discord user id to its account root so linked accounts share data."""
    try:
        return resolve_id(str(user_id))
    except Exception:
        return str(user_id)


def _clean(text, limit: int) -> str:
    return " ".join(str(text or "").split())[:limit].strip()


def _row_to_dict(row) -> dict:
    return {
        "id": row[0],
        "kind": row[1],
        "title": row[2],
        "body": row[3],
        "created_at": row[4],
    }


def format_date(ts: float) -> str:
    try:
        return time.strftime("%b %d, %Y", time.localtime(float(ts)))
    except Exception:
        return "Unknown date"


def format_moment(moment: dict, *, show_id: bool = False) -> str:
    icon = KIND_ICONS.get(moment.get("kind"), "✨")
    line = f"{icon} **{format_date(moment.get('created_at'))}** — {moment.get('title', '')}"
    body = moment.get("body")
    if body:
        line += "\n   " + body
    if show_id:
        line += f"  [id {moment.get('id')}]"
    return line


def _spawn(coro) -> None:
    """Fire-and-forget a timeline write without ever breaking the caller."""
    async def _runner():
        try:
            await coro
        except Exception as e:
            console.log(f"[timeline] background write failed: {e}", "WARN")
    try:
        asyncio.create_task(_runner())
    except RuntimeError:
        try:
            coro.close()
        except Exception:
            pass


# Public alias for event hooks (same fire-and-forget behavior).
spawn = _spawn


# Storage


async def initialize() -> None:
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS moments (
                id            INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id       TEXT NOT NULL,
                guild_id      TEXT,
                kind          TEXT NOT NULL,
                title         TEXT NOT NULL,
                body          TEXT,
                dedupe_key    TEXT UNIQUE,
                source_msg_id TEXT,
                created_at    REAL NOT NULL
            )
        """)
        await db.execute(
            "CREATE INDEX IF NOT EXISTS idx_moments_user ON moments(user_id, created_at DESC)"
        )
        await db.commit()
    console.log("[timeline] Memory Lane DB ready.", "DEBUG")


async def _prune(db, uid: str) -> None:
    """Keep at most MAX_MOMENTS_PER_USER non-protected rows; protected rows always stay."""
    placeholders = ",".join("?" for _ in _PROTECTED_KINDS)
    await db.execute(
        f"""
        DELETE FROM moments
        WHERE user_id = ?
          AND kind NOT IN ({placeholders})
          AND id NOT IN (
              SELECT id FROM moments
              WHERE user_id = ?
              ORDER BY created_at DESC, id DESC
              LIMIT ?
          )
        """,
        (uid, *_PROTECTED_KINDS, uid, MAX_MOMENTS_PER_USER),
    )


async def add_moment(
    user_id,
    kind: str,
    title: str,
    *,
    body: str | None = None,
    guild_id=None,
    source_msg_id=None,
    dedupe_key: str | None = None,
    created_at: float | None = None,
) -> int | None:
    """Insert one moment. Returns the row id, or None if empty/duplicate/failed."""
    uid = _uid(user_id)
    kind = kind if kind in KIND_ICONS else "manual"
    title = _clean(title, TITLE_LIMIT)
    if not title:
        return None
    body = _clean(body, BODY_LIMIT) if body else None
    if dedupe_key:
        dedupe_key = f"{uid}:{dedupe_key}"
    ts = float(created_at if created_at is not None else time.time())

    try:
        async with aiosqlite.connect(DB_PATH) as db:
            cur = await db.execute(
                """
                INSERT OR IGNORE INTO moments
                    (user_id, guild_id, kind, title, body, dedupe_key, source_msg_id, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    uid,
                    str(guild_id) if guild_id is not None else None,
                    kind,
                    title,
                    body,
                    dedupe_key,
                    str(source_msg_id) if source_msg_id is not None else None,
                    ts,
                ),
            )
            if cur.rowcount == 0:
                await db.commit()
                return None
            row_id = cur.lastrowid
            await _prune(db, uid)
            await db.commit()
        return row_id
    except Exception as e:
        console.log(f"[timeline] add_moment failed for user={uid}: {e}", "WARN")
        return None


async def get_moments(user_id, *, limit: int = PAGE_SIZE, offset: int = 0) -> list[dict]:
    uid = _uid(user_id)
    limit = max(1, min(int(limit), 50))
    offset = max(0, int(offset))
    try:
        async with aiosqlite.connect(DB_PATH) as db:
            cur = await db.execute(
                """
                SELECT id, kind, title, body, created_at
                FROM moments WHERE user_id = ?
                ORDER BY created_at DESC, id DESC
                LIMIT ? OFFSET ?
                """,
                (uid, limit, offset),
            )
            rows = await cur.fetchall()
        return [_row_to_dict(r) for r in rows]
    except Exception as e:
        console.log(f"[timeline] get_moments failed for user={uid}: {e}", "WARN")
        return []


async def count_moments(user_id) -> int:
    uid = _uid(user_id)
    try:
        async with aiosqlite.connect(DB_PATH) as db:
            cur = await db.execute("SELECT COUNT(*) FROM moments WHERE user_id = ?", (uid,))
            row = await cur.fetchone()
        return int(row[0]) if row else 0
    except Exception as e:
        console.log(f"[timeline] count_moments failed for user={uid}: {e}", "WARN")
        return 0


async def clear_moments(user_id) -> int:
    uid = _uid(user_id)
    try:
        async with aiosqlite.connect(DB_PATH) as db:
            cur = await db.execute("DELETE FROM moments WHERE user_id = ?", (uid,))
            deleted = cur.rowcount or 0
            await db.commit()
        console.log(f"[timeline] cleared {deleted} moments for user={uid}", "INFO")
        return deleted
    except Exception as e:
        console.log(f"[timeline] clear_moments failed for user={uid}: {e}", "WARN")
        return 0


async def delete_moment(user_id, moment_id: int) -> bool:
    uid = _uid(user_id)
    try:
        async with aiosqlite.connect(DB_PATH) as db:
            cur = await db.execute(
                "DELETE FROM moments WHERE id = ? AND user_id = ?", (int(moment_id), uid)
            )
            deleted = cur.rowcount or 0
            await db.commit()
        return deleted > 0
    except Exception as e:
        console.log(f"[timeline] delete_moment failed: {e}", "WARN")
        return False


async def merge_into(source_id, target_id) -> dict:
    """Move all moments from a linked account to its root, skipping duplicates."""
    src, dst = str(source_id), str(target_id)
    if src == dst:
        return {"moved": 0, "skipped": 0}

    moved = skipped = 0
    try:
        async with aiosqlite.connect(DB_PATH) as db:
            cur = await db.execute(
                """SELECT kind, title, body, dedupe_key, created_at
                   FROM moments WHERE user_id = ? ORDER BY created_at ASC""",
                (src,),
            )
            rows = await cur.fetchall()

            for kind, title, body, dedupe_key, created_at in rows:
                dup = await db.execute(
                    """SELECT 1 FROM moments
                       WHERE user_id = ? AND kind = ? AND title = ? AND created_at = ?
                       LIMIT 1""",
                    (dst, kind, title, created_at),
                )
                if await dup.fetchone():
                    skipped += 1
                    continue
                new_key = None
                if dedupe_key:
                    tail = dedupe_key[len(src) + 1:] if dedupe_key.startswith(src + ":") else dedupe_key
                    new_key = f"{dst}:{tail}"
                try:
                    await db.execute(
                        """INSERT INTO moments
                               (user_id, kind, title, body, dedupe_key, created_at)
                           VALUES (?, ?, ?, ?, ?, ?)""",
                        (dst, kind, title, body, new_key, created_at),
                    )
                    moved += 1
                except Exception:
                    skipped += 1

            await db.execute("DELETE FROM moments WHERE user_id = ?", (src,))
            await _prune(db, dst)
            await db.commit()
    except Exception as e:
        console.log(f"[timeline] merge_into failed {src}->{dst}: {e}", "WARN")
    return {"moved": moved, "skipped": skipped}


async def copy_into(source_id, target_id) -> dict:
    """Copy moments to another account without deleting the source (used on unlink)."""
    src, dst = str(source_id), str(target_id)
    if src == dst:
        return {"copied": 0, "skipped": 0}

    copied = skipped = 0
    try:
        async with aiosqlite.connect(DB_PATH) as db:
            cur = await db.execute(
                """SELECT kind, title, body, dedupe_key, created_at
                   FROM moments WHERE user_id = ? ORDER BY created_at ASC""",
                (src,),
            )
            for kind, title, body, dedupe_key, created_at in await cur.fetchall():
                dup = await db.execute(
                    """SELECT 1 FROM moments
                       WHERE user_id = ? AND kind = ? AND title = ? AND created_at = ?
                       LIMIT 1""",
                    (dst, kind, title, created_at),
                )
                if await dup.fetchone():
                    skipped += 1
                    continue
                new_key = None
                if dedupe_key:
                    tail = dedupe_key[len(src) + 1:] if dedupe_key.startswith(src + ":") else dedupe_key
                    new_key = f"{dst}:{tail}"
                try:
                    await db.execute(
                        """INSERT INTO moments
                               (user_id, kind, title, body, dedupe_key, created_at)
                           VALUES (?, ?, ?, ?, ?, ?)""",
                        (dst, kind, title, body, new_key, created_at),
                    )
                    copied += 1
                except Exception:
                    skipped += 1
            await _prune(db, dst)
            await db.commit()
    except Exception as e:
        console.log(f"[timeline] copy_into failed {src}->{dst}: {e}", "WARN")
    return {"copied": copied, "skipped": skipped}


async def ensure_seeded(user_id) -> None:
    """Backfill an honest starting point for users who predate this feature.

    Idempotent: guarded by seed dedupe keys, so it can run on every access.
    """
    uid = _uid(user_id)
    try:
        async with aiosqlite.connect(DB_PATH) as db:
            cur = await db.execute(
                "SELECT 1 FROM moments WHERE user_id = ? AND dedupe_key LIKE ? LIMIT 1",
                (uid, "%:seed:%"),
            )
            if await cur.fetchone():
                return
    except Exception:
        return

    # 1. First meeting — earliest real message from this Sensei, if we have history.
    first_ts = None
    try:
        if os.path.exists(MSG_BANK_PATH):
            async with aiosqlite.connect(MSG_BANK_PATH) as mdb:
                cur = await mdb.execute(
                    "SELECT MIN(created_at) FROM messages WHERE user_id = ? AND is_bot = 0",
                    (uid,),
                )
                row = await cur.fetchone()
                first_ts = row[0] if row else None
    except Exception:
        first_ts = None

    await add_moment(
        uid,
        "meet",
        TEXTS["meet_title"],
        body=TEXTS["meet_body"],
        dedupe_key="seed:meet",
        created_at=first_ts or time.time(),
    )

    # 2. Current bond snapshot — a truthful "where we are now", not fake history.
    try:
        from affection import bond as _bond
        b = _bond.get(int(uid))
        if b > 0:
            await add_moment(
                uid,
                "manual",
                TEXTS["rank_title"].format(rank=_bond.rank_name(b)),
                body=TEXTS["rank_body"],
                dedupe_key="seed:rank",
            )
    except Exception as e:
        console.log(f"[timeline] bond snapshot skipped: {e}", "DEBUG")
