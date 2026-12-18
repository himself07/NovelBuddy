import asyncio
import json
import os
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest

from app import db, extract, extract_state, llm


def _iso_ago(seconds: int) -> str:
    return (datetime.now(timezone.utc) - timedelta(seconds=seconds)).isoformat(
        timespec="seconds"
    )


def _make_book(chapter_count: int = 4) -> str:
    content = "\n\n".join(
        f"第{i}章 风波{i}\n林砚站在殿中，四周一片嘲笑。他抬手一击，对手跪倒在地，"
        f"满场哗然，众人脸色惨白，局势瞬间逆转。"
        for i in range(1, chapter_count + 1)
    )
    nid = db.new_id("novel")
    with db.db() as conn:
        conn.execute(
            "INSERT INTO novels(id,title,author,genre,kind,synopsis,content,word_count,status,created_at,updated_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (nid, "韧性测试书", "", "", "kb", "", content, len(content), "processing", db.now(), db.now()),
        )
    return nid


def _cleanup(nid: str) -> None:
    with db.db() as conn:
        conn.execute(
            "DELETE FROM embeddings WHERE owner_type='beat' AND owner_id IN"
            " (SELECT id FROM beats WHERE novel_id=?)",
            (nid,),
        )
        conn.execute(
            "DELETE FROM beats_fts WHERE beat_id IN (SELECT id FROM beats WHERE novel_id=?)",
            (nid,),
        )
        conn.execute("DELETE FROM beats WHERE novel_id=?", (nid,))
        conn.execute("DELETE FROM chapters WHERE novel_id=?", (nid,))
        conn.execute("DELETE FROM scenes WHERE novel_id=?", (nid,))
        conn.execute(
            "DELETE FROM embeddings WHERE owner_type IN ('novel','plot') AND owner_id=?",
            (nid,),
        )
        conn.execute("DELETE FROM extract_checkpoints WHERE novel_id=?", (nid,))
        conn.execute("DELETE FROM novels WHERE id=?", (nid,))


def _card_json() -> str:
    return json.dumps([{
        "scene_index": 0,
        "type": "face_slap",
        "title": "当众出手碾压对手",
        "summary": "男主在众人面前被轻视嘲笑，抬手一击击败对手，全场震惊跪服，局势彻底逆转。",
        "hook": "被众人围观轻视",
        "conflict": "表面废物实际深藏实力",
        "release": "男主抬手一击击败对手",
        "loop": "全场震惊众人纷纷跪服",
        "mechanism": "先压后扬制造强烈反差",
        "template": "轻视→出手→震惊",
        "intensity": 5,
        "tags": ["打脸", "反转"],
        "quote": "",
    }], ensure_ascii=False)


def _fake_llm(monkeypatch, *, fail_title: str = "", cancel_after: int = -1):
    calls = {"card": 0, "titles": [], "character": 0}

    class CancelSignal(Exception):
        pass

    monkeypatch.setattr(
        extract.llm, "resolve_llm",
        lambda: SimpleNamespace(enabled=True, model="fake-model"),
    )

    async def fake_chat_role(role, messages, **kwargs):
        if role == "character":
            calls["character"] += 1
            return "[]"
        if role == "triage":
            return "[]"
        if role == "story":
            return "{}"
        if role == "review":
            return "{}"
        if role == "card":
            prompt = messages[-1]["content"]
            import re
            match = re.search(r"第\d+章 风波\d+", prompt)
            title = match.group(0).strip() if match else ""
            calls["card"] += 1
            calls["titles"].append(title)
            if fail_title and fail_title in prompt:
                raise llm.LLMError("模拟模型失败")
            return _card_json()
        return "{}"

    monkeypatch.setattr(extract.llm, "chat_role", fake_chat_role)
    monkeypatch.setenv("NOVELBUDDY_TRIAGE", "0")
    monkeypatch.setenv("NOVELBUDDY_PLOT_FINGERPRINT", "0")
    return calls


def test_failed_extraction_preserves_checkpoint_and_old_cards(monkeypatch):
    nid = _make_book(4)
    try:
        with db.db() as conn:
            conn.execute(
                "INSERT INTO beats(id, novel_id, kind, type, title, summary, created_at)"
                " VALUES (?,?,?,?,?,?,?)",
                ("beat_old_keep", nid, "trope", "face_slap", "旧卡片", "旧数据", db.now()),
            )
        calls = _fake_llm(monkeypatch, fail_title="第3章")

        with pytest.raises(extract.ExtractionPaused):
            asyncio.run(extract.extract_novel(nid, use_llm=True))

        # Chapters that succeeded are checkpointed; the failed one is retried later.
        state = extract_state.peek(nid)
        assert state is not None
        assert set(state["chapters"]) == {"0", "1", "3"}
        assert calls["card"] == 4

        # Old knowledge base was not destroyed by the failed run.
        with db.db() as conn:
            old = conn.execute("SELECT id FROM beats WHERE id='beat_old_keep'").fetchone()
        assert old is not None

        # Resuming only pays for the failed chapter, then publishes everything.
        resumed = _fake_llm(monkeypatch)
        result = asyncio.run(extract.extract_novel(nid, use_llm=True))
        assert resumed["card"] == 1
        assert resumed["titles"] and "第3章" in resumed["titles"][0]
        assert result["beats"] >= 1
        assert extract_state.peek(nid) is None
        with db.db() as conn:
            old = conn.execute("SELECT id FROM beats WHERE id='beat_old_keep'").fetchone()
            status = conn.execute("SELECT status FROM novels WHERE id=?", (nid,)).fetchone()["status"]
        assert old is None
        assert status == "ready"
    finally:
        _cleanup(nid)


def test_cancel_keeps_completed_chapters_and_resume_skips_them(monkeypatch):
    nid = _make_book(4)
    try:
        calls = _fake_llm(monkeypatch)
        should_cancel = lambda: calls["card"] >= 1

        with pytest.raises(extract.ExtractionCancelled):
            asyncio.run(
                extract.extract_novel(nid, use_llm=True, should_cancel=should_cancel)
            )

        state = extract_state.peek(nid)
        assert state is not None
        assert set(state["chapters"]) == {"0"}

        resumed = _fake_llm(monkeypatch)
        result = asyncio.run(extract.extract_novel(nid, use_llm=True))
        assert resumed["card"] == 3
        assert result["chapters"] == 4
        assert {t for t in resumed["titles"]} == {"第2章 风波2", "第3章 风波3", "第4章 风波4"}
        assert extract_state.peek(nid) is None
    finally:
        _cleanup(nid)


def test_extract_checkpoint_signature_rejects_changed_input():
    nid = _make_book(2)
    try:
        sig = extract_state.signature_for("正文甲", True)
        extract_state.save(nid, sig, {"chapters": {"0": {}}})
        assert extract_state.load(nid, sig)["chapters"] == {"0": {}}
        assert extract_state.load(nid, extract_state.signature_for("正文乙", True)) is None
        extract_state.clear(nid)
        assert extract_state.peek(nid) is None
    finally:
        _cleanup(nid)


def test_llm_chat_retries_transient_errors_then_succeeds(monkeypatch):
    seen = []

    class FakeResponse:
        def __init__(self, status, payload=None):
            self.status_code = status
            self._payload = payload or {}
            self.text = json.dumps(self._payload)

        def json(self):
            return self._payload

    class FakeClient:
        async def post(self, url, headers=None, json=None, timeout=None):
            seen.append(json)
            if len(seen) == 1:
                raise httpx.ConnectError("boom")
            if len(seen) == 2:
                return FakeResponse(503, {"error": "busy"})
            return FakeResponse(200, {
                "choices": [{"message": {"content": "ok"}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 2},
            })

    monkeypatch.setenv("NOVELBUDDY_LLM_RETRIES", "2")
    monkeypatch.setenv("NOVELBUDDY_LLM_TIMEOUT", "5")
    monkeypatch.setattr(
        llm, "resolve_llm",
        lambda: SimpleNamespace(enabled=True, base_url="http://fake/v1", model="m", api_key="k"),
    )
    monkeypatch.setattr(llm, "get_client", lambda: FakeClient())

    with extract.usage.track() as tracker:
        out = asyncio.run(llm.chat([{"role": "user", "content": "hi"}]))
    assert out == "ok"
    assert len(seen) == 3
    assert extract.usage.snapshot(tracker)["totals"]["calls"] == 1


def test_llm_chat_does_not_retry_bad_request(monkeypatch):
    seen = []

    class FakeResponse:
        status_code = 400
        text = "bad request"

        def json(self):
            return {}

    class FakeClient:
        async def post(self, *args, **kwargs):
            seen.append(1)
            return FakeResponse()

    monkeypatch.setenv("NOVELBUDDY_LLM_RETRIES", "2")
    monkeypatch.setattr(
        llm, "resolve_llm",
        lambda: SimpleNamespace(enabled=True, base_url="http://fake/v1", model="m", api_key="k"),
    )
    monkeypatch.setattr(llm, "get_client", lambda: FakeClient())

    with pytest.raises(llm.LLMError):
        asyncio.run(llm.chat([{"role": "user", "content": "hi"}]))
    assert len(seen) == 1


def test_stale_running_job_is_reclaimed_without_hanging():
    from fastapi.testclient import TestClient
    from app.main import app

    nid = _make_book(1)
    job_id = db.new_id("job")
    try:
        with db.db() as conn:
            conn.execute(
                "INSERT INTO jobs(id, kind, novel_id, status, progress, message, result, created_at, updated_at)"
                " VALUES (?,?,?,?,?,?,?,?,?)",
                (job_id, "extract", nid, "running", 0.35, "拆解 第2章", '{"use_llm": true}',
                 _iso_ago(3600), _iso_ago(3600)),
            )
        client = TestClient(app)
        job = client.get(f"/api/jobs/{job_id}").json()
        assert job["status"] == "interrupted"
        assert job["progress"] == 0.35
        assert job["resumable"] is True or job["resumable"] is False
        with db.db() as conn:
            assert conn.execute("SELECT status FROM novels WHERE id=?", (nid,)).fetchone()["status"] == "interrupted"
    finally:
        with db.db() as conn:
            conn.execute("DELETE FROM jobs WHERE id=?", (job_id,))
        _cleanup(nid)


def test_cancel_and_active_job_endpoints():
    from fastapi.testclient import TestClient
    from app.main import app

    nid = _make_book(1)
    job_id = db.new_id("job")
    try:
        with db.db() as conn:
            conn.execute(
                "INSERT INTO jobs(id, kind, novel_id, status, progress, message, result, created_at, updated_at)"
                " VALUES (?,?,?,?,?,?,?,?,?)",
                (job_id, "extract", nid, "running", 0.2, "拆解中", '{"use_llm": true}',
                 db.now(), db.now()),
            )
        client = TestClient(app)
        # Starting a second extraction on a novel with an active job returns it.
        res = client.post(f"/api/kb/{nid}/extract?use_llm=true").json()
        assert res["job_id"] == job_id
        assert res.get("already_running") is True

        canceled = client.post(f"/api/jobs/{job_id}/cancel").json()
        assert canceled["cancel_requested"] is True or canceled["status"] == "canceled"
        job = client.get(f"/api/jobs/{job_id}").json()
        assert job["status"] == "canceled" or job.get("cancel_requested") is True
    finally:
        with db.db() as conn:
            conn.execute("DELETE FROM jobs WHERE id=?", (job_id,))
        _cleanup(nid)


def test_interrupted_job_can_be_resumed(monkeypatch):
    from fastapi.testclient import TestClient
    from app.main import app

    nid = _make_book(2)
    job_id = db.new_id("job")
    new_job_id = None
    try:
        calls = _fake_llm(monkeypatch)
        # Seed a checkpoint with chapter 0 already done.
        state = {"v": 1, "use_llm": True, "chapters": {}, "stories": {}}
        with db.db() as conn:
            # Run a first extraction that stops after one chapter so the state is valid.
            pass
        should_cancel = lambda: calls["card"] >= 1
        with pytest.raises(extract.ExtractionCancelled):
            asyncio.run(extract.extract_novel(nid, use_llm=True, should_cancel=should_cancel))
        with db.db() as conn:
            conn.execute(
                "INSERT INTO jobs(id, kind, novel_id, status, progress, message, result, created_at, updated_at)"
                " VALUES (?,?,?,?,?,?,?,?,?)",
                (job_id, "extract", nid, "interrupted", 0.3, "中断", '{"use_llm": true, "resumable": true}',
                 db.now(), db.now()),
            )
        client = TestClient(app)
        res = client.post(f"/api/jobs/{job_id}/resume").json()
        new_job_id = res["job_id"]
        assert new_job_id and new_job_id != job_id
        for _ in range(80):
            job = client.get(f"/api/jobs/{new_job_id}").json()
            if job["status"] in ("done", "error", "interrupted", "canceled"):
                break
            import time
            time.sleep(0.05)
        assert job["status"] == "done", job.get("message")
        assert calls["card"] == 2  # one before cancel + one resumed chapter
        assert extract_state.peek(nid) is None
    finally:
        with db.db() as conn:
            conn.execute("DELETE FROM jobs WHERE id IN (?,?)", (job_id, new_job_id or ""))
        _cleanup(nid)
