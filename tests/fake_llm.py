"""Minimal OpenAI-compatible stub used by tests.

First call asks for the `echo` tool; the call containing the tool result
returns a normal answer. Non-tool requests return a JSON array for the
extraction pipeline.
"""

from __future__ import annotations

import json
from typing import Any

from fastapi import FastAPI, Request

app = FastAPI()
CALLS: list[dict[str, Any]] = []


def completion(message: dict[str, Any], finish: str = "stop") -> dict[str, Any]:
    return {
        "id": "chatcmpl-test",
        "object": "chat.completion",
        "created": 0,
        "model": "fake-model",
        "choices": [{
            "index": 0,
            "message": message,
            "finish_reason": finish,
        }],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
    }


@app.post("/v1/chat/completions")
async def chat(request: Request):
    body = await request.json()
    CALLS.append(body)
    messages = body.get("messages", [])
    tools = body.get("tools") or []

    has_tool_result = any(m.get("role") == "tool" for m in messages)
    tool_names = [t.get("function", {}).get("name") for t in tools]
    if tools and not has_tool_result:
        if "search_beats" in tool_names:
            name = "search_beats"
            args = {"query": "退婚打脸", "precision": 3, "limit": 3}
        else:
            name = "echo"
            args = {"text": "hello"}
        return completion({
            "role": "assistant",
            "content": None,
            "tool_calls": [{
                "id": "call_tool_1",
                "type": "function",
                "function": {"name": name, "arguments": json.dumps(args)},
            }],
        }, finish="tool_calls")

    if tools:
        return completion({
            "role": "assistant",
            "content": "我已经拿到工具结果。结构建议：先压制，再反转，最后给旁观者反应。",
        })

    return completion({
        "role": "assistant",
        "content": json.dumps([{
            "scene_index": 0,
            "type": "face_slap",
            "title": "当众退婚反被打脸",
            "summary": "未婚妻带人上门退婚，主角平静应下，剑匣轻鸣震慑全场。",
            "mechanism": "先压后扬，旁观者反应完成爽感确认。",
            "template": "被轻视 → 亮出一角底牌 → 全场失语",
            "intensity": 4,
            "tags": ["退婚", "打脸", "震惊"],
            "quote": "满厅的茶盏同时裂开",
        }], ensure_ascii=False),
    })


@app.get("/calls")
async def calls():
    return {"count": len(CALLS)}
