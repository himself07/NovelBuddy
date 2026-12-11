import asyncio
import socket
import threading
import time

import uvicorn

from app import agent
from tests.fake_llm import app as fake_app


def _free_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def test_deep_agent_calls_knowledge_tool(monkeypatch, kb_novel_id):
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

        monkeypatch.setenv("NOVELBUDDY_PROVIDER", "openai")
        monkeypatch.setenv("NOVELBUDDY_API_KEY", "sk-test")
        monkeypatch.setenv("NOVELBUDDY_BASE_URL", f"http://127.0.0.1:{port}/v1")
        monkeypatch.setenv("NOVELBUDDY_MODEL", "fake-model")
        monkeypatch.setenv("NOVELBUDDY_STREAM", "0")

        async def collect():
            events = []
            async for ev in agent.stream_chat(
                "deep",
                "帮我找退婚打脸的桥段",
                [],
                {"novel_id": kb_novel_id, "draft": "", "selection": ""},
            ):
                events.append(ev)
            return events

        events = asyncio.run(collect())
        kinds = [e["type"] for e in events]
        assert "delta" in kinds
        assert "done" in kinds

        tool_events = [e for e in events if e["type"] == "tool" and e["state"] == "start"]
        assert any(e["name"] == "search_beats" for e in tool_events)

        text = "".join(e.get("text", "") for e in events if e["type"] == "delta")
        assert "结构建议" in text

        refs = [e for e in events if e["type"] == "refs"]
        assert refs and refs[0]["refs"]
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def test_fast_agent_has_no_knowledge_tools(monkeypatch, draft_novel_id):
    toolkit = agent.tools_module.make_toolkit(include_kb=False)
    names = {t["function"]["name"] for t in asyncio.run(toolkit.get_tool_schemas())}
    assert "search_beats" not in names
    assert "analyze_draft" in names


def test_runtime_info_shape():
    info = agent.runtime_info()
    assert info["agentscope"] is True
    assert info["mode"] in ("llm", "local")
