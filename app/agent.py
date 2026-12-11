"""Agent layer: fast / deep chat built on AgentScope.

Fast mode: writing partner with writing tools and skills, no knowledge-base
access. Deep mode: same, plus the 爽点 knowledge base (multi-precision recall
tools). With no model configured, a local deterministic engine answers so the
product is usable out of the box.
"""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any, AsyncGenerator

from . import retrieve
from .config import ENV_FILES, LLMSettings, resolve_llm
from .extract import analyze_text
from .taxonomy import BEAT_TYPES, type_name
from .textproc import truncate, word_count
from . import tools as tools_module

try:
    from agentscope.agent import Agent, ReActConfig
    from agentscope.credential import OpenAICredential
    from agentscope.message import AssistantMsg, UserMsg
    from agentscope.model import OpenAIChatModel
    import agentscope.event as ASevent

    AGENTSCOPE_READY = True
except Exception:  # pragma: no cover - agent framework optional at import time
    AGENTSCOPE_READY = False


FAST_SYSTEM = """你是 NovelBuddy 的快速写作搭档，服务对象是职业网文作者。

你的能力：
- 设计爽点、钩子、冲突和断章
- 诊断节奏，指出铺垫过长、爽点过密或情绪没兑现的位置
- 生成分章大纲、人物关系、台词钩子
- 把模糊灵感拆成可执行的情节节点

工作原则：
1. 先给结论，再给理由。不要空泛地说"要增强冲突"，要指出第几段、改成什么、为什么。
2. 网文优先：节奏快、情绪明确、每章有兑现。避免文学化的自我陶醉。
3. 需要分析用户正文时调用 analyze_draft；需要大纲时调用 plot_outline；用户认可某个方案时用 save_inspiration 存下来。
4. 不要一次写几千字正文。除非用户明确要求，默认给结构、节点、台词钩子。
5. 用简体中文，Markdown 结构化输出。

当前上下文：
{context}
"""

DEEP_SYSTEM = """你是 NovelBuddy 的深度创作伙伴，服务对象是职业网文作者。你背后有一个从大量网文拆解出来的"爽点知识库"。

工作方式：
1. 用户要找灵感、要类似桥段、要对比同类作品时，必须先调用 search_beats 检索，再基于命中结果给建议。不要凭空编造"某本书里……"。
2. 需要细节时用 read_beat 读取原文场景。需要了解分类时用 list_beat_types。需要概览时用 kb_overview。
3. 检索结果要"翻译"成写作方案：保留结构（压制→反转→反应），替换人物、世界观和具体冲突。不要照抄原句。
4. 引用格式：【《作品》第X章·类型】。只引用真实命中的卡片。
5. 用户正文诊断用 analyze_draft；生成大纲用 plot_outline；用户认可的方案用 save_inspiration 存下。
6. 不要一次写几千字正文。默认给结构、冲突节点、台词钩子。
7. 用简体中文，Markdown 结构化输出。结论先行。

当前上下文：
{context}
"""


def _context_block(context: dict[str, Any]) -> str:
    parts = []
    title = context.get("novel_title")
    parts.append(f"正在写的作品：《{title}》" if title else "尚未选择作品")
    draft = context.get("draft") or ""
    if draft:
        parts.append(f"正文共 {word_count(draft)} 字。开头摘录：\n{draft[:800]}")
    selection = context.get("selection") or ""
    if selection:
        parts.append(f"光标选中的内容：\n{truncate(selection, 1200)}")
    mode = context.get("mode")
    if mode == "deep":
        parts.append("用户当前处于深度模式，可以使用知识库检索。")
    else:
        parts.append("用户当前处于快速模式，聚焦写作本身，不引用知识库。")
    return "\n".join(parts)


def _build_model(settings: LLMSettings):
    import os

    credential = OpenAICredential(
        api_key=settings.api_key,
        base_url=settings.base_url,
    )
    stream = os.environ.get("NOVELBUDDY_STREAM", "1").lower() not in ("0", "false", "no")
    return OpenAIChatModel(
        credential=credential,
        model=settings.model,
        stream=stream,
        max_retries=2,
        context_size=64000,
    )


def _build_agent(mode: str, context: dict[str, Any]):
    settings = resolve_llm()
    system = (DEEP_SYSTEM if mode == "deep" else FAST_SYSTEM).format(
        context=_context_block(context)
    )
    return Agent(
        name="NovelBuddy",
        system_prompt=system,
        model=_build_model(settings),
        toolkit=tools_module.make_toolkit(include_kb=(mode == "deep")),
        react_config=ReActConfig(max_iters=6),
    )


def _history_messages(history: list[dict[str, Any]]) -> list[Any]:
    out = []
    for msg in history[-12:]:
        role = msg.get("role")
        content = str(msg.get("content") or "").strip()
        if not content:
            continue
        if role == "user":
            out.append(UserMsg(name="user", content=content))
        elif role == "assistant":
            out.append(AssistantMsg(name="NovelBuddy", content=content))
    return out


def _map_event(ev: Any) -> dict[str, Any] | None:
    name = type(ev).__name__
    if name == "TextBlockDeltaEvent":
        return {"type": "delta", "text": getattr(ev, "delta", "")}
    if name == "ThinkingBlockDeltaEvent":
        return {"type": "thinking", "text": getattr(ev, "delta", "")}
    if name == "ToolCallStartEvent":
        return {
            "type": "tool",
            "state": "start",
            "name": getattr(ev, "tool_call_name", ""),
        }
    if name == "ToolResultEndEvent":
        return {
            "type": "tool",
            "state": "end",
            "name": "",
            "status": str(getattr(ev, "state", "")),
        }
    if name == "ExceedMaxItersEvent":
        return {"type": "notice", "text": "已达到工具调用上限，先给你阶段性结论。"}
    if name == "ReplyEndEvent":
        return {"type": "end"}
    return None


async def _stream_agent(
    mode: str,
    message: str,
    history: list[dict[str, Any]],
    context: dict[str, Any],
) -> AsyncGenerator[dict[str, Any], None]:
    agent = _build_agent(mode, context)
    prior = _history_messages(history)
    if prior:
        agent.observe(prior)

    ctx = dict(context)
    ctx["last_refs"] = []
    token = tools_module.set_context(ctx)
    try:
        async for ev in agent.reply_stream(
            UserMsg(name="user", content=message),
            yield_final_msg=True,
        ):
            if isinstance(ev, str):
                continue
            mapped = _map_event(ev)
            if mapped:
                yield mapped
    finally:
        tools_module.reset_context(token)

    refs = ctx.get("last_refs") or []
    if refs:
        yield {"type": "refs", "refs": refs}
    yield {"type": "done"}


# --------------------------------------------------------------------------
# Local fallback engine
# --------------------------------------------------------------------------

LOCAL_NOTICE = (
    "当前未配置大模型，正在使用**本地演示引擎**。"
    "它基于规则识别爽点、检索知识库并生成结构化建议。"
    "配置 `NOVELBUDDY_API_KEY` 后可切换到真正的大模型对话。\n\n"
)


def _extract_query(message: str) -> str:
    q = message
    for w in ("帮我", "请", "找", "检索", "搜索", "参考", "一下", "看看",
              "有没有", "类似", "相关", "的", "几个", "一些"):
        q = q.replace(w, " ")
    return re.sub(r"\s+", " ", q).strip() or message


def _local_beat_answer(message: str, context: dict[str, Any]) -> tuple[str, list[dict]]:
    query = _extract_query(message)
    result = retrieve.search(query, precision=3, limit=5)
    if not result["results"]:
        result = retrieve.search(message, precision=2, limit=5)
    if not result["results"]:
        result = retrieve.search("", precision=1, limit=5, min_intensity=3)

    if not result["results"]:
        return (
            "知识库里还没有可用的爽点卡。\n\n"
            "先在左侧「知识库」导入一本参考作品的 txt 全文，点「开始拆书」，"
            "再回来问我要同类桥段。"
        ), []

    lines = [f"从知识库命中 {len(result['results'])} 条，按可迁移性排序：\n"]
    for i, b in enumerate(result["results"], 1):
        lines.append(f"**{i}. {b['type_name']}｜{b['title']}**（强度 {b['intensity']}/5）")
        lines.append(f"- 结构：{b['template']}")
        lines.append(f"- 爽感来源：{truncate(b['mechanism'], 70)}")
        lines.append(f"- 出处：《{b.get('novel_title','')}》{b.get('chapter_title','')}")
        lines.append("")
    lines.append("**怎么用**：不要照搬人物和世界观。保留「压制→反转→旁观者反应」的三段式，"
                 "换掉冲突的具体载体（退婚换成夺名额、宗门大比换成项目答辩），读者会认结构，不会认台词。")
    refs = [
        {
            "id": b["id"],
            "title": b["title"],
            "type_name": b["type_name"],
            "novel_title": b.get("novel_title", ""),
        }
        for b in result["results"]
    ]
    return "\n".join(lines), refs


def _local_outline(seed: str, context: dict[str, Any]) -> str:
    from .tools import plot_outline

    return plot_outline(seed or context.get("novel_title") or "一个被低估的少年", chapters=8)


def _local_analysis(text: str) -> str:
    from .tools import analyze_draft

    return analyze_draft(text)


def _local_generic(message: str, context: dict[str, Any]) -> str:
    draft = context.get("draft") or ""
    selection = context.get("selection") or ""
    wc = word_count(draft)

    lines = [f"我先按网文的节奏给你拆一下这个问题。\n"]
    lines.append(f"**现状**：当前正文 {wc} 字" + (f"，选中 {word_count(selection)} 字。" if selection else "。"))
    lines.append("")
    lines.append("**可以落地的三个方向**：")
    lines.append("1. **先定情绪，再定情节**。这一章读者合上书时应该是什么情绪？爽、紧张、心动还是好奇？情绪定了，情节才有筛选标准。")
    lines.append("2. **把冲突具体化**。不要写「被人看不起」，要写清楚谁、在什么场合、说了哪句话、在场有几个人。轻慢越具体，后面的反转越爽。")
    lines.append("3. **给一个可兑现的承诺**。本章至少要兑现一个小爽点（一次打脸、一次突破、一条关键信息），并在结尾抛出新问题。")
    lines.append("")
    lines.append("**下一步**：把你想写的那段贴进编辑器，我可以用 `analyze_draft` 帮你标出爽点密度和该补的位置；"
                 "或者直接说「帮我找三个退婚打脸的桥段」，我走深度模式从知识库里调案例。")
    return "\n".join(lines)


async def _stream_local(
    mode: str,
    message: str,
    context: dict[str, Any],
) -> AsyncGenerator[dict[str, Any], None]:
    yield {"type": "start"}
    text = ""
    refs: list[dict] = []

    wants_kb = any(k in message for k in ("爽点", "桥段", "参考", "例子", "类似", "知识库", "检索", "拆解"))
    wants_outline = any(k in message for k in ("大纲", "规划", "章节安排", "分章"))
    wants_analysis = any(k in message for k in ("分析", "诊断", "节奏", "这段", "密度", "改改"))

    if mode == "deep" and wants_kb:
        yield {"type": "tool", "state": "start", "name": "search_beats"}
        answer, refs = _local_beat_answer(message, context)
        text = LOCAL_NOTICE + answer
        yield {"type": "tool", "state": "end", "name": "search_beats"}
    elif wants_outline:
        yield {"type": "tool", "state": "start", "name": "plot_outline"}
        text = LOCAL_NOTICE + _local_outline(_extract_query(message), context)
        yield {"type": "tool", "state": "end", "name": "plot_outline"}
    elif wants_analysis:
        target = context.get("selection") or context.get("draft") or ""
        yield {"type": "tool", "state": "start", "name": "analyze_draft"}
        text = LOCAL_NOTICE + _local_analysis(target)
        yield {"type": "tool", "state": "end", "name": "analyze_draft"}
    else:
        text = LOCAL_NOTICE + _local_generic(message, context)
        if mode == "fast" and wants_kb:
            text += "\n\n> 提示：快速模式不连接知识库。切到「深度对话」可以直接检索参考桥段。"

    for i in range(0, len(text), 12):
        yield {"type": "delta", "text": text[i:i + 12]}
        await asyncio.sleep(0.008)
    if refs:
        yield {"type": "refs", "refs": refs}
    yield {"type": "done"}


async def stream_chat(
    mode: str,
    message: str,
    history: list[dict[str, Any]],
    context: dict[str, Any],
) -> AsyncGenerator[dict[str, Any], None]:
    context = dict(context or {})
    context["mode"] = mode
    settings = resolve_llm()
    if not (AGENTSCOPE_READY and settings.enabled):
        async for ev in _stream_local(mode, message, context):
            yield ev
        return

    try:
        async for ev in _stream_agent(mode, message, history, context):
            yield ev
    except Exception as exc:  # surface a usable message instead of a broken stream
        yield {
            "type": "error",
            "text": f"模型调用失败：{exc}。已切换为本地引擎。",
        }
        async for ev in _stream_local(mode, message, context):
            if ev["type"] in ("delta", "done"):
                yield ev


def runtime_info() -> dict[str, Any]:
    settings = resolve_llm()
    return {
        "agentscope": AGENTSCOPE_READY,
        "model_enabled": settings.enabled,
        "provider": settings.provider,
        "provider_label": settings.label,
        "model": settings.model if settings.enabled else "",
        "mode": "llm" if settings.enabled else "local",
        "config_files": list(ENV_FILES),
    }
