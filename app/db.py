"""SQLite storage layer.

One file holds drafts, imported novels, chapters/scenes, 爽点 cards, vectors,
inspirations and background-job state. FTS5 provides the lexical recall tier.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS novels (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    author TEXT DEFAULT '',
    genre TEXT DEFAULT '',
    kind TEXT NOT NULL DEFAULT 'draft',
    synopsis TEXT DEFAULT '',
    role_map TEXT DEFAULT '{}',
    content TEXT DEFAULT '',
    word_count INTEGER DEFAULT 0,
    status TEXT DEFAULT 'ready',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS chapters (
    id TEXT PRIMARY KEY,
    novel_id TEXT NOT NULL,
    idx INTEGER NOT NULL,
    title TEXT NOT NULL,
    content TEXT NOT NULL,
    word_count INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_chapters_novel ON chapters(novel_id, idx);

CREATE TABLE IF NOT EXISTS scenes (
    id TEXT PRIMARY KEY,
    chapter_id TEXT NOT NULL,
    novel_id TEXT NOT NULL,
    idx INTEGER NOT NULL,
    text TEXT NOT NULL,
    word_count INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_scenes_novel ON scenes(novel_id);
CREATE INDEX IF NOT EXISTS idx_scenes_chapter ON scenes(chapter_id, idx);

CREATE TABLE IF NOT EXISTS beats (
    id TEXT PRIMARY KEY,
    novel_id TEXT NOT NULL,
    chapter_id TEXT,
    scene_id TEXT,
    kind TEXT NOT NULL DEFAULT 'trope',
    type TEXT NOT NULL,
    title TEXT NOT NULL,
    summary TEXT DEFAULT '',
    mechanism TEXT DEFAULT '',
    template TEXT DEFAULT '',
    excerpt TEXT DEFAULT '',
    tags TEXT DEFAULT '[]',
    intensity INTEGER DEFAULT 3,
    quality REAL DEFAULT 0,
    position REAL DEFAULT 0,
    payload TEXT DEFAULT '{}',
    source TEXT DEFAULT 'rule',
    chapter_title TEXT DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_beats_novel ON beats(novel_id);
CREATE INDEX IF NOT EXISTS idx_beats_type ON beats(type);
CREATE INDEX IF NOT EXISTS idx_beats_intensity ON beats(intensity);

CREATE VIRTUAL TABLE IF NOT EXISTS beats_fts USING fts5(
    beat_id UNINDEXED,
    tokens
);

CREATE TABLE IF NOT EXISTS embeddings (
    owner_type TEXT NOT NULL,
    owner_id TEXT NOT NULL,
    model TEXT NOT NULL,
    dim INTEGER NOT NULL,
    vector BLOB NOT NULL,
    PRIMARY KEY (owner_type, owner_id, model)
);

CREATE TABLE IF NOT EXISTS inspirations (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    content TEXT DEFAULT '',
    tags TEXT DEFAULT '[]',
    source_beat_ids TEXT DEFAULT '[]',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    novel_id TEXT DEFAULT '',
    status TEXT NOT NULL,
    progress REAL DEFAULT 0,
    message TEXT DEFAULT '',
    result TEXT DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS chat_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    novel_id TEXT,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    meta TEXT DEFAULT '{}',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_chat_session ON chat_messages(session_id, id);

CREATE TABLE IF NOT EXISTS checkpoints (
    id TEXT PRIMARY KEY,
    novel_id TEXT NOT NULL,
    label TEXT DEFAULT '',
    source TEXT DEFAULT 'manual',
    content TEXT NOT NULL,
    word_count INTEGER DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_checkpoints_novel ON checkpoints(novel_id, created_at DESC);

CREATE TABLE IF NOT EXISTS extract_checkpoints (
    novel_id TEXT PRIMARY KEY,
    signature TEXT NOT NULL DEFAULT '',
    data TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS extract_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    novel_id TEXT NOT NULL,
    job_id TEXT DEFAULT '',
    stage TEXT DEFAULT '',
    status TEXT DEFAULT '',
    message TEXT DEFAULT '',
    detail TEXT DEFAULT '{}',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_extract_logs_novel ON extract_logs(novel_id, id);
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def connect() -> sqlite3.Connection:
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(config.DB_PATH), timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


@contextmanager
def db() -> Iterator[sqlite3.Connection]:
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    config.ensure_dirs()
    with db() as conn:
        conn.executescript(SCHEMA)
        _migrate_card_columns(conn)
        _migrate_novel_columns(conn)
        _migrate_job_columns(conn)


def _migrate_job_columns(conn: sqlite3.Connection) -> None:
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(jobs)")}
    if "novel_id" not in cols:
        conn.execute("ALTER TABLE jobs ADD COLUMN novel_id TEXT DEFAULT ''")
    if "cancel_requested" not in cols:
        conn.execute(
            "ALTER TABLE jobs ADD COLUMN cancel_requested INTEGER NOT NULL DEFAULT 0"
        )


def _migrate_novel_columns(conn: sqlite3.Connection) -> None:
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(novels)")}
    if "role_map" not in cols:
        conn.execute("ALTER TABLE novels ADD COLUMN role_map TEXT DEFAULT '{}'")
    if "rules" not in cols:
        conn.execute("ALTER TABLE novels ADD COLUMN rules TEXT DEFAULT ''")


def _migrate_card_columns(conn: sqlite3.Connection) -> None:
    """Old databases have a beats table without granularity/quality columns."""
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(beats)")}
    additions = (
        ("kind", "TEXT NOT NULL DEFAULT 'trope'"),
        ("quality", "REAL DEFAULT 0"),
        ("payload", "TEXT DEFAULT '{}'"),
    )
    for name, ddl in additions:
        if name not in cols:
            conn.execute(f"ALTER TABLE beats ADD COLUMN {name} {ddl}")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_beats_kind ON beats(kind, quality)")


def row(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    d = dict(row)
    for key in ("tags", "source_beat_ids"):
        if key in d and isinstance(d[key], str):
            try:
                d[key] = json.loads(d[key])
            except (TypeError, ValueError):
                d[key] = []
    if "payload" in d:
        if isinstance(d["payload"], str):
            try:
                parsed = json.loads(d["payload"])
            except (TypeError, ValueError):
                parsed = {}
            d["payload"] = parsed if isinstance(parsed, dict) else {}
        elif not isinstance(d["payload"], dict):
            d["payload"] = {}
    if "role_map" in d:
        if isinstance(d["role_map"], str):
            try:
                parsed = json.loads(d["role_map"])
            except (TypeError, ValueError):
                parsed = {}
            d["role_map"] = parsed if isinstance(parsed, dict) else {}
        elif not isinstance(d["role_map"], dict):
            d["role_map"] = {}
    return d


def rows(items: list[sqlite3.Row]) -> list[dict[str, Any]]:
    return [row(r) for r in items if r is not None]  # type: ignore[misc]


def json_dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def save_embedding(
    conn: sqlite3.Connection,
    owner_type: str,
    owner_id: str,
    model: str,
    vector: list[float],
) -> None:
    from .textproc import pack_vector

    conn.execute(
        "INSERT OR REPLACE INTO embeddings(owner_type, owner_id, model, dim, vector)"
        " VALUES (?, ?, ?, ?, ?)",
        (owner_type, owner_id, model, len(vector), pack_vector(vector)),
    )


def load_embeddings(
    conn: sqlite3.Connection,
    owner_type: str,
    model: str,
    ids: list[str] | None = None,
) -> dict[str, list[float]]:
    from .textproc import unpack_vector

    sql = "SELECT owner_id, vector FROM embeddings WHERE owner_type=? AND model=?"
    params: list[Any] = [owner_type, model]
    if ids is not None:
        if not ids:
            return {}
        placeholders = ",".join("?" for _ in ids)
        sql += f" AND owner_id IN ({placeholders})"
        params.extend(ids)
    return {
        r["owner_id"]: unpack_vector(r["vector"])
        for r in conn.execute(sql, params)
    }


def sync_beat_fts(conn: sqlite3.Connection, beat_id: str, tokens: str) -> None:
    conn.execute("DELETE FROM beats_fts WHERE beat_id=?", (beat_id,))
    conn.execute(
        "INSERT INTO beats_fts(beat_id, tokens) VALUES (?, ?)",
        (beat_id, tokens),
    )


def delete_novel(conn: sqlite3.Connection, novel_id: str) -> None:
    beat_ids = [
        r["id"] for r in conn.execute("SELECT id FROM beats WHERE novel_id=?", (novel_id,))
    ]
    for bid in beat_ids:
        conn.execute("DELETE FROM beats_fts WHERE beat_id=?", (bid,))
        conn.execute(
            "DELETE FROM embeddings WHERE owner_type='beat' AND owner_id=?", (bid,)
        )
    conn.execute("DELETE FROM beats WHERE novel_id=?", (novel_id,))
    conn.execute("DELETE FROM scenes WHERE novel_id=?", (novel_id,))
    conn.execute("DELETE FROM chapters WHERE novel_id=?", (novel_id,))
    conn.execute("DELETE FROM extract_checkpoints WHERE novel_id=?", (novel_id,))
    conn.execute(
        "DELETE FROM embeddings WHERE owner_type='novel' AND owner_id=?", (novel_id,)
    )
    conn.execute("DELETE FROM novels WHERE id=?", (novel_id,))


def update_job(
    conn: sqlite3.Connection,
    job_id: str,
    *,
    status: str | None = None,
    progress: float | None = None,
    message: str | None = None,
    result: Any | None = None,
) -> None:
    sets, params = [], []
    if status is not None:
        sets.append("status=?")
        params.append(status)
    if progress is not None:
        sets.append("progress=?")
        params.append(round(max(0.0, min(1.0, progress)), 3))
    if message is not None:
        sets.append("message=?")
        params.append(message)
    if result is not None:
        sets.append("result=?")
        params.append(json_dumps(result))
    sets.append("updated_at=?")
    params.append(now())
    params.append(job_id)
    conn.execute(f"UPDATE jobs SET {', '.join(sets)} WHERE id=?", params)


def touch_job(conn: sqlite3.Connection, job_id: str) -> None:
    """Heartbeat: keep updated_at fresh while a job is alive."""
    conn.execute(
        "UPDATE jobs SET updated_at=? WHERE id=? AND status IN ('queued','running')",
        (now(), job_id),
    )


def db_path() -> Path:
    return config.DB_PATH
