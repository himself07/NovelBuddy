"""FastAPI application."""

from __future__ import annotations

import asyncio
import json
import re
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import agent, db, extract, llm, retrieve, seed
from . import tools as tools_module
from .config import DB_PATH, STATIC_DIR
from .taxonomy import BEAT_TYPES
from .textproc import indent_paragraphs, normalize_text, word_count


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init_db()
    await seed.ensure_seed()
    yield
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
    session_id: str = "default"


class InspirationCreate(BaseModel):
    title: str
    content: str = ""
    tags: str = ""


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


async def _run_extract_job(job_id: str, novel_id: str, use_llm: bool) -> None:
    async with _extract_sem:
        await _run_extract_job_inner(job_id, novel_id, use_llm)


async def _run_extract_job_inner(job_id: str, novel_id: str, use_llm: bool) -> None:
    def progress(p: float, msg: str) -> None:
        with db.db() as conn:
            db.update_job(conn, job_id, progress=p, message=msg, status="running")

    try:
        result = await extract.extract_novel(novel_id, use_llm=use_llm, progress=progress)
        with db.db() as conn:
            db.update_job(conn, job_id, status="done", progress=1.0,
                          message="拆解完成", result=result)
    except Exception as exc:
        with db.db() as conn:
            db.update_job(conn, job_id, status="error", message=str(exc)[:400])
            conn.execute("UPDATE novels SET status='error' WHERE id=?", (novel_id,))


def _create_job(kind: str) -> str:
    with db.db() as conn:
        job_id = db.new_id("job")
        conn.execute(
            "INSERT INTO jobs(id, kind, status, progress, message, result, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (job_id, kind, "queued", 0, "排队中", "{}", db.now(), db.now()),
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
        "taxonomy": [
            {"key": t["key"], "name": t["name"], "color": t["color"],
             "description": t["description"]}
            for t in BEAT_TYPES
        ],
    }


@app.get("/api/novels")
async def list_novels(kind: str | None = None):
    with db.db() as conn:
        beat_count = "(SELECT COUNT(*) FROM beats b WHERE b.novel_id = n.id) AS beats"
        if kind:
            rows = conn.execute(
                f"SELECT n.id,n.title,n.author,n.genre,n.kind,n.word_count,n.status,"
                f"n.synopsis,n.updated_at,{beat_count} FROM novels n"
                " WHERE n.kind=? ORDER BY n.updated_at DESC", (kind,)
            ).fetchall()
        else:
            rows = conn.execute(
                f"SELECT n.id,n.title,n.author,n.genre,n.kind,n.word_count,n.status,"
                f"n.synopsis,n.updated_at,{beat_count} FROM novels n"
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
    return {"id": nid}


@app.get("/api/novels/{novel_id}")
async def get_novel(novel_id: str):
    with db.db() as conn:
        row = _assert_novel(conn, novel_id)
        chap_count = conn.execute(
            "SELECT COUNT(*) AS c FROM chapters WHERE novel_id=?", (novel_id,)
        ).fetchone()["c"]
        beat_count = conn.execute(
            "SELECT COUNT(*) AS c FROM beats WHERE novel_id=?", (novel_id,)
        ).fetchone()["c"]
    row["chapters"] = chap_count
    row["beats"] = beat_count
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
    return row


@app.delete("/api/novels/{novel_id}")
async def delete_novel(novel_id: str):
    with db.db() as conn:
        _assert_novel(conn, novel_id)
        db.delete_novel(conn, novel_id)
    return {"ok": True}


@app.post("/api/novels/{novel_id}/indent")
async def indent_novel(novel_id: str):
    with db.db() as conn:
        row = _assert_novel(conn, novel_id)
        content = indent_paragraphs(row.get("content") or "")
        conn.execute(
            "UPDATE novels SET content=?, word_count=?, updated_at=? WHERE id=?",
            (content, word_count(content), db.now(), novel_id),
        )
    return {"content": content, "word_count": word_count(content)}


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
    job_id = _create_job("extract")
    asyncio.create_task(_run_extract_job(job_id, nid, use_llm))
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
    job_id = _create_job("extract")
    asyncio.create_task(_run_extract_job(job_id, nid, payload.use_llm))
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
        job_id = _create_job("extract")
        asyncio.create_task(_run_extract_job(job_id, nid, use_llm))
        items.append({
            "novel_id": nid,
            "job_id": job_id,
            "title": title,
            "filename": filename,
            "word_count": word_count(content),
        })

    return {"items": items, "skipped": skipped, "count": len(items)}


@app.post("/api/kb/{novel_id}/extract")
async def re_extract(novel_id: str, use_llm: bool = Query(True)):
    with db.db() as conn:
        novel = _assert_novel(conn, novel_id)
        if not (novel.get("content") or "").strip():
            raise HTTPException(400, "该作品没有正文")
        conn.execute("UPDATE novels SET status='processing' WHERE id=?", (novel_id,))
    job_id = _create_job("extract")
    asyncio.create_task(_run_extract_job(job_id, novel_id, use_llm))
    return {"job_id": job_id}


@app.get("/api/jobs/{job_id}")
async def get_job(job_id: str):
    with db.db() as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
    if not row:
        raise HTTPException(404, "job not found")
    d = dict(row)
    try:
        d["result"] = json.loads(d.get("result") or "{}")
    except ValueError:
        d["result"] = {}
    return d


# --------------------------------------------------------------------------
# Search / beats
# --------------------------------------------------------------------------

@app.get("/api/beats")
async def search_beats(
    q: str = "",
    type: str = "",  # noqa: A002 - query param name
    min_intensity: int = 0,
    precision: int = 2,
    limit: int = 12,
    novel_id: str = "",
):
    return retrieve.search(
        q,
        beat_type=type or None,
        min_intensity=min_intensity,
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


@app.get("/api/novels/{novel_id}/beats")
async def novel_beats(novel_id: str, limit: int = 60):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT b.*, n.title AS novel_title FROM beats b JOIN novels n ON n.id=b.novel_id"
            " WHERE b.novel_id=? ORDER BY b.position ASC LIMIT ?",
            (novel_id, limit),
        ).fetchall()
    out = []
    for r in rows:
        d = db.row(r)
        d["type_name"] = retrieve.type_name(d["type"])
        d["type_color"] = retrieve.BY_KEY.get(d["type"], {}).get("color", "#7f7a6f")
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

@app.get("/api/history")
async def history(session_id: str = "default", novel_id: str = ""):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT role, content FROM chat_messages WHERE session_id=? AND (novel_id=? OR ?='')"
            " ORDER BY id DESC LIMIT 40",
            (session_id, novel_id, novel_id),
        ).fetchall()
    return [dict(r) for r in reversed(rows)]


@app.post("/api/chat")
async def chat(req: ChatRequest):
    message = (req.message or "").strip()
    if not message:
        raise HTTPException(400, "empty message")

    novel_title = ""
    if req.novel_id:
        with db.db() as conn:
            row = conn.execute(
                "SELECT title, content FROM novels WHERE id=?", (req.novel_id,)
            ).fetchone()
            if row:
                novel_title = row["title"]
                if req.draft is None:
                    req.draft = row["content"] or ""

    context = {
        "novel_title": novel_title,
        "draft": req.draft or "",
        "selection": req.selection or "",
        "novel_id": req.novel_id,
    }

    async def gen():
        full = []
        try:
            async for ev in agent.stream_chat(req.mode, message, req.history, context):
                if ev.get("type") == "delta":
                    full.append(ev.get("text", ""))
                yield sse(ev)
        except Exception as exc:
            yield sse({"type": "error", "text": f"生成失败：{exc}"})
        finally:
            answer = "".join(full).strip()
            if answer:
                with db.db() as conn:
                    conn.execute(
                        "INSERT INTO chat_messages(session_id, novel_id, role, content, created_at)"
                        " VALUES (?,?,?,?,?)",
                        (req.session_id, req.novel_id, "user", message, db.now()),
                    )
                    conn.execute(
                        "INSERT INTO chat_messages(session_id, novel_id, role, content, created_at)"
                        " VALUES (?,?,?,?,?)",
                        (req.session_id, req.novel_id, "assistant", answer, db.now()),
                    )

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.exception_handler(Exception)
async def unhandled(request, exc):  # pragma: no cover
    return JSONResponse({"detail": str(exc)}, status_code=500)
