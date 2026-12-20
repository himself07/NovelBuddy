import json
import time

from fastapi.testclient import TestClient

from app.main import app
from app.seed import DEMO_TEXT

client = TestClient(app)


def test_health():
    res = client.get("/api/health")
    assert res.status_code == 200
    data = res.json()
    assert data["ok"] is True
    assert data["runtime"]["agentscope"] is True
    assert data["stats"]["cards"] >= 7
    assert {k["key"] for k in data["card_kinds"]} == {"trope", "story", "character"}


def test_list_novels():
    res = client.get("/api/novels")
    assert res.status_code == 200
    novels = res.json()
    assert {n["kind"] for n in novels} == {"draft", "kb"}


def test_create_update_and_indent():
    res = client.post("/api/novels", json={"title": "API 测试书"})
    assert res.status_code == 200
    nid = res.json()["id"]

    res = client.put(f"/api/novels/{nid}", json={"content": "第一段\n\n第二段", "title": "改名了"})
    assert res.status_code == 200
    assert res.json()["word_count"] == 6

    res = client.post(f"/api/novels/{nid}/indent")
    assert res.json()["content"].startswith("　　第一段")

    res = client.delete(f"/api/novels/{nid}")
    assert res.json()["ok"] is True


def test_import_json_runs_extraction_job():
    payload = {
        "title": "测试参考作品",
        "author": "测试",
        "genre": "玄幻",
        "content": DEMO_TEXT[:2400],
        "use_llm": False,
    }
    res = client.post("/api/kb/import-json", json=payload)
    assert res.status_code == 200
    data = res.json()
    job_id = data["job_id"]

    job = None
    for _ in range(80):
        job = client.get(f"/api/jobs/{job_id}").json()
        if job["status"] in ("done", "error"):
            break
        time.sleep(0.1)

    assert job is not None
    assert job["status"] == "done", job.get("message")
    result = job["result"]
    # The sample is a slice of an existing KB book, so it may be skipped as a
    # duplicate or have all cards removed by vector dedup.
    assert result.get("skipped") or result["beats"] + result["deduped"] >= 1

    beats = client.get("/api/beats", params={"novel_id": data["novel_id"]}).json()
    assert beats["results"] or job["result"]["deduped"] >= 1

    # Don't let cross-book vector dedup leak into later extraction tests.
    client.delete(f"/api/novels/{data['novel_id']}")


def test_beat_detail():
    res = client.get("/api/beats", params={"q": "打脸", "limit": 1}).json()
    beat_id = res["results"][0]["id"]
    detail = client.get(f"/api/beats/{beat_id}").json()
    assert detail["scene_text"]
    assert detail["mechanism"]


def test_chat_stream_local_engine(draft_novel_id):
    res = client.post("/api/chat", json={
        "mode": "deep",
        "message": "帮我找三个退婚打脸的桥段",
        "novel_id": draft_novel_id,
        "session_id": "pytest",
        "history": [],
    })
    assert res.status_code == 200
    body = res.text
    assert '"type": "delta"' in body
    assert '"type": "done"' in body


def test_chat_local_engine_emits_edit_proposal(draft_novel_id):
    draft = "他没有说话。风从窗缝里挤进来，灯芯晃了一下。\n院外传来脚步声，越来越近。"
    selection = "他没有说话。风从窗缝里挤进来，灯芯晃了一下。"
    res = client.post("/api/chat", json={
        "mode": "fast",
        "message": "帮我改一下这段，分好段",
        "novel_id": draft_novel_id,
        "draft": draft,
        "selection": selection,
        "selection_start": draft.index(selection),
        "selection_end": draft.index(selection) + len(selection),
        "session_id": "pytest-edit",
        "history": [],
    })
    assert res.status_code == 200
    body = res.text
    assert '"type": "edit"' in body
    edit_line = next(
        json.loads(line[5:].strip())
        for line in body.split("\n")
        if line.startswith("data:") and '"type": "edit"' in line
    )
    edit = edit_line["edit"]
    assert edit["target"] == "selection"
    assert edit["old_text"] == selection
    assert edit["range_start"] == draft.index(selection)
    assert edit["range_end"] == draft.index(selection) + len(selection)
    assert edit["hunks"] and edit["hunks"][0]["op"] in ("replace", "insert", "delete")


def test_chapter_preview_endpoint():
    content = "第1章 甲\n正文甲\n\n第2章 乙\n正文乙"
    res = client.post("/api/chapters/preview", json={"content": content})
    assert res.status_code == 200
    data = res.json()
    assert data["count"] == 2
    assert data["chapters"][0]["title"] == "第1章 甲"
    assert data["chapters"][1]["start"] == content.index("第2章 乙")


def test_rules_roundtrip():
    nid = client.post("/api/novels", json={"title": "规则测试"}).json()["id"]
    try:
        assert client.get(f"/api/novels/{nid}/rules").json()["rules"] == ""
        client.put(f"/api/novels/{nid}/rules", json={"rules": "文风：冷峻短句"})
        assert client.get(f"/api/novels/{nid}/rules").json()["rules"] == "文风：冷峻短句"
    finally:
        client.delete(f"/api/novels/{nid}")


def test_book_search_lint_and_batch_replace_endpoints():
    nid = client.post("/api/novels", json={"title": "工具测试"}).json()["id"]
    content = "第1章 甲\n林砚拔剑。\n\n第2章 乙\n林砚收剑。"
    try:
        found = client.post(
            f"/api/novels/{nid}/search", json={"content": content, "q": "林砚"}
        ).json()
        assert len(found["results"]) == 2

        linted = client.post(
            f"/api/novels/{nid}/lint", json={"content": content, "rules": ""}
        ).json()
        assert "issues" in linted and "count" in linted

        batch = client.post(
            f"/api/novels/{nid}/batch-replace",
            json={"content": content, "find": "林砚", "replace": "沈砚"},
        ).json()
        assert batch["count"] == 2
        assert batch["edit"]["new_text"].count("沈砚") == 2

        none = client.post(
            f"/api/novels/{nid}/batch-replace",
            json={"content": content, "find": "不存在", "replace": "x"},
        ).json()
        assert none["count"] == 0 and none["edit"] is None
    finally:
        client.delete(f"/api/novels/{nid}")


def test_chat_accepts_mentions_and_rules(draft_novel_id):
    res = client.post("/api/chat", json={
        "mode": "fast",
        "message": "看下 @第1章 的节奏",
        "novel_id": draft_novel_id,
        "draft": "第1章 甲\n正文。",
        "mentions": [{"type": "chapter", "index": 0}],
        "session_id": "pytest-mentions",
        "history": [],
    })
    assert res.status_code == 200
    assert '"type": "done"' in res.text


def test_workspace_file_endpoints():
    nid = client.post("/api/novels", json={"title": "文件测试"}).json()["id"]
    try:
        client.put(f"/api/novels/{nid}",
                   json={"content": "第1章 甲\n正文甲\n\n第2章 乙\n正文乙"})
        tree = client.get(f"/api/novels/{nid}/files").json()["tree"]
        assert len(tree["章节"]) == 2
        assert tree["构思"] and tree["记忆"]

        path = tree["章节"][0]["path"]
        got = client.get(f"/api/novels/{nid}/file", params={"path": path}).json()
        assert "正文甲" in got["content"]

        saved = client.put(f"/api/novels/{nid}/file",
                           json={"path": path, "content": "第1章 甲\n改过"}).json()
        assert saved["word_count"] > 0

        created = client.post(f"/api/novels/{nid}/files",
                              json={"path": "记忆/测试.md", "content": "张三"}).json()
        assert created["path"] == "记忆/测试.md"
        assert client.delete(f"/api/novels/{nid}/file",
                             params={"path": "记忆/测试.md"}).json()["path"]
    finally:
        client.delete(f"/api/novels/{nid}")


def test_workspace_endpoints_reject_kb_novel(kb_novel_id):
    assert client.get(f"/api/novels/{kb_novel_id}/files").status_code == 400


def test_workspace_file_conflict_returns_409():
    nid = client.post("/api/novels", json={"title": "冲突测试"}).json()["id"]
    try:
        client.put(f"/api/novels/{nid}", json={"content": "第1章 甲\n正文"})
        path = client.get(f"/api/novels/{nid}/files").json()["tree"]["章节"][0]["path"]
        res = client.put(f"/api/novels/{nid}/file",
                         json={"path": path, "content": "新", "base": "旧版本"})
        assert res.status_code == 409
    finally:
        client.delete(f"/api/novels/{nid}")


def test_chat_rejects_empty_message():
    res = client.post("/api/chat", json={"mode": "fast", "message": "  "})
    assert res.status_code == 400


def test_history_persisted(draft_novel_id):
    client.post("/api/chat", json={
        "mode": "fast",
        "message": "记一下这条",
        "novel_id": draft_novel_id,
        "session_id": "pytest-history",
    })
    rows = client.get("/api/history", params={
        "session_id": "pytest-history", "novel_id": draft_novel_id,
    }).json()
    assert any(r["role"] == "user" for r in rows)


def test_clean_import_title_strips_order_prefix():
    from app.main import clean_import_title
    assert clean_import_title("001_退婚流样本.txt") == "退婚流样本"
    assert clean_import_title("《剑起微尘》.txt") == "剑起微尘"
    assert clean_import_title("") == "未命名参考作品"


def test_batch_import_multiple_files():
    content = DEMO_TEXT[:1500].encode("utf-8")
    files = [
        ("files", ("UI批量A.txt", content, "text/plain")),
        ("files", ("UI批量B.txt", content, "text/plain")),
    ]
    res = client.post(
        "/api/kb/import-batch",
        files=files,
        data={"use_llm": "false", "genre": "玄幻"},
    )
    assert res.status_code == 200
    data = res.json()
    assert data["count"] == 2
    assert data["skipped"] == []

    jobs = []
    for _ in range(80):
        jobs = [client.get(f"/api/jobs/{it['job_id']}").json() for it in data["items"]]
        if all(j["status"] in ("done", "error") for j in jobs):
            break
        time.sleep(0.1)

    assert all(j["status"] == "done" for j in jobs), jobs
    assert all(
        j["result"].get("skipped")
        or j["result"]["beats"] + j["result"]["deduped"] >= 1
        for j in jobs
    )

    # cleanup so repeated runs stay stable
    for it in data["items"]:
        client.delete(f"/api/novels/{it['novel_id']}")


def test_batch_import_skips_unsupported_files():
    res = client.post(
        "/api/kb/import-batch",
        files=[("files", ("cover.png", b"not a novel", "image/png"))],
        data={"use_llm": "false"},
    )
    assert res.status_code == 200
    data = res.json()
    assert data["count"] == 0
    assert data["skipped"][0]["reason"] == "仅支持 txt / md"


def test_chat_accepts_kb_novel_scope(draft_novel_id):
    kb = next(n for n in client.get("/api/novels", params={"kind": "kb"}).json() if n["beats"])
    res = client.post("/api/chat", json={
        "mode": "deep",
        "message": "帮我找三个退婚打脸的桥段",
        "novel_id": draft_novel_id,
        "kb_novel_ids": [kb["id"], "nonexistent"],
        "session_id": "pytest-scope",
        "history": [],
    })
    assert res.status_code == 200
    assert '"type": "done"' in res.text
    events = [
        json.loads(line[5:].strip())
        for line in res.text.split("\n")
        if line.startswith("data:")
    ]
    answer = "".join(e.get("text", "") for e in events if e.get("type") == "delta")
    assert f"参考范围：《{kb['title']}》" in answer
    refs = [r for e in events if e.get("type") == "refs" for r in e.get("refs", [])]
    assert refs and all(r.get("novel_title") for r in refs)
