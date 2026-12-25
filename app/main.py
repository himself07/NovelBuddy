"""FastAPI application."""

from __future__ import annotations

import asyncio
import json
import os
import re
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import agent, db, editops, extract, llm, retrieve, seed
from . import agent_assets
from . import cards as cards_module
from . import chapters as chapters_module
from . import extract_state
from . import lint as lint_module
from . import skills_store
from . import story_state
from . import memory_index
from . import mentions as mentions_module
from . import search as search_module
from . import tools as tools_module
from . import workspace as workspace_module
from .config import (
    DB_PATH,
    STATIC_DIR,
    clear_model_settings,
    model_settings_status,
    save_model_settings,
)
from .diff import build_edit
from .taxonomy import BEAT_TYPES, CARD_KINDS
from .textproc import indent_paragraphs, normalize_text, word_count


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init_db()
    _reclaim_stale_jobs()
    await seed.ensure_seed()
    workspace_module.ensure_all_drafts()
    janitor = asyncio.create_task(_job_janitor())
    try:
        yield
    finally:
        janitor.cancel()
        try:
            await janitor
        except asyncio.CancelledError:
            pass
        await llm.aclose()


app = FastAPI(title="NovelBuddy", lifespan=lifespan)


# --------------------------------------------------------------------------
# Models
# --------------------------------------------------------------------------

class NovelCreate(BaseModel):
    title: str = "未命名作品"
    author: str = ""
    genre: str = ""
    content: str = ""


class NovelUpdate(BaseModel):
    title: str | None = None
    author: str | None = None
    genre: str | None = None
    content: str | None = None


class ImportPayload(BaseModel):
    title: str = "未命名参考作品"
    author: str = ""
    genre: str = ""
    content: str
    use_llm: bool = True


class ChatRequest(BaseModel):
    mode: str = Field("fast", pattern="^(fast|deep)$")
    message: str
    history: list[dict[str, Any]] = []
    novel_id: str | None = None
    draft: str | None = None
    selection: str | None = None
    selection_start: int | None = None
    selection_end: int | None = None
    context_chapters: list[int] = []
    kb_novel_ids: list[str] = []
    mentions: list[dict[str, Any]] = []
    path: str | None = None
    file_text: str | None = None
    session_id: str = "default"


class ChapterPreviewRequest(BaseModel):
    content: str = ""


class CheckpointCreate(BaseModel):
    label: str = ""
    source: str = "manual"


class RulesUpdate(BaseModel):
    rules: str = ""


class BookSearchRequest(BaseModel):
    content: str = ""
    q: str = ""
    limit: int = 50


class LintRequest(BaseModel):
    content: str = ""
    rules: str | None = None


class BatchReplaceRequest(BaseModel):
    content: str = ""
    find: str = ""
    replace: str = ""
    chapters: list[int] = []


class FileWrite(BaseModel):
    path: str
    content: str = ""
    base: str | None = None


class FileCreate(BaseModel):
    path: str
    content: str = ""


class InspirationCreate(BaseModel):
    title: str
    content: str = ""
    tags: str = ""


class SkillCreate(BaseModel):
    name: str = ""
    content: str = ""


class SkillUpdate(BaseModel):
    content: str = ""


class SkillImport(BaseModel):
    content: str = ""
    name: str = ""
    overwrite: bool = False


class SkillChatRequest(BaseModel):
    message: str
    history: list[dict[str, Any]] = []


class AssetCreate(BaseModel):
    name: str = ""
    content: str = ""


class AssetUpdate(BaseModel):
    content: str = ""


class AssetChatRequest(BaseModel):
    message: str
    history: list[dict[str, Any]] = []
    asset_type: str = "all"


class ModelConfigPayload(BaseModel):
    provider: str = "custom"
    api_key: str = ""
    base_url: str = ""
    model: str = ""
    temperature: float = 0.7


class StoryCheckRequest(BaseModel):
    chapter: int = 0
    text: str = ""


class StoryTrackingRequest(BaseModel):
    chapter: int = 1
    summary: str = ""
    changes: dict[str, Any] = {}


class BeatUpdateRequest(BaseModel):
    title: str | None = None
    summary: str | None = None
    goal: str | None = None
    outcome: str | None = None
    steps: list[dict[str, Any]] | None = None
    lines: dict[str, Any] | None = None
    impact: dict[str, Any] | None = None
    quotes: list[Any] | None = None
    tags: list[str] | str | None = None
    intensity: int | None = None
    quality: float | None = None


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------

def sse(data: dict[str, Any]) -> str:
    return f"data: {json.dumps(data, ensure_ascii=False)}\n\n"


def _decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8", "gb18030", "gbk", "utf-16"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="ignore")


def clean_import_title(filename: str) -> str:
    name = Path(filename or "").name
    stem = Path(name).stem
    stem = re.sub(r"^[\s\d._\-、]+", "", stem)
    stem = stem.strip("《》【】[]()（） ")
    stem = re.sub(r"\s+", " ", stem)
    return (stem or "未命名参考作品")[:60]


def _assert_novel(conn, novel_id: str) -> dict[str, Any]:
    row = db.row(conn.execute("SELECT * FROM novels WHERE id=?", (novel_id,)).fetchone())
    if not row:
        raise HTTPException(404, "novel not found")
    return row


_extract_sem = asyncio.Semaphore(3)
_extract_tasks: set[asyncio.Task] = set()
HEARTBEAT_SECONDS = 10
STALE_AFTER_SECONDS = 120


def _cutoff_iso(seconds: int) -> str:
    return (datetime.now(timezone.utc) - timedelta(seconds=seconds)).isoformat(
        timespec="seconds"
    )


def _is_stale(updated_at: str | None) -> bool:
    if not updated_at:
        return True
    try:
        ts = datetime.fromisoformat(updated_at)
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
    except ValueError:
        return True
    return (datetime.now(timezone.utc) - ts).total_seconds() > STALE_AFTER_SECONDS


def _reclaim_stale_jobs() -> int:
    """Turn orphaned jobs (process died / task lost) into resumable interrupted jobs."""
    cutoff = _cutoff_iso(STALE_AFTER_SECONDS)
    reclaimed = 0
    with db.db() as conn:
        rows = conn.execute(
            "SELECT id, novel_id, result FROM jobs WHERE status IN ('queued','running')"
            " AND updated_at < ?",
            (cutoff,),
        ).fetchall()
        for r in rows:
            job_id = r["id"]
            novel_id = r["novel_id"] or ""
            try:
                result = json.loads(r["result"] or "{}")
            except (TypeError, ValueError):
                result = {}
            if not isinstance(result, dict):
                result = {}
            state = extract_state.peek(novel_id) if novel_id else None
            result["interrupted"] = True
            result["resumable"] = bool(state)
            if state:
                chapters = state.get("chapters") or {}
                result.setdefault("partial", {
                    "chapters_done": len(chapters),
                    "total_chapters": state.get("total_chapters") or 0,
                    "base_published": bool(state.get("base_published")),
                })
            db.update_job(
                conn,
                job_id,
                status="interrupted",
                message="任务因服务重启或长时间无响应而中断，进度已保存，可继续拆解",
                result=result,
            )
            if novel_id:
                conn.execute(
                    "UPDATE novels SET status='interrupted'"
                    " WHERE id=? AND status='processing'",
                    (novel_id,),
                )
            reclaimed += 1
    return reclaimed


async def _job_janitor() -> None:
    while True:
        await asyncio.sleep(30)
        try:
            _reclaim_stale_jobs()
        except Exception:
            pass


async def _job_heartbeat(job_id: str) -> None:
    while True:
        await asyncio.sleep(HEARTBEAT_SECONDS)
        try:
            with db.db() as conn:
                db.touch_job(conn, job_id)
        except Exception:
            pass


def _launch_extract_job(job_id: str, novel_id: str, use_llm: bool) -> None:
    task = asyncio.create_task(_run_extract_job(job_id, novel_id, use_llm))
    _extract_tasks.add(task)
    task.add_done_callback(_extract_tasks.discard)


def _active_extract_job(conn, novel_id: str) -> str | None:
    row = conn.execute(
        "SELECT id FROM jobs WHERE novel_id=? AND kind IN ('extract','stories')"
        " AND status IN ('queued','running') ORDER BY created_at DESC LIMIT 1",
        (novel_id,),
    ).fetchone()
    return row["id"] if row else None


def _cancel_requested(job_id: str) -> bool:
    with db.db() as conn:
        row = conn.execute(
            "SELECT cancel_requested FROM jobs WHERE id=?", (job_id,)
        ).fetchone()
    return bool(row and row["cancel_requested"])


def _failure_result(
    novel_id: str,
    use_llm: bool,
    error: str,
    exc: BaseException | None = None,
) -> dict[str, Any]:
    state = extract_state.peek(novel_id)
    result: dict[str, Any] = {
        "use_llm": bool(use_llm),
        "resumable": state is not None,
        "error": error,
    }
    snapshot = getattr(exc, "usage_snapshot", None) if exc is not None else None
    if not snapshot and state:
        snapshot = state.get("usage")
    if snapshot:
        result["usage"] = snapshot
    if state:
        chapters = state.get("chapters") or {}
        result["partial"] = {
            "chapters_done": len(chapters),
            "total_chapters": state.get("total_chapters") or 0,
            "beats": sum(
                len((entry or {}).get("beats") or [])
                for entry in chapters.values()
            ),
            "base_published": bool(state.get("base_published")),
        }
    return result


async def _run_extract_job(job_id: str, novel_id: str, use_llm: bool) -> None:
    heartbeat = asyncio.create_task(_job_heartbeat(job_id))
    try:
        async with _extract_sem:
            await _run_extract_job_inner(job_id, novel_id, use_llm)
    finally:
        heartbeat.cancel()
        try:
            await heartbeat
        except asyncio.CancelledError:
            pass


async def _run_extract_job_inner(job_id: str, novel_id: str, use_llm: bool) -> None:
    def progress(p: float, msg: str) -> None:
        with db.db() as conn:
            db.update_job(conn, job_id, progress=p, message=msg, status="running")

    if _cancel_requested(job_id):
        with db.db() as conn:
            db.update_job(
                conn, job_id, status="canceled", message="已取消",
                result=_failure_result(novel_id, use_llm, "已取消"),
            )
            conn.execute(
                "UPDATE novels SET status='interrupted' WHERE id=? AND status='processing'",
                (novel_id,),
            )
        return

    try:
        result = await extract.extract_novel(
            novel_id,
            use_llm=use_llm,
            progress=progress,
            should_cancel=lambda: _cancel_requested(job_id),
            job_id=job_id,
        )
        with db.db() as conn:
            db.update_job(
                conn, job_id, status="done", progress=1.0,
                message="拆解完成", result={**result, "use_llm": use_llm},
            )
    except extract.ExtractionCancelled:
        res = _failure_result(novel_id, use_llm, "已取消")
        res["canceled"] = True
        with db.db() as conn:
            db.update_job(
                conn, job_id, status="canceled",
                message="已取消，进度已保存，可继续拆解", result=res,
            )
            conn.execute(
                "UPDATE novels SET status='interrupted' WHERE id=? AND status='processing'",
                (novel_id,),
            )
    except Exception as exc:
        msg = str(exc)[:400] or exc.__class__.__name__
        extract.log_extract(novel_id, "extract", "error", msg, job_id=job_id)
        res = _failure_result(novel_id, use_llm, msg, exc)
        status = "interrupted" if isinstance(exc, extract.ExtractionPaused) else "error"
        with db.db() as conn:
            db.update_job(conn, job_id, status=status, message=msg, result=res)
            conn.execute(
                "UPDATE novels SET status=? WHERE id=?",
                ("interrupted" if res.get("resumable") else "error", novel_id),
            )


async def _run_story_job(job_id: str, novel_id: str, use_llm: bool) -> None:
    heartbeat = asyncio.create_task(_job_heartbeat(job_id))
    try:
        async with _extract_sem:
            await _run_story_job_inner(job_id, novel_id, use_llm)
    finally:
        heartbeat.cancel()
        try:
            await heartbeat
        except asyncio.CancelledError:
            pass


async def _run_story_job_inner(job_id: str, novel_id: str, use_llm: bool) -> None:
    def progress(p: float, msg: str) -> None:
        with db.db() as conn:
            db.update_job(conn, job_id, progress=p, message=msg, status="running")

    if _cancel_requested(job_id):
        with db.db() as conn:
            db.update_job(conn, job_id, status="canceled", message="已取消",
                          result={"novel_id": novel_id, "stories": 0, "canceled": True})
            conn.execute(
                "UPDATE novels SET status='ready' WHERE id=? AND status='processing'",
                (novel_id,),
            )
        return
    try:
        result = await extract.rebuild_story_cards(
            novel_id,
            use_llm=use_llm,
            progress=progress,
            should_cancel=lambda: _cancel_requested(job_id),
            job_id=job_id,
        )
        with db.db() as conn:
            db.update_job(
                conn, job_id, status="done", progress=1.0,
                message="故事卡生成完成", result={**result, "use_llm": use_llm},
            )
    except extract.ExtractionCancelled:
        extract.log_extract(novel_id, "story", "canceled", "已取消生成故事卡", job_id=job_id)
        with db.db() as conn:
            db.update_job(conn, job_id, status="canceled", message="已取消生成故事卡",
                          result={"novel_id": novel_id, "stories": 0, "canceled": True})
            conn.execute(
                "UPDATE novels SET status='ready' WHERE id=? AND status='processing'",
                (novel_id,),
            )
    except Exception as exc:
        msg = str(exc)[:400] or exc.__class__.__name__
        extract.log_extract(novel_id, "story", "error", msg, job_id=job_id)
        with db.db() as conn:
            db.update_job(conn, job_id, status="error", message=msg,
                          result={"novel_id": novel_id, "error": msg})
            conn.execute(
                "UPDATE novels SET status='ready' WHERE id=? AND status='processing'",
                (novel_id,),
            )


def _create_job(kind: str, novel_id: str = "", meta: dict[str, Any] | None = None) -> str:
    with db.db() as conn:
        job_id = db.new_id("job")
        conn.execute(
            "INSERT INTO jobs(id, kind, novel_id, status, progress, message, result, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            (job_id, kind, novel_id, "queued", 0, "排队中",
             db.json_dumps(meta or {}), db.now(), db.now()),
        )
    return job_id


# --------------------------------------------------------------------------
# Static
# --------------------------------------------------------------------------

if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/")
async def index():
    return FileResponse(str(STATIC_DIR / "index.html"))


# --------------------------------------------------------------------------
# System / novels
# --------------------------------------------------------------------------

@app.get("/api/health")
async def health():
    return {
        "ok": True,
        "runtime": agent.runtime_info(),
        "stats": retrieve.stats(),
        "card_kinds": [
            {"key": k["key"], "name": k["name"], "color": k["color"],
             "description": k["description"], "use": k["use"]}
            for k in CARD_KINDS
        ],
        "taxonomy": [
            {"key": t["key"], "name": t["name"], "color": t["color"],
             "description": t["description"]}
            for t in BEAT_TYPES
        ],
    }


@app.get("/api/novels")
async def list_novels(kind: str | None = None):
    with db.db() as conn:
        counts = (
            "(SELECT COUNT(*) FROM beats b WHERE b.novel_id = n.id AND b.kind='trope') AS beats,"
            "(SELECT COUNT(*) FROM beats b WHERE b.novel_id = n.id AND b.kind='story') AS stories,"
            "(SELECT COUNT(*) FROM beats b WHERE b.novel_id = n.id AND b.kind='character') AS characters"
        )
        if kind:
            rows = conn.execute(
                f"SELECT n.id,n.title,n.author,n.genre,n.kind,n.word_count,n.status,"
                f"n.synopsis,n.updated_at,{counts} FROM novels n"
                " WHERE n.kind=? ORDER BY n.updated_at DESC", (kind,)
            ).fetchall()
        else:
            rows = conn.execute(
                f"SELECT n.id,n.title,n.author,n.genre,n.kind,n.word_count,n.status,"
                f"n.synopsis,n.updated_at,{counts} FROM novels n"
                " ORDER BY n.updated_at DESC"
            ).fetchall()
    return [dict(r) for r in rows]


@app.post("/api/novels")
async def create_novel(payload: NovelCreate):
    with db.db() as conn:
        nid = db.new_id("novel")
        conn.execute(
            "INSERT INTO novels(id,title,author,genre,kind,synopsis,content,word_count,status,created_at,updated_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (nid, payload.title, payload.author, payload.genre, "draft", "",
             payload.content, word_count(payload.content), "ready", db.now(), db.now()),
        )
    workspace_module.ensure_workspace(nid, payload.content)
    return {"id": nid}


@app.get("/api/novels/{novel_id}")
async def get_novel(novel_id: str):
    _reclaim_stale_jobs()
    with db.db() as conn:
        row = _assert_novel(conn, novel_id)
        chap_count = conn.execute(
            "SELECT COUNT(*) AS c FROM chapters WHERE novel_id=?", (novel_id,)
        ).fetchone()["c"]
        kind_rows = conn.execute(
            "SELECT COALESCE(kind,'trope') AS kind, COUNT(*) AS c FROM beats"
            " WHERE novel_id=? GROUP BY kind", (novel_id,)
        ).fetchall()
        avg_quality = conn.execute(
            "SELECT AVG(quality) AS q FROM beats WHERE novel_id=? AND quality > 0", (novel_id,)
        ).fetchone()["q"]
        job_row = conn.execute(
            "SELECT id, status, progress, message, updated_at FROM jobs"
            " WHERE novel_id=? AND kind='extract' ORDER BY created_at DESC LIMIT 1",
            (novel_id,),
        ).fetchone()
    counts = {r["kind"]: r["c"] for r in kind_rows}
    row["chapters"] = chap_count
    row["beats"] = counts.get("trope", 0)
    row["stories"] = counts.get("story", 0)
    row["characters"] = counts.get("character", 0)
    row["cards"] = sum(counts.values())
    row["avg_quality"] = round(float(avg_quality or 0), 1)
    if row.get("kind") == "kb":
        state = extract_state.peek(novel_id)
        row["latest_job"] = (
            {
                "id": job_row["id"],
                "status": job_row["status"],
                "progress": job_row["progress"],
                "message": job_row["message"],
                "updated_at": job_row["updated_at"],
                "resumable": state is not None,
            }
            if job_row
            else None
        )
    return row


@app.put("/api/novels/{novel_id}")
async def update_novel(novel_id: str, payload: NovelUpdate):
    sets, params = ["updated_at=?"], [db.now()]
    with db.db() as conn:
        _assert_novel(conn, novel_id)
        if payload.title is not None:
            sets.append("title=?"); params.append(payload.title.strip() or "未命名作品")
        if payload.author is not None:
            sets.append("author=?"); params.append(payload.author)
        if payload.genre is not None:
            sets.append("genre=?"); params.append(payload.genre)
        if payload.content is not None:
            content = normalize_text(payload.content)
            sets.append("content=?"); params.append(content)
            sets.append("word_count=?"); params.append(word_count(content))
        params.append(novel_id)
        conn.execute(f"UPDATE novels SET {', '.join(sets)} WHERE id=?", params)
        row = db.row(conn.execute("SELECT * FROM novels WHERE id=?", (novel_id,)).fetchone())

    if row and row.get("kind") == "draft":
        workspace_module.ensure_workspace(novel_id, row.get("content") or "")
        if workspace_module.list_chapters(novel_id):
            content = workspace_module.rebuild_content(novel_id)
            row["content"] = content
            row["word_count"] = word_count(content)
    return row


@app.delete("/api/novels/{novel_id}")
async def delete_novel(novel_id: str):
    with db.db() as conn:
        _assert_novel(conn, novel_id)
        conn.execute(
            "UPDATE jobs SET cancel_requested=1, updated_at=?"
            " WHERE novel_id=? AND status IN ('queued','running')",
            (db.now(), novel_id),
        )
        db.delete_novel(conn, novel_id)
    workspace_module.remove_workspace(novel_id)
    extract_state.clear(novel_id)
    return {"ok": True}


@app.post("/api/novels/{novel_id}/indent")
async def indent_novel(novel_id: str):
    with db.db() as conn:
        row = _assert_novel(conn, novel_id)
    if row.get("kind") == "draft":
        workspace_module.ensure_workspace(novel_id, row.get("content") or "")
        content = workspace_module.indent_workspace(novel_id)
    else:
        content = indent_paragraphs(row.get("content") or "")
        with db.db() as conn:
            conn.execute(
                "UPDATE novels SET content=?, word_count=?, updated_at=? WHERE id=?",
                (content, word_count(content), db.now(), novel_id),
            )
    return {"content": content, "word_count": word_count(content)}


# --------------------------------------------------------------------------
# Workspace files (drafts only)
# --------------------------------------------------------------------------

def _draft_novel(novel_id: str) -> dict[str, Any]:
    with db.db() as conn:
        novel = _assert_novel(conn, novel_id)
    if novel.get("kind") != "draft":
        raise HTTPException(400, "只有「我的作品」有文件工作区")
    workspace_module.ensure_workspace(novel_id, novel.get("content") or "")
    return novel


@app.get("/api/novels/{novel_id}/files")
async def workspace_tree(novel_id: str):
    _draft_novel(novel_id)
    return {"tree": workspace_module.tree(novel_id)}


@app.get("/api/novels/{novel_id}/file")
async def workspace_read(novel_id: str, path: str = Query(...)):
    _draft_novel(novel_id)
    try:
        rel = workspace_module.safe_rel(path)
        content = workspace_module.read_file(novel_id, rel)
    except (FileNotFoundError, ValueError) as exc:
        raise HTTPException(404, str(exc)) from exc
    return {"path": rel, "content": content, "word_count": word_count(content)}


@app.put("/api/novels/{novel_id}/file")
async def workspace_write(novel_id: str, payload: FileWrite):
    _draft_novel(novel_id)
    try:
        return workspace_module.write_file(
            novel_id, payload.path, payload.content, payload.base
        )
    except workspace_module.ConflictError as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/novels/{novel_id}/files")
async def workspace_create(novel_id: str, payload: FileCreate):
    _draft_novel(novel_id)
    try:
        return workspace_module.create_file(novel_id, payload.path, payload.content)
    except workspace_module.ConflictError as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.delete("/api/novels/{novel_id}/file")
async def workspace_delete(novel_id: str, path: str = Query(...)):
    _draft_novel(novel_id)
    try:
        return workspace_module.delete_file(novel_id, path)
    except (FileNotFoundError, ValueError) as exc:
        raise HTTPException(404, str(exc)) from exc


@app.get("/api/novels/{novel_id}/story-state")
async def story_state_endpoint(novel_id: str, chapter: int = 0):
    _draft_novel(novel_id)
    try:
        guard = story_state.pre_write_check(novel_id, chapter=chapter or None)
        tracking = story_state.tracking_summary(novel_id)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(500, str(exc)) from exc
    return {
        "guard": guard,
        "tracking": tracking["state"],
        "state_rel_path": tracking["state_rel_path"],
        "derived_files": tracking["derived_files"],
        "active_foreshadow": tracking["active_foreshadow"],
    }


@app.post("/api/novels/{novel_id}/story-check")
async def story_check_endpoint(novel_id: str, payload: StoryCheckRequest):
    _draft_novel(novel_id)
    try:
        return story_state.post_write_check(
            novel_id,
            chapter=payload.chapter or None,
            text=payload.text or None,
        )
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(500, str(exc)) from exc


@app.post("/api/novels/{novel_id}/story-tracking")
async def story_tracking_endpoint(novel_id: str, payload: StoryTrackingRequest):
    _draft_novel(novel_id)
    try:
        result = story_state.update_tracking(
            novel_id, payload.chapter, payload.summary, payload.changes
        )
    except (ValueError, TypeError) as exc:
        raise HTTPException(400, str(exc)) from exc
    result.pop("derived", None)
    try:
        result["guard"] = story_state.pre_write_check(novel_id)
    except Exception:
        result["guard"] = None
    return result


@app.post("/api/chapters/preview")
async def chapter_preview(payload: ChapterPreviewRequest):
    chapters = chapters_module.list_chapters(payload.content or "")
    return {
        "count": len(chapters),
        "chapters": [
            {
                "index": c["index"],
                "title": c["title"],
                "start": c["start"],
                "end": c["end"],
                "word_count": c["word_count"],
                "preview": c["content"][:60],
            }
            for c in chapters
        ],
    }


# --------------------------------------------------------------------------
# Checkpoints / rules / book tools
# --------------------------------------------------------------------------

@app.get("/api/novels/{novel_id}/checkpoints")
async def list_checkpoints(novel_id: str, limit: int = 50):
    with db.db() as conn:
        _assert_novel(conn, novel_id)
        rows = conn.execute(
            "SELECT id, label, source, word_count, created_at FROM checkpoints"
            " WHERE novel_id=? ORDER BY created_at DESC, rowid DESC LIMIT ?",
            (novel_id, max(1, min(100, limit))),
        ).fetchall()
    return [dict(r) for r in rows]


@app.post("/api/novels/{novel_id}/checkpoints")
async def create_checkpoint(novel_id: str, payload: CheckpointCreate):
    with db.db() as conn:
        novel = _assert_novel(conn, novel_id)
        content = novel.get("content") or ""
        if novel.get("kind") == "draft":
            workspace_module.ensure_workspace(novel_id, content)
            stored = workspace_module.dump_checkpoint(novel_id)
        else:
            stored = content
        cp_id = db.new_id("cp")
        conn.execute(
            "INSERT INTO checkpoints(id, novel_id, label, source, content, word_count, created_at)"
            " VALUES (?,?,?,?,?,?,?)",
            (cp_id, novel_id, payload.label.strip()[:80] or "手动保存",
             "auto" if payload.source == "auto" else "manual",
             stored, word_count(content), db.now()),
        )
        conn.execute(
            "DELETE FROM checkpoints WHERE novel_id=? AND id NOT IN ("
            " SELECT id FROM checkpoints WHERE novel_id=?"
            " ORDER BY created_at DESC, rowid DESC LIMIT 50)",
            (novel_id, novel_id),
        )
    return {"id": cp_id, "word_count": word_count(content)}


@app.post("/api/novels/{novel_id}/checkpoints/{cp_id}/restore")
async def restore_checkpoint(novel_id: str, cp_id: str):
    with db.db() as conn:
        novel = _assert_novel(conn, novel_id)
        cp = conn.execute(
            "SELECT * FROM checkpoints WHERE id=? AND novel_id=?", (cp_id, novel_id)
        ).fetchone()
        if not cp:
            raise HTTPException(404, "checkpoint not found")
        current = novel.get("content") or ""
        if novel.get("kind") == "draft":
            workspace_module.ensure_workspace(novel_id, current)
            safety = workspace_module.dump_checkpoint(novel_id)
            restored = workspace_module.load_checkpoint(novel_id, cp["content"])
            if not restored:
                workspace_module.restore_legacy(novel_id, cp["content"])
            content = workspace_module.read_all_chapters(novel_id)
        else:
            safety = current
            content = cp["content"]
        conn.execute(
            "INSERT INTO checkpoints(id, novel_id, label, source, content, word_count, created_at)"
            " VALUES (?,?,?,?,?,?,?)",
            (db.new_id("cp"), novel_id, "回滚前自动保存", "auto",
             safety, word_count(current), db.now()),
        )
        conn.execute(
            "UPDATE novels SET content=?, word_count=?, updated_at=? WHERE id=?",
            (content, word_count(content), db.now(), novel_id),
        )
    return {"content": content, "word_count": word_count(content)}


@app.delete("/api/novels/{novel_id}/checkpoints/{cp_id}")
async def delete_checkpoint(novel_id: str, cp_id: str):
    with db.db() as conn:
        conn.execute(
            "DELETE FROM checkpoints WHERE id=? AND novel_id=?", (cp_id, novel_id)
        )
    return {"ok": True}


@app.get("/api/novels/{novel_id}/rules")
async def get_rules(novel_id: str):
    with db.db() as conn:
        row = _assert_novel(conn, novel_id)
    if row.get("kind") == "draft":
        workspace_module.ensure_workspace(novel_id, row.get("content") or "")
        return {"rules": workspace_module.get_rules(novel_id)}
    return {"rules": row.get("rules") or ""}


@app.put("/api/novels/{novel_id}/rules")
async def put_rules(novel_id: str, payload: RulesUpdate):
    rules = (payload.rules or "")[:4000]
    with db.db() as conn:
        row = _assert_novel(conn, novel_id)
        conn.execute(
            "UPDATE novels SET rules=?, updated_at=? WHERE id=?", (rules, db.now(), novel_id)
        )
    if row.get("kind") == "draft":
        workspace_module.ensure_workspace(novel_id, row.get("content") or "")
        workspace_module.set_rules(novel_id, rules)
    return {"rules": rules}


@app.post("/api/novels/{novel_id}/search")
async def book_search(novel_id: str, payload: BookSearchRequest):
    with db.db() as conn:
        novel = _assert_novel(conn, novel_id)
    if (payload.content or "").strip():
        return {"results": search_module.search_text(payload.content, payload.q, payload.limit)}
    if novel.get("kind") != "draft":
        return {"results": []}
    _draft_novel(novel_id)
    files = [
        (ch["path"], ch["title"], workspace_module.read_file(novel_id, ch["path"]))
        for ch in workspace_module.list_chapters(novel_id)
    ]
    return {"results": search_module.search_files(files, payload.q, payload.limit)}


@app.post("/api/novels/{novel_id}/lint")
async def book_lint(novel_id: str, payload: LintRequest):
    with db.db() as conn:
        novel = _assert_novel(conn, novel_id)
    rules = payload.rules if payload.rules is not None else (novel.get("rules") or "")
    if (payload.content or "").strip():
        issues = lint_module.lint_text(payload.content, rules)
        return {"issues": issues, "count": len(issues)}
    if novel.get("kind") != "draft":
        return {"issues": [], "count": 0}

    _draft_novel(novel_id)
    rules = payload.rules if payload.rules is not None else workspace_module.get_rules(novel_id)
    text, offsets = workspace_module.joined_chapters(novel_id)

    def locate(pos: int) -> tuple[str, int]:
        for path, start, end in offsets:
            if start <= pos < end or (start <= pos and pos <= end):
                return path, max(0, pos - start)
        return (offsets[-1][0], max(0, pos - offsets[-1][1])) if offsets else ("", pos)

    issues = lint_module.lint_text(text, rules)
    for issue in issues:
        path, local = locate(int(issue.get("position") or 0))
        issue["path"] = path
        issue["file_position"] = local
    return {"issues": issues, "count": len(issues)}


@app.post("/api/novels/{novel_id}/batch-replace")
async def batch_replace(novel_id: str, payload: BatchReplaceRequest):
    with db.db() as conn:
        novel = _assert_novel(conn, novel_id)
    if not (payload.find or "").strip():
        raise HTTPException(400, "查找内容不能为空")

    if (payload.content or "").strip() or novel.get("kind") != "draft":
        new_text, count = editops.batch_replace(
            payload.content or "", payload.find, payload.replace, payload.chapters
        )
        if count == 0:
            return {"count": 0, "edit": None}
        edit = build_edit(
            payload.content or "", new_text, "draft",
            f"批量替换：{payload.find} → {payload.replace or '（删除）'}（{count} 处）",
            range_start=0, range_end=len(payload.content or ""),
        )
        return {"count": count, "edit": edit}

    _draft_novel(novel_id)
    selected = set(payload.chapters or [])
    changes = []
    for ch in workspace_module.list_chapters(novel_id):
        if selected and ch["index"] not in selected:
            continue
        text = workspace_module.read_file(novel_id, ch["path"])
        new_text, count = editops.batch_replace(text, payload.find, payload.replace, None)
        if count:
            changes.append({
                "path": ch["path"],
                "old_text": text,
                "new_text": new_text,
                "count": count,
            })
    if not changes:
        return {"count": 0, "edit": None}
    total = sum(c["count"] for c in changes)
    edit = {
        "id": db.new_id("edit"),
        "op": "batch",
        "path": "",
        "target": "batch",
        "note": (
            f"批量替换：{payload.find} → {payload.replace or '（删除）'}"
            f"（{total} 处，{len(changes)} 个文件）"
        ),
        "old_text": "",
        "new_text": "",
        "hunks": [],
        "counts": {"replace": total, "insert": 0, "delete": 0},
        "files": changes,
    }
    return {"count": total, "edit": edit}


# --------------------------------------------------------------------------
# Import / extraction
# --------------------------------------------------------------------------

@app.post("/api/kb/import")
async def import_kb(
    file: UploadFile | None = File(None),
    title: str = Form(""),
    author: str = Form(""),
    genre: str = Form(""),
    text: str = Form(""),
    use_llm: bool = Form(True),
):
    content = text or ""
    if file is not None:
        content = _decode(await file.read())
    content = normalize_text(content)
    if len(content) < 200:
        raise HTTPException(400, "正文太短，至少需要 200 字")

    title = (title or "").strip()
    if not title and file is not None:
        title = clean_import_title(file.filename or "未命名参考作品")
    title = title or "未命名参考作品"

    with db.db() as conn:
        nid = db.new_id("novel")
        conn.execute(
            "INSERT INTO novels(id,title,author,genre,kind,synopsis,content,word_count,status,created_at,updated_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (nid, title, author, genre, "kb", "", content, word_count(content),
             "processing", db.now(), db.now()),
        )
    job_id = _create_job("extract", nid, meta={"use_llm": use_llm})
    _launch_extract_job(job_id, nid, use_llm)
    return {"novel_id": nid, "job_id": job_id}


@app.post("/api/kb/import-json")
async def import_kb_json(payload: ImportPayload):
    content = normalize_text(payload.content)
    if len(content) < 200:
        raise HTTPException(400, "正文太短，至少需要 200 字")
    with db.db() as conn:
        nid = db.new_id("novel")
        conn.execute(
            "INSERT INTO novels(id,title,author,genre,kind,synopsis,content,word_count,status,created_at,updated_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (nid, payload.title, payload.author, payload.genre, "kb", "", content,
             word_count(content), "processing", db.now(), db.now()),
        )
    job_id = _create_job("extract", nid, meta={"use_llm": payload.use_llm})
    _launch_extract_job(job_id, nid, payload.use_llm)
    return {"novel_id": nid, "job_id": job_id}


@app.post("/api/kb/import-batch")
async def import_kb_batch(
    files: list[UploadFile] = File(...),
    genre: str = Form(""),
    author: str = Form(""),
    use_llm: bool = Form(True),
):
    if not files:
        raise HTTPException(400, "没有收到文件")
    if len(files) > 60:
        raise HTTPException(400, "一次最多导入 60 个文件")

    items: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []
    total_bytes = 0

    for upload in files:
        raw = await upload.read()
        total_bytes += len(raw)
        if total_bytes > 200 * 1024 * 1024:
            raise HTTPException(400, "文件总大小超过 200MB")

        filename = upload.filename or "未命名.txt"
        ext = Path(filename).suffix.lower()
        if ext not in (".txt", ".md", ".text", ""):
            skipped.append({"filename": filename, "reason": "仅支持 txt / md"})
            continue

        content = normalize_text(_decode(raw))
        if len(content) < 200:
            skipped.append({"filename": filename, "reason": "正文不足 200 字"})
            continue

        title = clean_import_title(filename)
        with db.db() as conn:
            nid = db.new_id("novel")
            conn.execute(
                "INSERT INTO novels(id,title,author,genre,kind,synopsis,content,word_count,status,created_at,updated_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (nid, title, author, genre, "kb", "", content, word_count(content),
                 "processing", db.now(), db.now()),
            )
        job_id = _create_job("extract", nid, meta={"use_llm": use_llm})
        _launch_extract_job(job_id, nid, use_llm)
        items.append({
            "novel_id": nid,
            "job_id": job_id,
            "title": title,
            "filename": filename,
            "word_count": word_count(content),
        })

    return {"items": items, "skipped": skipped, "count": len(items)}


@app.post("/api/kb/{novel_id}/extract")
async def re_extract(
    novel_id: str,
    use_llm: bool = Query(True),
    force: bool = Query(False),
):
    _reclaim_stale_jobs()
    with db.db() as conn:
        novel = _assert_novel(conn, novel_id)
        if not (novel.get("content") or "").strip():
            raise HTTPException(400, "该作品没有正文")
        active = _active_extract_job(conn, novel_id)
        if active:
            return {"job_id": active, "already_running": True}
        if force:
            extract_state.clear(novel_id)
        conn.execute("UPDATE novels SET status='processing' WHERE id=?", (novel_id,))
    job_id = _create_job("extract", novel_id, meta={"use_llm": use_llm})
    _launch_extract_job(job_id, novel_id, use_llm)
    return {"job_id": job_id}


@app.post("/api/kb/{novel_id}/stories")
async def rebuild_stories(
    novel_id: str,
    use_llm: bool = Query(True),
):
    """Regenerate story cards only, reusing existing chapters/trope cards."""
    _reclaim_stale_jobs()
    with db.db() as conn:
        novel = _assert_novel(conn, novel_id)
        if novel.get("kind") != "kb":
            raise HTTPException(400, "只有知识库参考作品可以生成故事卡")
        active = _active_extract_job(conn, novel_id)
        if active:
            return {"job_id": active, "already_running": True}
        chapter_count = conn.execute(
            "SELECT COUNT(*) c FROM chapters WHERE novel_id=?", (novel_id,)
        ).fetchone()["c"]
        if not chapter_count:
            raise HTTPException(400, "这本书还没有章节数据，请先完成一次拆书")
        conn.execute("UPDATE novels SET status='processing' WHERE id=?", (novel_id,))
    job_id = _create_job("stories", novel_id, meta={"use_llm": use_llm})
    task = asyncio.create_task(_run_story_job(job_id, novel_id, use_llm))
    _extract_tasks.add(task)
    task.add_done_callback(_extract_tasks.discard)
    return {"job_id": job_id}


@app.get("/api/novels/{novel_id}/extract-logs")
async def get_extract_logs(novel_id: str, limit: int = 200):
    with db.db() as conn:
        _assert_novel(conn, novel_id)
    return {"logs": extract.list_extract_logs(novel_id, limit=limit)}


@app.post("/api/jobs/{job_id}/cancel")
async def cancel_job(job_id: str):
    with db.db() as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        if not row:
            raise HTTPException(404, "job not found")
        if row["status"] in ("queued", "running"):
            conn.execute(
                "UPDATE jobs SET cancel_requested=1, updated_at=? WHERE id=?",
                (db.now(), job_id),
            )
            if row["status"] == "queued":
                db.update_job(conn, job_id, status="canceled", message="已取消")
                if row["novel_id"]:
                    conn.execute(
                        "UPDATE novels SET status='interrupted'"
                        " WHERE id=? AND status='processing'",
                        (row["novel_id"],),
                    )
            else:
                db.update_job(conn, job_id, message="正在取消…")
        updated = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
    d = dict(updated)
    try:
        d["result"] = json.loads(d.get("result") or "{}")
    except (TypeError, ValueError):
        d["result"] = {}
    d["cancel_requested"] = bool(d.get("cancel_requested"))
    return d


@app.post("/api/jobs/{job_id}/resume")
async def resume_job(job_id: str, use_llm: bool | None = Query(None)):
    _reclaim_stale_jobs()
    with db.db() as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        if not row:
            raise HTTPException(404, "job not found")
        job = dict(row)
        novel_id = job.get("novel_id") or ""
        if not novel_id:
            raise HTTPException(400, "该任务没有关联作品")
        if job["status"] in ("queued", "running"):
            return {"job_id": job_id, "already_running": True}
        active = _active_extract_job(conn, novel_id)
        if active:
            return {"job_id": active, "already_running": True}
        try:
            meta = json.loads(job.get("result") or "{}")
        except (TypeError, ValueError):
            meta = {}
        if not isinstance(meta, dict):
            meta = {}
        llm_flag = bool(meta.get("use_llm", True)) if use_llm is None else bool(use_llm)
        conn.execute("UPDATE novels SET status='processing' WHERE id=?", (novel_id,))
    new_job_id = _create_job("extract", novel_id, meta={"use_llm": llm_flag})
    _launch_extract_job(new_job_id, novel_id, llm_flag)
    return {"job_id": new_job_id, "novel_id": novel_id, "resumed": True}


@app.get("/api/jobs/{job_id}")
async def get_job(job_id: str):
    _reclaim_stale_jobs()
    with db.db() as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
    if not row:
        raise HTTPException(404, "job not found")
    d = dict(row)
    try:
        d["result"] = json.loads(d.get("result") or "{}")
    except (TypeError, ValueError):
        d["result"] = {}
    d["cancel_requested"] = bool(d.get("cancel_requested"))
    d["active"] = d.get("status") in ("queued", "running")
    novel_id = d.get("novel_id") or ""
    if d.get("kind") == "extract" and novel_id:
        d["resumable"] = extract_state.peek(novel_id) is not None
    else:
        d["resumable"] = bool(d.get("result", {}).get("resumable"))
    return d


# --------------------------------------------------------------------------
# Admin console
# --------------------------------------------------------------------------

def _admin_guard(token: str = Query(""), x_admin_token: str = Header("")):
    expected = os.environ.get("NOVELBUDDY_ADMIN_TOKEN", "").strip()
    if expected and token != expected and x_admin_token != expected:
        raise HTTPException(401, "admin token required")


def _job_dict(row) -> dict[str, Any]:
    d = dict(row)
    try:
        d["result"] = json.loads(d.get("result") or "{}")
    except (TypeError, ValueError):
        d["result"] = {}
    return d


def _usage_summary(jobs: list[dict[str, Any]]) -> tuple[dict[str, Any], dict[str, Any]]:
    total = {
        "prompt_tokens": 0, "completion_tokens": 0, "calls": 0,
        "cost": 0.0, "priced": False,
        "triage_skipped": 0, "deduped": 0, "duplicates": 0,
    }
    models: dict[str, Any] = {}
    for job in jobs:
        result = job.get("result") or {}
        usage = result.get("usage") or {}
        totals = usage.get("totals") or {}
        for key in ("prompt_tokens", "completion_tokens", "calls"):
            total[key] += int(totals.get(key) or 0)
        cost = usage.get("cost") or {}
        if cost.get("priced"):
            total["priced"] = True
            total["cost"] += float(cost.get("total") or 0)
        for name, entry in (usage.get("models") or {}).items():
            model = models.setdefault(
                name, {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "cost": 0.0}
            )
            for key in ("calls", "prompt_tokens", "completion_tokens"):
                model[key] += int(entry.get(key) or 0)
            model["cost"] += float(entry.get("cost") or 0)
        total["triage_skipped"] += int(result.get("triage_skipped") or 0)
        total["deduped"] += int(result.get("deduped") or 0)
        if result.get("skipped"):
            total["duplicates"] += 1
    total["cost"] = round(total["cost"], 4)
    for model in models.values():
        model["cost"] = round(model["cost"], 4)
    return total, models


@app.get("/admin")
async def admin_page():
    return FileResponse(str(STATIC_DIR / "admin.html"))


@app.get("/api/admin/overview", dependencies=[Depends(_admin_guard)])
async def admin_overview():
    stats = retrieve.stats()
    with db.db() as conn:
        rows = conn.execute(
            "SELECT j.*, n.title AS novel_title FROM jobs j"
            " LEFT JOIN novels n ON n.id=j.novel_id"
            " ORDER BY j.created_at DESC LIMIT 200"
        ).fetchall()
    jobs = [_job_dict(r) for r in rows]
    usage, models = _usage_summary(jobs)
    return {
        "stats": stats,
        "usage": usage,
        "models": models,
        "recent": jobs[:20],
    }


@app.get("/api/admin/books", dependencies=[Depends(_admin_guard)])
async def admin_books(limit: int = 200):
    with db.db() as conn:
        rows = conn.execute(
            """
            SELECT n.id, n.title, n.author, n.status, n.word_count, n.synopsis,
                   n.updated_at,
                   (SELECT COUNT(*) FROM beats b WHERE b.novel_id=n.id AND b.kind='trope') AS beats,
                   (SELECT COUNT(*) FROM beats b WHERE b.novel_id=n.id AND b.kind='story') AS stories,
                   (SELECT COUNT(*) FROM beats b WHERE b.novel_id=n.id AND b.kind='character') AS characters,
                   (SELECT AVG(b.quality) FROM beats b WHERE b.novel_id=n.id AND b.quality>0) AS avg_quality
            FROM novels n WHERE n.kind='kb'
            ORDER BY n.updated_at DESC LIMIT ?
            """,
            (max(1, min(1000, limit)),),
        ).fetchall()
        out = []
        for row in rows:
            book = dict(row)
            job = conn.execute(
                "SELECT * FROM jobs WHERE novel_id=? ORDER BY created_at DESC LIMIT 1",
                (book["id"],),
            ).fetchone()
            if job:
                job = _job_dict(job)
                book["last_job"] = {
                    "id": job["id"],
                    "status": job["status"],
                    "created_at": job["created_at"],
                    "triage_skipped": job.get("result", {}).get("triage_skipped", 0),
                    "deduped": job.get("result", {}).get("deduped", 0),
                    "usage": job.get("result", {}).get("usage", {}),
                }
            out.append(book)
    return out


@app.get("/api/admin/jobs", dependencies=[Depends(_admin_guard)])
async def admin_jobs(limit: int = 100):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT j.*, n.title AS novel_title FROM jobs j"
            " LEFT JOIN novels n ON n.id=j.novel_id"
            " ORDER BY j.created_at DESC LIMIT ?",
            (max(1, min(500, limit)),),
        ).fetchall()
    return [_job_dict(r) for r in rows]


@app.get("/api/admin/report", dependencies=[Depends(_admin_guard)])
async def admin_report(days: int = 30):
    from datetime import datetime, timedelta, timezone

    cutoff = (
        datetime.now(timezone.utc) - timedelta(days=max(1, min(365, days)))
    ).isoformat(timespec="seconds")
    with db.db() as conn:
        rows = conn.execute(
            "SELECT created_at, result FROM jobs WHERE created_at>=? ORDER BY created_at",
            (cutoff,),
        ).fetchall()
    daily: dict[str, dict[str, Any]] = {}
    model_daily: dict[str, dict[str, Any]] = {}
    for row in rows:
        try:
            result = json.loads(row["result"] or "{}")
        except (TypeError, ValueError):
            result = {}
        day = (row["created_at"] or "")[:10]
        usage = result.get("usage") or {}
        totals = usage.get("totals") or {}
        cost = usage.get("cost") or {}
        entry = daily.setdefault(day, {
            "date": day, "jobs": 0, "prompt_tokens": 0,
            "completion_tokens": 0, "cost": 0.0, "priced": False,
        })
        entry["jobs"] += 1
        for key in ("prompt_tokens", "completion_tokens"):
            entry[key] += int(totals.get(key) or 0)
        if cost.get("priced"):
            entry["priced"] = True
            entry["cost"] += float(cost.get("total") or 0)
        for name, model in (usage.get("models") or {}).items():
            bucket = model_daily.setdefault(day, {}).setdefault(
                name, {"prompt_tokens": 0, "completion_tokens": 0, "cost": 0.0}
            )
            for key in ("prompt_tokens", "completion_tokens"):
                bucket[key] += int(model.get(key) or 0)
            bucket["cost"] += float(model.get("cost") or 0)
    return {"daily": list(daily.values()), "models": model_daily}


def _skill_error(exc: Exception) -> HTTPException:
    if isinstance(exc, FileNotFoundError):
        return HTTPException(404, str(exc))
    if isinstance(exc, FileExistsError):
        return HTTPException(409, str(exc))
    if isinstance(exc, ValueError):
        return HTTPException(400, str(exc))
    return HTTPException(500, str(exc))


@app.get("/api/admin/skills", dependencies=[Depends(_admin_guard)])
async def admin_skills():
    return {"skills": skills_store.list_skills()}


@app.get("/api/admin/skills/{name}", dependencies=[Depends(_admin_guard)])
async def admin_skill_get(name: str):
    try:
        return skills_store.get_skill(name)
    except (ValueError, FileNotFoundError) as exc:
        raise _skill_error(exc) from exc


@app.post("/api/admin/skills", dependencies=[Depends(_admin_guard)])
async def admin_skill_create(payload: SkillCreate):
    try:
        return skills_store.create_skill(payload.name, payload.content)
    except (ValueError, FileExistsError, FileNotFoundError) as exc:
        raise _skill_error(exc) from exc


@app.put("/api/admin/skills/{name}", dependencies=[Depends(_admin_guard)])
async def admin_skill_update(name: str, payload: SkillUpdate):
    try:
        return skills_store.update_skill(name, payload.content)
    except (ValueError, FileNotFoundError) as exc:
        raise _skill_error(exc) from exc


@app.post("/api/admin/skills/import", dependencies=[Depends(_admin_guard)])
async def admin_skill_import(payload: SkillImport):
    try:
        return skills_store.import_skill(
            payload.content, payload.name, overwrite=payload.overwrite
        )
    except (ValueError, FileExistsError, FileNotFoundError) as exc:
        raise _skill_error(exc) from exc


@app.delete("/api/admin/skills/{name}", dependencies=[Depends(_admin_guard)])
async def admin_skill_delete(name: str):
    try:
        return skills_store.delete_skill(name)
    except (ValueError, FileNotFoundError) as exc:
        raise _skill_error(exc) from exc


@app.post("/api/admin/skills/chat", dependencies=[Depends(_admin_guard)])
async def admin_skills_chat(payload: SkillChatRequest):
    message = (payload.message or "").strip()
    if not message:
        raise HTTPException(400, "empty message")

    async def gen():
        try:
            async for ev in agent.stream_skill_admin(message, payload.history):
                yield sse(ev)
        except Exception as exc:
            yield sse({"type": "error", "text": f"技能助手失败：{exc}"})

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# --------------------------------------------------------------------------
# Admin: dedicated roles & tool definitions
# --------------------------------------------------------------------------

def _asset_guard(exc: Exception) -> HTTPException:
    if isinstance(exc, FileNotFoundError):
        return HTTPException(404, str(exc))
    if isinstance(exc, FileExistsError):
        return HTTPException(409, str(exc))
    if isinstance(exc, ValueError):
        return HTTPException(400, str(exc))
    return HTTPException(500, str(exc))


@app.get("/api/admin/agents/roles", dependencies=[Depends(_admin_guard)])
async def admin_roles():
    return {"roles": agent_assets.list_assets(agent_assets.ROLE_FOLDER)}


@app.get("/api/admin/agents/roles/{name}", dependencies=[Depends(_admin_guard)])
async def admin_role_get(name: str):
    try:
        return agent_assets.get_asset(agent_assets.ROLE_FOLDER, name)
    except (ValueError, FileNotFoundError) as exc:
        raise _asset_guard(exc) from exc


@app.post("/api/admin/agents/roles", dependencies=[Depends(_admin_guard)])
async def admin_role_create(payload: AssetCreate):
    try:
        return agent_assets.create_asset(
            agent_assets.ROLE_FOLDER, payload.name, payload.content
        )
    except (ValueError, FileExistsError, FileNotFoundError) as exc:
        raise _asset_guard(exc) from exc


@app.put("/api/admin/agents/roles/{name}", dependencies=[Depends(_admin_guard)])
async def admin_role_update(name: str, payload: AssetUpdate):
    try:
        return agent_assets.update_asset(agent_assets.ROLE_FOLDER, name, payload.content)
    except (ValueError, FileNotFoundError) as exc:
        raise _asset_guard(exc) from exc


@app.delete("/api/admin/agents/roles/{name}", dependencies=[Depends(_admin_guard)])
async def admin_role_delete(name: str):
    try:
        return agent_assets.delete_asset(agent_assets.ROLE_FOLDER, name)
    except (ValueError, FileNotFoundError) as exc:
        raise _asset_guard(exc) from exc


@app.get("/api/admin/agents/tools", dependencies=[Depends(_admin_guard)])
async def admin_tools():
    return {"tools": agent_assets.list_assets(agent_assets.TOOL_FOLDER)}


@app.get("/api/admin/agents/tools/{name}", dependencies=[Depends(_admin_guard)])
async def admin_tool_get(name: str):
    try:
        return agent_assets.get_asset(agent_assets.TOOL_FOLDER, name)
    except (ValueError, FileNotFoundError) as exc:
        raise _asset_guard(exc) from exc


@app.post("/api/admin/agents/tools", dependencies=[Depends(_admin_guard)])
async def admin_tool_create(payload: AssetCreate):
    try:
        return agent_assets.create_asset(
            agent_assets.TOOL_FOLDER, payload.name, payload.content
        )
    except (ValueError, FileExistsError, FileNotFoundError) as exc:
        raise _asset_guard(exc) from exc


@app.put("/api/admin/agents/tools/{name}", dependencies=[Depends(_admin_guard)])
async def admin_tool_update(name: str, payload: AssetUpdate):
    try:
        return agent_assets.update_asset(agent_assets.TOOL_FOLDER, name, payload.content)
    except (ValueError, FileNotFoundError) as exc:
        raise _asset_guard(exc) from exc


@app.delete("/api/admin/agents/tools/{name}", dependencies=[Depends(_admin_guard)])
async def admin_tool_delete(name: str):
    try:
        return agent_assets.delete_asset(agent_assets.TOOL_FOLDER, name)
    except (ValueError, FileNotFoundError) as exc:
        raise _asset_guard(exc) from exc


@app.post("/api/admin/agents/chat", dependencies=[Depends(_admin_guard)])
async def admin_agents_chat(payload: AssetChatRequest):
    message = (payload.message or "").strip()
    if not message:
        raise HTTPException(400, "empty message")

    async def gen():
        try:
            async for ev in agent.stream_asset_admin(
                message, payload.history, asset_type=payload.asset_type
            ):
                yield sse(ev)
        except Exception as exc:
            yield sse({"type": "error", "text": f"资产助手失败：{exc}"})

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# --------------------------------------------------------------------------
# Admin: agent model settings
# --------------------------------------------------------------------------

@app.get("/api/admin/model", dependencies=[Depends(_admin_guard)])
async def admin_model_get():
    return model_settings_status()


@app.put("/api/admin/model", dependencies=[Depends(_admin_guard)])
async def admin_model_put(payload: ModelConfigPayload):
    try:
        return save_model_settings(payload.model_dump())
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.delete("/api/admin/model", dependencies=[Depends(_admin_guard)])
async def admin_model_delete():
    return clear_model_settings()


@app.post("/api/admin/model/test", dependencies=[Depends(_admin_guard)])
async def admin_model_test():
    from .config import resolve_llm

    settings = resolve_llm()
    if not settings.enabled:
        return {
            "ok": False,
            "error": "当前未启用大模型：请先填写 API Key 并保存模型配置。",
        }
    started = time.monotonic()
    try:
        reply = await llm.chat(
            [{"role": "user", "content": "只回复：OK"}],
            temperature=0.0,
            max_tokens=16,
        )
        return {
            "ok": True,
            "reply": (reply or "").strip()[:120],
            "latency_ms": int((time.monotonic() - started) * 1000),
            "provider_label": settings.label,
            "model": settings.model,
        }
    except Exception as exc:  # noqa: BLE001 - return provider error to the admin UI
        return {
            "ok": False,
            "error": str(exc)[:400],
            "provider_label": settings.label,
            "model": settings.model,
        }


# --------------------------------------------------------------------------
# Search / beats
# --------------------------------------------------------------------------

@app.get("/api/beats")
async def search_beats(
    q: str = "",
    type: str = "",  # noqa: A002 - query param name
    kind: str = "trope",
    min_intensity: int = 0,
    min_quality: float = 0,
    precision: int = 2,
    limit: int = 12,
    novel_id: str = "",
):
    return retrieve.search(
        q,
        kind=kind or None,
        beat_type=type or None,
        min_intensity=min_intensity,
        min_quality=min_quality,
        precision=precision,
        limit=limit,
        novel_id=novel_id or None,
    )


@app.get("/api/beats/{beat_id}")
async def get_beat(beat_id: str):
    beat = retrieve.get_beat(beat_id)
    if not beat:
        raise HTTPException(404, "beat not found")
    return beat


@app.put("/api/beats/{beat_id}")
@app.patch("/api/beats/{beat_id}")
async def update_beat(beat_id: str, payload: BeatUpdateRequest):
    data = payload.model_dump(exclude_unset=True)
    try:
        return await cards_module.update_story_card(beat_id, data)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get("/api/novels/{novel_id}/beats")
async def novel_beats(novel_id: str, kind: str = "", limit: int = 200):
    conds = ["b.novel_id=?"]
    params: list[Any] = [novel_id]
    if kind:
        conds.append("COALESCE(b.kind,'trope')=?")
        params.append(kind)
    params.append(limit)
    with db.db() as conn:
        rows = conn.execute(
            "SELECT b.*, n.title AS novel_title FROM beats b JOIN novels n ON n.id=b.novel_id"
            f" WHERE {' AND '.join(conds)}"
            " ORDER BY b.kind, b.position ASC, b.quality DESC LIMIT ?",
            params,
        ).fetchall()
    out = []
    for r in rows:
        d = db.row(r)
        d["kind"] = d.get("kind") or "trope"
        d["kind_name"] = retrieve.card_kind_name(d["kind"])
        d["kind_color"] = retrieve.card_kind_color(d["kind"])
        d["type_name"] = retrieve.type_name(d["type"]) if d["kind"] == "trope" else d["kind_name"]
        d["type_color"] = retrieve.BY_KEY.get(d["type"], {}).get("color", d["kind_color"])
        out.append(d)
    return out


@app.get("/api/stats")
async def stats():
    return retrieve.stats()


# --------------------------------------------------------------------------
# Inspirations
# --------------------------------------------------------------------------

@app.get("/api/inspirations")
async def list_inspirations():
    with db.db() as conn:
        rows = conn.execute(
            "SELECT * FROM inspirations ORDER BY updated_at DESC LIMIT 200"
        ).fetchall()
    return [db.row(r) for r in rows]


@app.post("/api/inspirations")
async def create_inspiration(payload: InspirationCreate):
    tags = [t.strip() for t in payload.tags.replace("，", ",").split(",") if t.strip()]
    with db.db() as conn:
        iid = db.new_id("insp")
        conn.execute(
            "INSERT INTO inspirations(id,title,content,tags,source_beat_ids,created_at,updated_at)"
            " VALUES (?,?,?,?,?,?,?)",
            (iid, payload.title, payload.content, db.json_dumps(tags), "[]", db.now(), db.now()),
        )
    return {"id": iid}


@app.delete("/api/inspirations/{insp_id}")
async def delete_inspiration(insp_id: str):
    with db.db() as conn:
        conn.execute("DELETE FROM inspirations WHERE id=?", (insp_id,))
    return {"ok": True}


# --------------------------------------------------------------------------
# Chat
# --------------------------------------------------------------------------

def _chat_meta(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    try:
        data = json.loads(raw or "{}")
        return data if isinstance(data, dict) else {}
    except (TypeError, ValueError):
        return {}


def load_session_history(
    session_id: str,
    novel_id: str = "",
    mode: str = "",
    limit: int = 24,
    include_meta: bool = False,
) -> list[dict[str, Any]]:
    """Load persisted conversation turns for one session (mode-aware, chronological)."""
    if not session_id:
        return []
    limit = max(1, min(200, int(limit or 24)))
    with db.db() as conn:
        rows = conn.execute(
            "SELECT id, role, content, meta FROM chat_messages"
            " WHERE session_id=? AND (novel_id=? OR ?='')"
            " ORDER BY id DESC LIMIT ?",
            (session_id, novel_id, novel_id, max(limit * 8, 400)),
        ).fetchall()
    out: list[dict[str, Any]] = []
    for row in reversed(rows):
        meta = _chat_meta(row["meta"])
        row_mode = str(meta.get("mode") or "")
        if mode and row_mode and row_mode != mode:
            continue
        role = str(row["role"] or "")
        content = str(row["content"] or "").strip()
        if role in ("user", "assistant") and content:
            item: dict[str, Any] = {"role": role, "content": content}
            if include_meta:
                item["meta"] = meta
            out.append(item)
    return out[-limit:]


def _short_session_text(text: str, limit: int) -> str:
    value = " ".join(str(text or "").split())
    if len(value) <= limit:
        return value
    return value[: max(0, limit - 1)] + "…"


def _clean_history(items: Any) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    if not isinstance(items, list):
        return out
    for item in items:
        if not isinstance(item, dict):
            continue
        role = item.get("role")
        content = str(item.get("content") or "").strip()
        if role in ("user", "assistant") and content:
            out.append({"role": role, "content": content[:6000]})
    return out


def merge_chat_history(
    persisted: list[dict[str, Any]],
    incoming: list[dict[str, Any]],
    *,
    limit: int = 24,
    current_message: str = "",
) -> list[dict[str, str]]:
    """Prefer server-persisted turns, append newer client-only turns, trim budget."""
    prev = _clean_history(persisted)
    inc = _clean_history(incoming)
    if not prev:
        merged = inc
    elif not inc:
        merged = prev
    else:
        last = prev[-1]
        idx = None
        for i in range(len(inc) - 1, -1, -1):
            if inc[i]["role"] == last["role"] and inc[i]["content"] == last["content"]:
                idx = i
                break
        if idx is not None:
            merged = prev + inc[idx + 1:]
        elif len(inc) > len(prev):
            merged = inc
        else:
            merged = prev
    if (
        current_message
        and merged
        and merged[-1]["role"] == "user"
        and merged[-1]["content"] == current_message.strip()[:6000]
    ):
        merged = merged[:-1]
    return merged[-max(1, limit):]


@app.get("/api/sessions")
async def sessions(novel_id: str = "", limit: int = 80):
    """List conversation sessions for a novel, grouped by session and mode."""
    if not novel_id:
        return []
    limit = max(1, min(200, int(limit or 80)))
    with db.db() as conn:
        rows = conn.execute(
            "SELECT id, session_id, role, content, meta, created_at FROM chat_messages"
            " WHERE novel_id=? ORDER BY id ASC",
            (novel_id,),
        ).fetchall()
    grouped: dict[tuple[str, str], dict[str, Any]] = {}
    for row in rows:
        meta = _chat_meta(row["meta"])
        mode = str(meta.get("mode") or "fast")
        key = (str(row["session_id"] or ""), mode)
        entry = grouped.get(key)
        if entry is None:
            entry = {
                "id": key[0],
                "mode": mode,
                "title": "",
                "preview": "",
                "updated_at": str(row["created_at"] or ""),
                "message_count": 0,
                "_last_id": 0,
            }
            grouped[key] = entry
        role = str(row["role"] or "")
        content = str(row["content"] or "").strip()
        if role == "user" and content and not entry["title"]:
            entry["title"] = _short_session_text(content, 36)
        if content:
            entry["preview"] = _short_session_text(content, 72)
        entry["updated_at"] = str(row["created_at"] or entry["updated_at"])
        entry["message_count"] += 1
        entry["_last_id"] = int(row["id"] or 0)
    items = sorted(grouped.values(), key=lambda x: x["_last_id"], reverse=True)
    for item in items:
        item.pop("_last_id", None)
        if not item["title"]:
            item["title"] = "新会话"
    return items[:limit]


@app.get("/api/history")
async def history(
    session_id: str = "default",
    novel_id: str = "",
    mode: str = "",
    limit: int = 40,
):
    return load_session_history(
        session_id, novel_id, mode, limit, include_meta=True
    )


@app.delete("/api/history")
async def delete_history(
    session_id: str = "default",
    novel_id: str = "",
    mode: str = "",
):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT id, meta FROM chat_messages WHERE session_id=? AND (novel_id=? OR ?='')",
            (session_id, novel_id, novel_id),
        ).fetchall()
        ids: list[int] = []
        for row in rows:
            row_mode = str(_chat_meta(row["meta"]).get("mode") or "")
            if mode and row_mode and row_mode != mode:
                continue
            ids.append(int(row["id"]))
        for i in range(0, len(ids), 200):
            chunk = ids[i:i + 200]
            marks = ",".join("?" * len(chunk))
            conn.execute(f"DELETE FROM chat_messages WHERE id IN ({marks})", chunk)
    return {"ok": True, "deleted": len(ids)}


@app.post("/api/chat")
async def chat(req: ChatRequest):
    message = (req.message or "").strip()
    if not message:
        raise HTTPException(400, "empty message")

    novel_title = ""
    novel_rules = ""
    files: dict[str, str] = {}
    path = ""
    draft_text = req.draft or ""
    all_text = draft_text

    if req.novel_id:
        with db.db() as conn:
            row = conn.execute(
                "SELECT title, content, rules, kind FROM novels WHERE id=?", (req.novel_id,)
            ).fetchone()
        if row:
            novel_title = row["title"]
            if row["kind"] == "draft":
                workspace_module.ensure_workspace(req.novel_id, row["content"] or "")
                files = workspace_module.snapshot(req.novel_id)
                if req.path:
                    try:
                        path = workspace_module.safe_rel(req.path)
                    except ValueError:
                        path = ""
                if path and req.file_text is not None:
                    files[path] = req.file_text
                if path and path in files:
                    draft_text = files[path]
                elif req.file_text is not None:
                    draft_text = req.file_text
                else:
                    draft_text = workspace_module.read_all_chapters(req.novel_id)
                all_text = workspace_module.read_all_chapters(req.novel_id)
                novel_rules = workspace_module.rules_body(req.novel_id)
            else:
                novel_rules = row["rules"] or ""
                if req.draft is None:
                    draft_text = row["content"] or ""
                all_text = draft_text

    kb_ids: list[str] = []
    kb_titles: list[str] = []
    if req.kb_novel_ids and req.mode == "deep":
        wanted_ids = [str(i) for i in req.kb_novel_ids if i]
        if wanted_ids:
            with db.db() as conn:
                marks = ",".join("?" for _ in wanted_ids)
                rows = conn.execute(
                    f"SELECT id, title FROM novels WHERE kind='kb' AND id IN ({marks})",
                    wanted_ids,
                ).fetchall()
            found = {r["id"]: r["title"] for r in rows}
            kb_ids = [i for i in wanted_ids if i in found]
            kb_titles = [found[i] for i in kb_ids]

    target_chapters: list[dict[str, Any]] = []
    if req.context_chapters:
        wanted = []
        for raw in req.context_chapters:
            try:
                idx = int(raw)
            except (TypeError, ValueError):
                continue
            if idx >= 0 and idx not in wanted:
                wanted.append(idx)
        wanted = wanted[:5]
        if files:
            for row in workspace_module.list_chapters(req.novel_id or ""):
                if row["index"] in wanted:
                    target_chapters.append({
                        "index": row["index"],
                        "title": row["title"],
                        "path": row.get("path") or "",
                        "word_count": row.get("word_count") or 0,
                    })
        else:
            chapters = chapters_module.list_chapters(all_text)
            for idx in wanted:
                if 0 <= idx < len(chapters):
                    ch = chapters[idx]
                    target_chapters.append({
                        "index": idx,
                        "title": ch["title"],
                        "path": "",
                        "word_count": ch["word_count"],
                    })

    picked_chapters = chapters_module.pick_chapters(
        all_text, req.context_chapters
    )
    context = {
        "novel_title": novel_title,
        "draft": draft_text,
        "path": path,
        "files": files,
        "selection": req.selection or "",
        "selection_start": req.selection_start,
        "selection_end": req.selection_end,
        "picked_chapters": picked_chapters,
        "target_chapters": target_chapters,
        "mentions": mentions_module.resolve(all_text, req.mentions, message),
        "rules": novel_rules,
        "novel_id": req.novel_id,
        "kb_novel_ids": kb_ids,
        "kb_novel_titles": kb_titles,
    }

    if files:
        memory_path = path
        target_paths = [ch.get("path") for ch in target_chapters if ch.get("path")]
        if target_paths and path not in target_paths:
            memory_path = target_paths[0]
        memory_query = " ".join(
            [message]
            + [str(ch.get("title") or "") for ch in target_chapters]
            + [str(ch.get("content") or "")[:300] for ch in picked_chapters]
        )
        built = memory_index.build_novel_context(
            files, memory_path, memory_query, req.selection or ""
        )
        context.update({
            "planning": built["planning"],
            "memory": built["memory"],
            "open_threads": built["open_threads"],
            "memory_index": built["memory_index"],
            "prev_tail": built["prev_tail"],
            "chapter_title": built["chapter_title"],
        })
        if req.novel_id:
            try:
                target_chapter = 0
                if path.startswith("章节/"):
                    title = path.split("/", 1)[1].rsplit(".md", 1)[0]
                    target_chapter = workspace_module.chapter_number(title) or 0
                guard = story_state.pre_write_check(
                    req.novel_id, chapter=target_chapter or None, files=files
                )
                context["story_guard"] = {
                    k: guard.get(k) for k in (
                        "chapter", "status", "blocking", "warnings", "suggestions",
                        "status_card", "next_chapter_commitments",
                        "active_foreshadow", "outline_coverage",
                    )
                }
            except Exception:
                pass

    persisted_history = load_session_history(
        req.session_id, req.novel_id or "", req.mode, limit=60
    )
    session_history = merge_chat_history(
        persisted_history,
        req.history or [],
        limit=24,
        current_message=message,
    )
    context["session_history"] = session_history

    async def gen():
        full = []
        tool_events: list[dict[str, Any]] = []
        refs_payload: list[dict[str, Any]] = []
        edit_payloads: list[dict[str, Any]] = []
        try:
            async for ev in agent.stream_chat(req.mode, message, session_history, context):
                ev_type = ev.get("type")
                if ev_type == "delta":
                    full.append(ev.get("text", ""))
                elif ev_type == "tool":
                    if ev.get("state") == "start":
                        tool_events.append({"name": ev.get("name", ""), "done": False})
                    else:
                        for item in reversed(tool_events):
                            if not item.get("done"):
                                item["done"] = True
                                break
                elif ev_type == "refs":
                    refs_payload = ev.get("refs") or []
                elif ev_type == "edit":
                    if ev.get("edit"):
                        edit_payloads.append(ev["edit"])
                yield sse(ev)
        except Exception as exc:
            yield sse({"type": "error", "text": f"生成失败：{exc}"})
        finally:
            answer = "".join(full).strip()
            if not answer and edit_payloads:
                answer = "（已提交改稿，等待确认）"
            user_meta_json = json.dumps({"mode": req.mode}, ensure_ascii=False)
            assistant_meta: dict[str, Any] = {"mode": req.mode}
            if tool_events:
                assistant_meta["tools"] = tool_events
            if refs_payload:
                assistant_meta["refs"] = refs_payload
            if edit_payloads:
                assistant_meta["edits"] = edit_payloads
            assistant_meta_json = json.dumps(assistant_meta, ensure_ascii=False)
            with db.db() as conn:
                conn.execute(
                    "INSERT INTO chat_messages(session_id, novel_id, role, content, meta, created_at)"
                    " VALUES (?,?,?,?,?,?)",
                    (req.session_id, req.novel_id, "user", message, user_meta_json, db.now()),
                )
                if answer:
                    conn.execute(
                        "INSERT INTO chat_messages(session_id, novel_id, role, content, meta, created_at)"
                        " VALUES (?,?,?,?,?,?)",
                        (req.session_id, req.novel_id, "assistant", answer, assistant_meta_json, db.now()),
                    )

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.exception_handler(Exception)
async def unhandled(request, exc):  # pragma: no cover
    return JSONResponse({"detail": str(exc)}, status_code=500)
