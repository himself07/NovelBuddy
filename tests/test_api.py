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
    assert data["stats"]["beats"] >= 10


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
    assert job["result"]["beats"] >= 1

    beats = client.get("/api/beats", params={"novel_id": data["novel_id"]}).json()
    assert beats["results"]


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
    assert all(j["result"]["beats"] >= 1 for j in jobs)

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
