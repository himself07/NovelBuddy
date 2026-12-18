import json
import socket
import threading
import time

import uvicorn
from fastapi.testclient import TestClient

from app import agent, config, llm
from app.main import app, merge_chat_history
from tests.fake_llm import app as fake_app
from tests.fake_llm import CALLS as FAKE_CALLS

client = TestClient(app)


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


def test_new_model_settings_override_env_and_clear(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "MODEL_CONFIG_PATH", tmp_path / "model_config.json")
    for key in (
        "NOVELBUDDY_PROVIDER", "NOVELBUDDY_API_KEY", "NOVELBUDDY_BASE_URL",
        "NOVELBUDDY_MODEL", "DEEPSEEK_API_KEY", "OPENAI_API_KEY",
        "DASHSCOPE_API_KEY", "MOONSHOT_API_KEY", "ZHIPUAI_API_KEY",
        "GLM_API_KEY", "SILICONFLOW_API_KEY", "OLLAMA_API_KEY",
    ):
        monkeypatch.delenv(key, raising=False)
    # Match the test fixture's offline baseline after clearing settings.
    monkeypatch.setenv("NOVELBUDDY_PROVIDER", "mock")

    status = client.get("/api/admin/model").json()
    assert status["enabled"] is False
    assert status["source"] in ("mock", "local")
    assert any(p["key"] == "deepseek" for p in status["presets"])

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
    assert saved["source"] == "settings"
    assert saved["has_api_key"] is True
    assert "sk-test-secret" not in json.dumps(saved)
    assert config.resolve_llm().model == "deepseek-chat"
    assert agent.runtime_info()["model_source"] == "settings"
    assert (tmp_path / "model_config.json").is_file()

    # Leaving api_key blank keeps the existing key.
    res = client.put("/api/admin/model", json={
        "provider": "deepseek", "api_key": "", "base_url": "", "model": "deepseek-reasoner",
    })
    assert res.status_code == 200
    assert res.json()["model"] == "deepseek-reasoner"

    cleared = client.delete("/api/admin/model").json()
    assert cleared["enabled"] is False
    assert config.resolve_llm().provider == "mock"


def test_model_connection_test_uses_configured_endpoint(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "MODEL_CONFIG_PATH", tmp_path / "model_config.json")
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
        monkeypatch.setenv("NOVELBUDDY_STREAM", "0")
        res = client.put("/api/admin/model", json={
            "provider": "custom",
            "api_key": "sk-test",
            "base_url": f"http://127.0.0.1:{port}/v1",
            "model": "fake-model",
            "temperature": 0.2,
        })
        assert res.status_code == 200, res.text
        tested = client.post("/api/admin/model/test", json={}).json()
        assert tested["ok"] is True, tested
        assert tested["model"] == "fake-model"
        assert "latency_ms" in tested
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def test_llm_chat_request_includes_server_loaded_session_history(
    tmp_path, monkeypatch, draft_novel_id
):
    monkeypatch.setattr(config, "MODEL_CONFIG_PATH", tmp_path / "model_config.json")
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
        monkeypatch.setenv("NOVELBUDDY_STREAM", "0")
        monkeypatch.setenv("NOVELBUDDY_PROVIDER", "openai")
        monkeypatch.setenv("NOVELBUDDY_API_KEY", "sk-test")
        monkeypatch.setenv("NOVELBUDDY_BASE_URL", f"http://127.0.0.1:{port}/v1")
        monkeypatch.setenv("NOVELBUDDY_MODEL", "fake-model")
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
    main_html = client.get("/").text
    assert "/admin#model-section" in main_html
    assert "模型配置" in main_html
