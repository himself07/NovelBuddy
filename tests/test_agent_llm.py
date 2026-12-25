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


def test_context_block_includes_picked_chapters():
    block = agent._context_block({
        "mode": "fast",
        "picked_chapters": [
            {"title": "第3章 夜雨", "content": "她在雨里等他。"},
        ],
    })
    assert "第3章 夜雨" in block
    assert "她在雨里等他。" in block


def test_context_block_includes_mentions_and_rules():
    block = agent._context_block({
        "mode": "fast",
        "mentions": [
            {"type": "chapter", "title": "第2章 夜雨", "content": "雨。"},
            {"type": "beat", "title": "当众退婚", "content": "压制→反转。"},
        ],
        "rules": "禁用词：邪魅一笑",
    })
    assert "@[章节] 第2章 夜雨" in block
    assert "@[桥段卡] 当众退婚" in block
    assert "禁用词" in block


def test_context_block_includes_planning_memory_and_status():
    block = agent._context_block({
        "mode": "fast",
        "planning": [{
            "title": "作品大纲", "path": "构思/作品大纲.md",
            "content": "# 作品大纲\n\n## 一句话故事\n",
        }],
        "memory": [{
            "title": "主角状态", "path": "记忆/主角状态.md",
            "content": "# 主角状态\n- 地点：青石镇\n- 等级：炼气三层\n- 目标：复仇\n",
        }],
    })
    assert "创作、续写、改稿前必须先对齐" in block
    assert "构思/作品大纲.md：空/模板" in block
    assert "记忆/主角状态.md：已填写" in block


def test_local_generic_mentions_loaded_settings():
    events = []

    async def collect():
        async for ev in agent.stream_chat("fast", "这本书接下来怎么写", [], {
            "planning": [{"title": "作品大纲", "content": "一句话故事：少年被退婚。"}],
            "memory": [{"title": "主角状态", "content": "- 地点：青石镇\n- 等级：炼气三层"}],
        }):
            events.append(ev)

    asyncio.run(collect())
    text = "".join(e.get("text", "") for e in events if e["type"] == "delta")
    assert "已加载本书设定" in text
    assert "少年被退婚" in text


def test_embedding_provider_is_independent_from_chat(monkeypatch):
    for key in (
        "NOVELBUDDY_PROVIDER", "NOVELBUDDY_API_KEY", "NOVELBUDDY_BASE_URL",
        "NOVELBUDDY_MODEL", "NOVELBUDDY_EMBED_MODEL", "NOVELBUDDY_EMBED_BASE_URL",
        "NOVELBUDDY_EMBED_API_KEY", "ZHIPUAI_API_KEY", "GLM_API_KEY",
        "DEEPSEEK_API_KEY", "GEMINI_API_KEY", "GEMINI_BASE_URL", "GEMINI_MODEL",
        "DASHSCOPE_API_KEY", "MOONSHOT_API_KEY",
        "OPENAI_API_KEY", "SILICONFLOW_API_KEY", "OLLAMA_API_KEY",
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("NOVELBUDDY_API_KEY", "deepseek-key")
    monkeypatch.setenv("NOVELBUDDY_BASE_URL", "https://api.deepseek.com/v1")
    monkeypatch.setenv("NOVELBUDDY_MODEL", "deepseek-chat")
    monkeypatch.setenv("NOVELBUDDY_EMBED_MODEL", "embedding-3")
    monkeypatch.setenv("GLM_API_KEY", "glm-key")

    from app.config import resolve_embedding, resolve_llm

    chat = resolve_llm()
    emb = resolve_embedding()
    assert chat.provider == "deepseek"
    assert emb.model == "embedding-3"
    assert emb.base_url == "https://open.bigmodel.cn/api/paas/v4"
    assert emb.api_key == "glm-key"


def test_glm_key_alias_is_detected(monkeypatch):
    for key in (
        "NOVELBUDDY_PROVIDER", "NOVELBUDDY_API_KEY", "NOVELBUDDY_BASE_URL",
        "NOVELBUDDY_MODEL", "NOVELBUDDY_EMBED_MODEL",
        "ZHIPUAI_API_KEY", "GLM_API_KEY", "DEEPSEEK_API_KEY",
        "GEMINI_API_KEY", "GEMINI_BASE_URL", "GEMINI_MODEL", "DASHSCOPE_API_KEY",
        "MOONSHOT_API_KEY", "OPENAI_API_KEY", "SILICONFLOW_API_KEY", "OLLAMA_API_KEY",
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("GLM_API_KEY", "test-key")

    from app.config import resolve_llm

    settings = resolve_llm()
    assert settings.provider == "glm"
    assert settings.embed_model == "embedding-3"
    assert settings.base_url.endswith("/api/paas/v4")


def test_context_block_mentions_selected_kb_books():
    block = agent._context_block({
        "mode": "deep",
        "kb_novel_ids": ["kb_1"],
        "kb_novel_titles": ["测试参考书"],
    })
    assert "测试参考书" in block
    assert "限定" in block


def test_context_block_includes_target_chapters_and_instruction_scope():
    block = agent._context_block({
        "mode": "fast",
        "target_chapters": [
            {"index": 1, "title": "第2章 夜雨", "path": "章节/第2章 夜雨.md", "word_count": 2100},
            {"index": 2, "title": "第3章 归来", "path": "章节/第3章 归来.md", "word_count": 1900},
        ],
    })
    assert "定向修改目标章节" in block
    assert "[1] 第2章 夜雨" in block and "章节/第2章 夜雨.md" in block
    assert "只改这些章节" in block
    assert "同步更新受影响的 记忆/ 文件" in block


def test_local_targeted_chapter_edit_only_touches_requested_chapter():
    files = {
        "章节/第1章 甲.md": "第1章 甲\n未缩进甲",
        "章节/第2章 乙.md": "第2章 乙\n未缩进乙",
        "记忆/人设状态.md": "主角：林砚",
    }
    events = []

    async def collect():
        async for ev in agent.stream_chat("fast", "帮我改第2章，只改这一章", [], {
            "files": files,
            "draft": files["章节/第1章 甲.md"],
            "target_chapters": [{"index": 0, "title": "第1章 甲", "path": "章节/第1章 甲.md"}],
        }):
            events.append(ev)

    asyncio.run(collect())
    edits = [e["edit"] for e in events if e.get("type") == "edit"]
    assert len(edits) == 1
    assert edits[0]["target"] == "chapter"
    assert edits[0]["chapter_index"] == 1
    assert edits[0]["path"] == "章节/第2章 乙.md"
    assert "第1章 甲" not in edits[0]["new_text"]
    text = "".join(e.get("text", "") for e in events if e.get("type") == "delta")
    assert "定向修改" in text
