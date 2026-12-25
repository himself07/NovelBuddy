import json
import os
import socket
import threading
import time

import pytest
import uvicorn
from fastapi.testclient import TestClient

from app import agent, config, llm
from app.main import app, merge_chat_history
from tests.fake_llm import app as fake_app
from tests.fake_llm import CALLS as FAKE_CALLS

client = TestClient(app)

MODEL_ENV_KEYS = (
    "NOVELBUDDY_PROVIDER", "NOVELBUDDY_API_KEY", "NOVELBUDDY_BASE_URL",
    "NOVELBUDDY_MODEL", "NOVELBUDDY_TEMPERATURE", "NOVELBUDDY_EMBED_MODEL",
    "NOVELBUDDY_EMBED_BASE_URL", "NOVELBUDDY_EMBED_API_KEY",
    "NOVELBUDDY_EMBED_DIM", "DEEPSEEK_API_KEY", "GEMINI_API_KEY",
    "GEMINI_BASE_URL", "GEMINI_MODEL", "OPENAI_API_KEY", "DASHSCOPE_API_KEY",
    "MOONSHOT_API_KEY", "ZHIPUAI_API_KEY", "GLM_API_KEY",
    "SILICONFLOW_API_KEY", "OLLAMA_API_KEY",
)


@pytest.fixture(autouse=True)
def isolated_env(tmp_path):
    snapshot = dict(os.environ)
    old_path = config.ENV_PATH
    env_file = tmp_path / ".env"
    config.ENV_PATH = env_file
    for key in MODEL_ENV_KEYS:
        os.environ.pop(key, None)
    yield env_file
    config.ENV_PATH = old_path
    os.environ.clear()
    os.environ.update(snapshot)


def _delta(res_text: str) -> str:
    out = []
    for line in res_text.splitlines():
        if line.startswith("data:"):
            try:
                ev = json.loads(line[5:].strip())
            except ValueError:
                continue
            if ev.get("type") == "delta":
                out.append(ev.get("text", ""))
    return "".join(out)


def _free_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def test_chat_auto_loads_same_session_history_local(draft_novel_id):
    session = f"pytest-auto-history-{time.time_ns()}"
    first = client.post("/api/chat", json={
        "mode": "fast",
        "message": "记住我的主角叫林砚",
        "novel_id": draft_novel_id,
        "session_id": session,
        "history": [],
    })
    assert first.status_code == 200
    assert '"type": "done"' in first.text

    # The client intentionally sends an empty history: the server must assemble it.
    second = client.post("/api/chat", json={
        "mode": "fast",
        "message": "刚才我说主角叫什么",
        "novel_id": draft_novel_id,
        "session_id": session,
        "history": [],
    })
    assert second.status_code == 200
    text = _delta(second.text)
    assert "本会话上下文" in text
    assert "林砚" in text

    rows = client.get("/api/history", params={
        "session_id": session, "novel_id": draft_novel_id, "mode": "fast",
    }).json()
    assert any(r["role"] == "user" and "林砚" in r["content"] for r in rows)
    assert any(r["role"] == "assistant" for r in rows)
    deep_rows = client.get("/api/history", params={
        "session_id": session, "novel_id": draft_novel_id, "mode": "deep",
    }).json()
    assert deep_rows == []

    cleared = client.delete("/api/history", params={
        "session_id": session, "novel_id": draft_novel_id, "mode": "fast",
    }).json()
    assert cleared["ok"] is True and cleared["deleted"] >= 2
    assert client.get("/api/history", params={
        "session_id": session, "novel_id": draft_novel_id, "mode": "fast",
    }).json() == []


def test_merge_chat_history_prefers_persisted_and_appends_new_tail():
    persisted = [
        {"role": "user", "content": "u1"},
        {"role": "assistant", "content": "a1"},
    ]
    incoming = [
        {"role": "user", "content": "u1"},
        {"role": "assistant", "content": "a1"},
        {"role": "user", "content": "u2"},
    ]
    merged = merge_chat_history(persisted, incoming, limit=24, current_message="u2")
    assert merged == [
        {"role": "user", "content": "u1"},
        {"role": "assistant", "content": "a1"},
    ]
    merged2 = merge_chat_history(persisted, incoming, limit=24)
    assert [m["content"] for m in merged2] == ["u1", "a1", "u2"]


def test_model_settings_persist_to_env_and_clear(isolated_env):
    os.environ["NOVELBUDDY_PROVIDER"] = "mock"

    status = client.get("/api/admin/model").json()
    assert status["enabled"] is False
    assert status["source"] in ("mock", "local")
    assert any(p["key"] == "deepseek" for p in status["presets"])
    assert any(p["key"] == "gemini" for p in status["presets"])

    res = client.put("/api/admin/model", json={
        "provider": "deepseek",
        "api_key": "sk-test-secret-123456",
        "base_url": "",
        "model": "",
        "temperature": 0.4,
    })
    assert res.status_code == 200, res.text
    saved = res.json()
    assert saved["enabled"] is True
    assert saved["provider"] == "deepseek"
    assert saved["model"] == "deepseek-chat"
    assert saved["temperature"] == 0.4
    assert saved["source"] == "env"
    assert saved["has_api_key"] is True
    assert "sk-test-secret" not in json.dumps(saved)
    assert config.resolve_llm().model == "deepseek-chat"
    assert agent.runtime_info()["model_source"] == "env"
    env_text = isolated_env.read_text(encoding="utf-8")
    assert "NOVELBUDDY_PROVIDER=deepseek" in env_text
    assert "NOVELBUDDY_BASE_URL=https://api.deepseek.com/v1" in env_text
    assert "NOVELBUDDY_MODEL=deepseek-chat" in env_text
    assert "NOVELBUDDY_TEMPERATURE=0.4" in env_text
    assert "DEEPSEEK_API_KEY=sk-test-secret-123456" in env_text
    assert not (isolated_env.parent / "model_config.json").exists()

    # Leaving api_key blank keeps the existing provider key.
    res = client.put("/api/admin/model", json={
        "provider": "deepseek", "api_key": "", "base_url": "", "model": "deepseek-reasoner",
    })
    assert res.status_code == 200
    assert res.json()["model"] == "deepseek-reasoner"
    assert config.resolve_llm().api_key == "sk-test-secret-123456"

    # Clearing the explicit choice falls back to auto-detection from .env.
    cleared = client.delete("/api/admin/model").json()
    assert cleared["enabled"] is True
    assert cleared["provider"] == "deepseek"
    assert cleared["source"] == "env"
    env_after = isolated_env.read_text(encoding="utf-8")
    assert "NOVELBUDDY_PROVIDER=" not in env_after
    assert "DEEPSEEK_API_KEY=sk-test-secret-123456" in env_after


def test_gemini_preset_reads_env_and_page_selection_persists(isolated_env):
    isolated_env.write_text(
        "\n".join([
            "NOVELBUDDY_API_KEY=sk-deepseek-old-123456",
            "NOVELBUDDY_BASE_URL=https://api.deepseek.com/v1",
            "NOVELBUDDY_MODEL=deepseek-chat",
            "GEMINI_API_KEY=sk-gemini-secret-123456",
            "GEMINI_BASE_URL=https://api.88api.net/v1",
            "GEMINI_MODEL=gemini-3.8-flash",
        ]) + "\n",
        encoding="utf-8",
    )
    config.load_env_files()

    status = client.get("/api/admin/model").json()
    assert status["provider"] == "deepseek"
    gemini = next(p for p in status["presets"] if p["key"] == "gemini")
    assert gemini["base_url"] == "https://api.88api.net/v1"
    assert gemini["default_model"] == "gemini-3.8-flash"
    assert gemini["has_key"] is True

    res = client.put("/api/admin/model", json={
        "provider": "gemini",
        "api_key": "",
        "base_url": "",
        "model": "",
        "temperature": 0.5,
    })
    assert res.status_code == 200, res.text
    saved = res.json()
    assert saved["enabled"] is True
    assert saved["provider"] == "gemini"
    assert saved["model"] == "gemini-3.8-flash"
    assert saved["base_url"] == "https://api.88api.net/v1"
    assert saved["has_api_key"] is True
    assert "sk-gemini" not in json.dumps(saved)

    settings = config.resolve_llm()
    assert settings.provider == "gemini"
    assert settings.api_key == "sk-gemini-secret-123456"
    assert settings.model == "gemini-3.8-flash"
    assert settings.base_url == "https://api.88api.net/v1"
    env_text = isolated_env.read_text(encoding="utf-8")
    assert "NOVELBUDDY_PROVIDER=gemini" in env_text
    assert "NOVELBUDDY_BASE_URL=https://api.88api.net/v1" in env_text
    assert "NOVELBUDDY_MODEL=gemini-3.8-flash" in env_text
    assert "GEMINI_BASE_URL=https://api.88api.net/v1" in env_text
    assert "GEMINI_MODEL=gemini-3.8-flash" in env_text
    assert "DEEPSEEK_API_KEY=sk-deepseek-old-123456" in env_text

    # Without an explicit provider, Gemini is still detected from GEMINI_*.
    cleared = client.delete("/api/admin/model").json()
    assert cleared["enabled"] is True
    assert cleared["provider"] == "gemini"
    assert config.resolve_llm().api_key == "sk-gemini-secret-123456"

    # Switching back to DeepSeek reuses the key preserved during the first switch.
    res = client.put("/api/admin/model", json={
        "provider": "deepseek", "api_key": "", "base_url": "", "model": "",
        "temperature": 0.7,
    })
    assert res.status_code == 200, res.text
    assert res.json()["provider"] == "deepseek"
    assert config.resolve_llm().api_key == "sk-deepseek-old-123456"


def test_env_writer_preserves_comments_and_unrelated_keys(isolated_env):
    isolated_env.write_text(
        "# keep this comment\nGITHUB_TOKEN=abc\nNOVELBUDDY_MODEL=old\n",
        encoding="utf-8",
    )
    config._write_env_updates({
        "NOVELBUDDY_MODEL": "new-model",
        "GEMINI_MODEL": "gemini-x",
    })
    text = isolated_env.read_text(encoding="utf-8")
    assert "# keep this comment" in text
    assert "GITHUB_TOKEN=abc" in text
    assert "NOVELBUDDY_MODEL=new-model" in text
    assert "GEMINI_MODEL=gemini-x" in text
    assert os.environ["NOVELBUDDY_MODEL"] == "new-model"


def test_model_connection_test_uses_configured_endpoint(isolated_env):
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(
        fake_app, host="127.0.0.1", port=port, log_level="error",
    ))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        for _ in range(100):
            if server.started:
                break
            time.sleep(0.05)
        assert server.started
        os.environ["NOVELBUDDY_STREAM"] = "0"
        res = client.put("/api/admin/model", json={
            "provider": "custom",
            "api_key": "sk-test",
            "base_url": f"http://127.0.0.1:{port}/v1",
            "model": "fake-model",
            "temperature": 0.2,
        })
        assert res.status_code == 200, res.text
        env_text = isolated_env.read_text(encoding="utf-8")
        assert "NOVELBUDDY_PROVIDER=custom" in env_text
        assert "NOVELBUDDY_API_KEY=sk-test" in env_text
        tested = client.post("/api/admin/model/test", json={}).json()
        assert tested["ok"] is True, tested
        assert tested["model"] == "fake-model"
        assert "latency_ms" in tested
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def test_llm_chat_request_includes_server_loaded_session_history(
    isolated_env, draft_novel_id
):
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(
        fake_app, host="127.0.0.1", port=port, log_level="error",
    ))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        for _ in range(100):
            if server.started:
                break
            time.sleep(0.05)
        assert server.started
        os.environ["NOVELBUDDY_STREAM"] = "0"
        os.environ["NOVELBUDDY_PROVIDER"] = "openai"
        os.environ["NOVELBUDDY_API_KEY"] = "sk-test"
        os.environ["NOVELBUDDY_BASE_URL"] = f"http://127.0.0.1:{port}/v1"
        os.environ["NOVELBUDDY_MODEL"] = "fake-model"
        FAKE_CALLS.clear()
        session = f"pytest-llm-history-{time.time_ns()}"
        first = client.post("/api/chat", json={
            "mode": "deep",
            "message": "帮我找退婚打脸的桥段",
            "novel_id": draft_novel_id,
            "session_id": session,
            "history": [],
        })
        assert first.status_code == 200
        assert '"type": "done"' in first.text
        after_first = len(FAKE_CALLS)
        assert after_first >= 1

        second = client.post("/api/chat", json={
            "mode": "deep",
            "message": "刚才那个结构再总结一下",
            "novel_id": draft_novel_id,
            "session_id": session,
            "history": [],
        })
        assert second.status_code == 200
        assert '"type": "done"' in second.text
        new_calls = FAKE_CALLS[after_first:]
        assert new_calls
        contents = "\n".join(
            str(m.get("content") or "") for m in new_calls[0].get("messages", [])
        )
        assert "帮我找退婚打脸的桥段" in contents
        assert "结构建议" in contents
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def test_admin_page_exposes_model_and_asset_controls():
    html = client.get("/admin").text
    assert 'id="model-section"' in html
    assert 'id="model-provider"' in html
    assert 'id="model-api-key"' in html
    assert 'id="model-save"' in html
    assert 'id="model-test"' in html
    assert "data/model_config.json" not in html
    assert ".env" in html
    main_html = client.get("/").text
    assert "/admin#model-section" in main_html
    assert "模型配置" in main_html


def test_sessions_list_groups_by_session_and_mode(draft_novel_id):
    first_session = f"pytest-session-a-{time.time_ns()}"
    second_session = f"pytest-session-b-{time.time_ns()}"
    first = client.post("/api/chat", json={
        "mode": "fast",
        "message": "第一个会话：设计开篇钩子",
        "novel_id": draft_novel_id,
        "session_id": first_session,
        "history": [],
    })
    assert first.status_code == 200
    second = client.post("/api/chat", json={
        "mode": "deep",
        "message": "第二个会话：检索退婚打脸桥段",
        "novel_id": draft_novel_id,
        "session_id": second_session,
        "history": [],
    })
    assert second.status_code == 200

    rows = client.get("/api/sessions", params={"novel_id": draft_novel_id}).json()
    by_id = {r["id"]: r for r in rows}
    assert first_session in by_id and second_session in by_id
    assert by_id[first_session]["mode"] == "fast"
    assert by_id[second_session]["mode"] == "deep"
    assert "第一个会话" in by_id[first_session]["title"]
    assert "第二个会话" in by_id[second_session]["title"]
    assert by_id[first_session]["message_count"] >= 1
    assert rows.index(by_id[second_session]) < rows.index(by_id[first_session])

    history_rows = client.get("/api/history", params={
        "session_id": second_session,
        "novel_id": draft_novel_id,
        "mode": "deep",
    }).json()
    assert history_rows
    assert all("meta" in r for r in history_rows)
    assert history_rows[0]["meta"].get("mode") == "deep"


def test_chat_history_persists_tool_refs_and_edits_meta(
    draft_novel_id, monkeypatch
):
    async def fake_stream_chat(mode, message, history, context):
        yield {"type": "delta", "text": "已提交改稿"}
        yield {"type": "tool", "state": "start", "name": "propose_edit"}
        yield {"type": "tool", "state": "end", "name": ""}
        yield {"type": "refs", "refs": [{"id": "beat_1", "title": "当众退婚"}]}
        yield {"type": "edit", "edit": {
            "id": "edit_meta_test",
            "op": "edit",
            "path": "章节/第1章.md",
            "target": "draft",
            "old_text": "旧段落",
            "new_text": "新段落",
            "hunks": [],
        }}
        yield {"type": "done"}

    monkeypatch.setattr(agent, "stream_chat", fake_stream_chat)
    session = f"pytest-meta-{time.time_ns()}"
    res = client.post("/api/chat", json={
        "mode": "fast",
        "message": "改一下开头",
        "novel_id": draft_novel_id,
        "session_id": session,
        "history": [],
    })
    assert res.status_code == 200
    rows = client.get("/api/history", params={
        "session_id": session,
        "novel_id": draft_novel_id,
        "mode": "fast",
    }).json()
    assistant = next(r for r in rows if r["role"] == "assistant")
    meta = assistant["meta"]
    assert meta["edits"][0]["id"] == "edit_meta_test"
    assert meta["refs"][0]["id"] == "beat_1"
    assert meta["tools"][0]["name"] == "propose_edit"
    assert meta["tools"][0]["done"] is True


def test_chat_ui_exposes_accept_all_and_session_controls():
    html = client.get("/").text
    assert 'id="chat-accept-all"' in html
    assert 'id="chat-new"' in html
    assert 'id="chat-history"' in html
    assert 'id="session-panel"' in html
    assert "清空当前对话" not in html
    js = client.get("/static/app.js").text
    assert "acceptAllSessionEdits" in js
    assert "pendingSessionEdits" in js
    assert "openSessionPanel" in js
    assert "startNewSession" in js
    css = client.get("/static/style.css").text
    assert ".session-panel" in css
    assert ".accept-all-btn" in css


def test_fast_chat_targets_selected_chapters_for_edit():
    nid = client.post("/api/novels", json={
        "title": "定向修改测试",
        "content": "第1章 甲\n未缩进甲\n\n第2章 乙\n未缩进乙\n\n第3章 丙\n未缩进丙",
    }).json()["id"]
    try:
        res = client.post("/api/chat", json={
            "mode": "fast",
            "message": "帮我改第1、2章，只改这两章",
            "novel_id": nid,
            "context_chapters": [0, 1],
            "session_id": f"pytest-target-{time.time_ns()}",
            "history": [],
        })
        assert res.status_code == 200, res.text
        events = []
        for line in res.text.splitlines():
            if line.startswith("data:"):
                try:
                    events.append(json.loads(line[5:].strip()))
                except ValueError:
                    pass
        edits = [e["edit"] for e in events if e.get("type") == "edit"]
        assert len(edits) == 2
        assert {e["chapter_index"] for e in edits} == {0, 1}
        assert all(e["target"] == "chapter" for e in edits)
        assert all("未缩进" in e["new_text"] for e in edits)
        text = "".join(e.get("text", "") for e in events if e.get("type") == "delta")
        assert "定向修改" in text
    finally:
        client.delete(f"/api/novels/{nid}")
