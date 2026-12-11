"""Agent tools.

Each function is a plain Python callable; AgentScope wraps it as a FunctionTool.
Docstrings are what the model sees, so they are written as usage instructions.
"""

from __future__ import annotations

import contextvars
import json
from typing import Any

from agentscope.permission import PermissionBehavior, PermissionDecision
from agentscope.tool import Toolkit
from agentscope.skill import LocalSkillLoader

from . import db, retrieve
from .config import SKILLS_DIR
from .extract import analyze_text
from .taxonomy import BEAT_TYPES, type_name
from .textproc import truncate

_current: contextvars.ContextVar[dict[str, Any]] = contextvars.ContextVar(
    "novelbuddy_context", default={}
)

ALLOW = PermissionDecision(behavior=PermissionBehavior.ALLOW, message="NovelBuddy built-in tool")


def set_context(ctx: dict[str, Any]):
    return _current.set(ctx)


def reset_context(token) -> None:
    _current.reset(token)


def current_context() -> dict[str, Any]:
    return _current.get()


def search_beats(
    query: str,
    beat_type: str = "",
    precision: int = 2,
    limit: int = 6,
) -> str:
    """在网文爽点知识库中检索参考案例。

    当用户想要灵感、要找"类似桥段"、要对比同类作品时，先调用本工具，再基于结果给建议。

    Args:
        query: 自然语言描述，例如"退婚当众打脸""主角越阶反杀""开篇获得金手指"。
        beat_type: 可选，爽点类型：打脸/装逼/升级突破/夺宝机缘/绝境反杀/身份揭露/收服人心/复仇雪耻/情感升温/护短救人/金手指/智谋布局/群像震慑/期待悬念/日常调剂。
        precision: 召回精度，1=标签过滤（快），2=全文检索（默认），3=语义融合（深）。
        limit: 返回条数，1-12。
    """
    result = retrieve.search(
        query,
        beat_type=beat_type or None,
        precision=precision,
        limit=max(1, min(12, limit)),
    )
    ctx = current_context()
    ctx["last_refs"] = [
        {
            "id": b["id"],
            "title": b["title"],
            "type_name": b["type_name"],
            "novel_title": b.get("novel_title", ""),
        }
        for b in result["results"]
    ]
    header = f"命中 {len(result['results'])} 条（{result['label']}）"
    return header + "\n" + retrieve.format_cards(result["results"])


def read_beat(beat_id: str) -> str:
    """读取一张爽点卡的完整内容，包括原文场景，用于深入分析或改写参考。

    Args:
        beat_id: 爽点卡 id，来自 search_beats 结果中的 [beat_id: ...]。
    """
    beat = retrieve.get_beat(beat_id)
    if not beat:
        return "没有找到这张爽点卡，可能已被删除。"
    current_context().setdefault("last_refs", []).append({
        "id": beat["id"],
        "title": beat["title"],
        "type_name": beat["type_name"],
        "novel_title": beat.get("novel_title", ""),
    })
    return (
        f"【{beat['type_name']}｜强度 {beat['intensity']}/5】{beat['title']}\n"
        f"作品：《{beat.get('novel_title','')}》 {beat.get('chapter_title','')}\n"
        f"概要：{beat['summary']}\n"
        f"爽感机制：{beat['mechanism']}\n"
        f"可迁移模板：{beat['template']}\n"
        f"标签：{'、'.join(beat.get('tags') or [])}\n"
        f"原文场景：\n{beat.get('scene_text') or beat.get('excerpt') or ''}"
    )


def list_beat_types() -> str:
    """列出知识库使用的爽点分类体系，含每种爽点的定义、爽感机制和迁移模板。

    不确定该检索什么类型、或需要向用户解释分类时调用。
    """
    lines = []
    for t in BEAT_TYPES:
        lines.append(f"- {t['name']}（{t['key']}）：{t['description']}")
        lines.append(f"  机制：{t['mechanism']}")
        lines.append(f"  模板：{t['template']}")
    return "\n".join(lines)


def analyze_draft(text: str = "") -> str:
    """诊断一段草稿的爽点密度与节奏，指出哪里该加爽点、哪里铺垫过长。

    Args:
        text: 要分析的正文片段。留空则分析编辑器中的当前全文。
    """
    ctx = current_context()
    if not text:
        text = ctx.get("draft") or ""
    if not text.strip():
        return "没有可分析的文本。请把要诊断的段落粘贴进来，或先在编辑器里写一段。"

    result = analyze_text(text)
    if result["word_count"] == 0:
        return "没有可分析的文本。"

    lines = [
        f"分析结果：{result['word_count']} 字，{result['scenes']} 个场景，"
        f"识别出 {result['beat_count']} 个爽点，密度 {result['density_per_1k']} 个/千字。"
    ]
    if result["type_counts"]:
        dist = "、".join(f"{k}×{v}" for k, v in sorted(result["type_counts"].items(), key=lambda kv: -kv[1]))
        lines.append(f"类型分布：{dist}")

    top = result["beats"][:5]
    if top:
        lines.append("\n最突出的几个爽点：")
        for i, b in enumerate(top, 1):
            lines.append(
                f"{i}. {type_name(b['type'])}｜强度 {b['intensity']}/5｜{b['title']}"
                f"（场景 {b['scene_index'] + 1}）"
            )

    advice = []
    density = result["density_per_1k"]
    if density < 0.8:
        advice.append("爽点密度偏低（低于 0.8 个/千字）。网文追读节奏通常需要 1.2-2.5 个/千字，建议压缩铺垫，把冲突提前。")
    elif density > 3.5:
        advice.append("爽点密度过高，连续高潮会让读者疲劳。建议插入一个日常或情感场景换气，再做下一次爆发。")
    types = result["type_counts"]
    if not any(types.get(name) for name in ("打脸", "装逼", "身份揭露")):
        advice.append("缺少「打脸/装逼/身份揭露」这类高确认感爽点。可以安排一次被轻视、随后反转的当众场面。")
    if not any(types.get(name) for name in ("升级突破", "金手指", "夺宝机缘")):
        advice.append("缺少成长线兑现。读者需要看到实力或资源的可见增量。")
    if result.get("beats") and result["beats"][0]["intensity"] < 3:
        advice.append("当前爽点强度普遍偏低，冲突的「代价」和「旁观者反应」写得不够具体。")
    if not advice:
        advice.append("整体节奏健康。下一步可以强化「反差」：让反派的轻慢更具体，让旁观者的反应更有层次。")

    lines.append("\n建议：")
    lines.extend(f"- {a}" for a in advice)
    return "\n".join(lines)


def plot_outline(seed: str, genre: str = "", chapters: int = 8) -> str:
    """基于灵感种子生成可执行的分章大纲，并把知识库里的同类爽点作为参考嵌入。

    Args:
        seed: 一句话灵感，例如"废柴少年被退婚后觉醒剑骨"。
        genre: 题材，例如"玄幻""都市""仙侠""悬疑"。
        chapters: 期望章节数，4-20。
    """
    chapters = max(4, min(20, int(chapters or 8)))
    # Fast mode must not touch the knowledge base; deep mode enriches the sheet.
    include_refs = current_context().get("mode") != "fast"
    ref = retrieve.search(seed, precision=3, limit=6) if include_refs else {"results": []}
    ref_types = [r["type"] for r in ref["results"]]
    if not ref_types:
        ref_types = ["face_slap", "cheat", "level_up", "comeback"]

    opening = ref_types[0] if ref_types else "cheat"
    first_big = "face_slap" if "face_slap" in ref_types else ref_types[min(1, len(ref_types) - 1)]
    mid = "level_up" if "level_up" in ref_types else "treasure"
    climax = "comeback" if "comeback" in ref_types else "awe"

    slots = [
        ("开篇钩子", opening, "把主角按在低处，抛出一个读者必须知道答案的问题"),
        ("小爽点", "flex", "让主角用一个小胜利证明「他和别人不一样」"),
        ("目标与敌人", "hook", "给出短期目标和明确的对手，矛盾具体化"),
        ("第一个大爽点", first_big, "铺垫完成，正面兑现一次高确认感爽点"),
        ("新地图", "treasure", "爽点之后立刻打开更大的世界，防止泄气"),
        ("成长兑现", mid, "让读者看到实力/资源的可见增量"),
        ("中段危机", "scheme", "反派设局，主角暂时落入下风"),
        ("卷末高潮", climax, "底牌翻盘，把情绪推到卷末最高点"),
        ("断章钩子", "hook", "用一个新信息改变旧判断，逼读者追更"),
    ]

    lines = [f"# 《{truncate(seed, 24)}》分章大纲（{genre or '通用'}·{chapters} 章）", ""]
    for i in range(chapters):
        slot = slots[min(i, len(slots) - 1)]
        label, tkey, purpose = slot
        name = type_name(tkey)
        lines.append(f"## 第{i + 1}章 · {label}")
        lines.append(f"- 章节功能：{purpose}")
        lines.append(f"- 主爽点：{name}")
        if i < len(slots) - 1:
            lines.append(f"- 断章：留一个未解决的问题，接下一章的「{slots[i + 1][0]}」")
        else:
            lines.append("- 断章：卷末留最大悬念，下一卷开局兑现")
        lines.append("")

    if ref["results"]:
        lines.append("## 可参考的同类爽点")
        for i, b in enumerate(ref["results"][:4], 1):
            lines.append(
                f"{i}. 【{b['type_name']}｜《{b.get('novel_title','')}》】{b['title']}"
                f" — {truncate(b['template'], 60)}"
            )
        lines.append("")
        lines.append("提示：参考的是结构，不是句子。换掉人物、世界观和具体冲突，保留「压制→反转→反应」的节奏。")

    return "\n".join(lines)


def save_inspiration(title: str, content: str, tags: str = "") -> str:
    """把一条灵感或结构方案存入灵感本，之后可以在左侧"灵感本"中查看。

    Args:
        title: 灵感标题，简短具体。
        content: 灵感正文，可以是桥段、台词、章节方案。
        tags: 逗号分隔的标签，例如"打脸,宗门,开篇"。
    """
    tag_list = [t.strip() for t in (tags or "").replace("，", ",").split(",") if t.strip()]
    with db.db() as conn:
        iid = db.new_id("insp")
        conn.execute(
            "INSERT INTO inspirations(id, title, content, tags, source_beat_ids, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?)",
            (iid, truncate(title, 60), content, db.json_dumps(tag_list), "[]", db.now(), db.now()),
        )
    return f"已存入灵感本：{truncate(title, 40)}（id: {iid}）"


def kb_overview() -> str:
    """查看网文知识库的规模、收录作品和各类型爽点分布。"""
    s = retrieve.stats()
    if s["beats"] == 0:
        return "知识库还是空的。请先在左侧「知识库」里导入 txt 全文并拆书。"
    with db.db() as conn:
        novels = conn.execute(
            "SELECT title, author, word_count FROM novels WHERE kind='kb' ORDER BY updated_at DESC"
        ).fetchall()
    lines = [f"知识库：{s['novels']} 部作品，{s['beats']} 张爽点卡，{s['scenes']} 个场景。"]
    lines.append("类型分布：" + "、".join(f"{t['name']}×{t['count']}" for t in s["types"]))
    lines.append("收录作品：")
    for n in novels:
        lines.append(f"- 《{n['title']}》{n['author'] or ''}（{n['word_count']} 字）")
    return "\n".join(lines)


KB_TOOLS = [search_beats, read_beat, kb_overview, list_beat_types]
WRITING_TOOLS = [analyze_draft, plot_outline, save_inspiration]


def make_toolkit(*, include_kb: bool) -> Toolkit:
    tools = KB_TOOLS + WRITING_TOOLS if include_kb else WRITING_TOOLS + [list_beat_types]
    functions = []
    from agentscope.tool import FunctionTool

    readonly = {search_beats, read_beat, list_beat_types, analyze_draft,
                plot_outline, kb_overview}
    for fn in tools:
        functions.append(
            FunctionTool(func=fn, permission=ALLOW, is_read_only=(fn in readonly))
        )
    loaders = []
    if SKILLS_DIR.exists():
        loaders.append(LocalSkillLoader(str(SKILLS_DIR), scan_subdir=True))
    return Toolkit(tools=functions, skills_or_loaders=loaders)
