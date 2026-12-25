"""Agent tools.

Each function is a plain Python callable; AgentScope wraps it as a FunctionTool.
Docstrings are what the model sees, so they are written as usage instructions.
"""

from __future__ import annotations

import contextvars
import json
import re
from pathlib import Path
from typing import Any

from agentscope.permission import PermissionBehavior, PermissionDecision
from agentscope.tool import Toolkit
from agentscope.skill import LocalSkillLoader

from . import agent_assets
from . import cards as cards_module
from . import chapters as chapters_module
from . import db, editops, retrieve, skills_store, story_state
from . import memory_index
from . import review as review_module
from . import workspace as workspace_module
from .config import SKILLS_DIR
from .diff import build_edit
from .extract import analyze_text
from .taxonomy import BEAT_TYPES, type_name
from .textproc import truncate, word_count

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
    kind: str = "trope",
) -> str:
    """在网文知识库中检索参考卡片。

    知识库有三种粒度：
    - trope（桥段卡）：1-3 章内的最小爽点单元，写具体章节、抠爽点时用；
    - story（故事卡）：多章剧情蓝图（起承转合/明暗双线/多维影响），规划卷和大纲时用；
    - character（人设卡）：不绑定剧情的抽象性格说明书，设计人物时用。

    当用户想要灵感、要找"类似桥段"、要对比同类作品、要设计人物或剧情线时，先调用本工具，再基于结果给建议。
    如果界面限定了参考书目范围，本工具会自动只在所选知识库作品内检索。

    Args:
        query: 自然语言描述，例如"退婚当众打脸""主角越阶反杀""幕后操盘型大佬""女老板被同行围剿后破局"。
        beat_type: 可选，桥段类型：打脸/装逼/升级突破/夺宝机缘/绝境反杀/身份揭露/收服人心/复仇雪耻/情感升温/护短救人/金手指/智谋布局/群像震慑/期待悬念/日常调剂。故事卡和人设卡不需要。
        precision: 召回精度，1=标签过滤（快），2=全文检索（默认），3=语义融合（深）。
        limit: 返回条数，1-12。
        kind: 卡片粒度，trope/桥段卡、story/故事卡、character/人设卡，留空则全部。
    """
    ctx = current_context()
    scope = ctx.get("kb_novel_ids") or None
    result = retrieve.search(
        query,
        kind=kind or None,
        beat_type=beat_type or None,
        precision=precision,
        limit=max(1, min(12, limit)),
        novel_ids=scope,
    )
    ctx["last_refs"] = [
        {
            "id": b["id"],
            "title": b["title"],
            "type_name": b["type_name"],
            "kind": b.get("kind", "trope"),
            "kind_name": b.get("kind_name", ""),
            "novel_title": b.get("novel_title", ""),
        }
        for b in result["results"]
    ]
    scope_note = ""
    if scope:
        titles = ctx.get("kb_novel_titles") or []
        scope_note = "，限定作品：" + "、".join(f"《{t}》" for t in titles) if titles else "，已限定参考书目"
    header = f"命中 {len(result['results'])} 条（{result['label']}{scope_note}）"
    return header + "\n" + retrieve.format_cards(result["results"])


def read_beat(beat_id: str) -> str:
    """读取一张卡片的完整内容（桥段卡含原文场景；故事卡含分步剧情；人设卡含性格与行为逻辑），用于深入分析或改写参考。

    需要一次读多张卡时改用 read_beats，不要逐张调用。

    Args:
        beat_id: 卡片 id，来自 search_beats 结果中的 [beat_id: ...]。
    """
    beat = retrieve.get_beat(beat_id)
    if not beat:
        return "没有找到这张卡片，可能已被删除。"
    current_context().setdefault("last_refs", []).append({
        "id": beat["id"],
        "title": beat["title"],
        "type_name": beat["type_name"],
        "kind": beat.get("kind", "trope"),
        "kind_name": beat.get("kind_name", ""),
        "novel_title": beat.get("novel_title", ""),
    })
    payload = beat.get("payload") or {}
    kind = beat.get("kind") or "trope"
    lines = [
        f"【{beat.get('kind_name') or kind}{'｜' + beat['type_name'] if kind == 'trope' else ''}"
        f"｜质量 {beat.get('quality') or 0:g}】{beat['title']}",
        f"作品：《{beat.get('novel_title','')}》 {beat.get('chapter_title','')}",
    ]
    if kind == "story":
        lines.append(f"故事梗概：{beat['summary']}")
        if payload.get("goal"):
            lines.append(f"主角目标：{payload['goal']}")
        steps = payload.get("steps") or []
        lines.append(f"剧情点（共 {len(steps)} 点）：")
        for i, step in enumerate(steps, 1):
            phase = f"[{step.get('phase')}]" if step.get("phase") else ""
            lines.append(f"{i}. {phase}{step.get('title','')}：{step.get('description','')}")
            for sub in step.get("substeps") or []:
                lines.append(f"  - {sub}")
        if payload.get("outcome"):
            lines.append(f"最终结局：{payload['outcome']}")
        lines_obj = payload.get("lines") or {}
        if lines_obj.get("bright") or lines_obj.get("dark"):
            lines.append(f"明线：{lines_obj.get('bright','')}")
            lines.append(f"暗线：{lines_obj.get('dark','')}")
        impact = payload.get("impact") or {}
        for label, key in (("角色影响", "characters"), ("剧情影响", "plot"), ("格局影响", "world")):
            if impact.get(key):
                lines.append(f"{label}：{impact[key]}")
        quotes = payload.get("quotes") or []
        if quotes:
            lines.append("原文引用：")
            for q in quotes[:4]:
                if isinstance(q, dict):
                    ch = f"（{q.get('chapter')}）" if q.get("chapter") else ""
                    lines.append(f"「{q.get('text') or ''}」{ch}")
                elif q:
                    lines.append(f"「{q}」")
    elif kind == "character":
        lines.append(f"一句话概述：{beat['summary']}")
        if payload.get("contrast"):
            lines.append(f"反差：{payload['contrast']}")
        for label, key in (("图什么", "wants"), ("不干啥", "avoids"), ("有啥毛病", "flaws"),
                           ("说话习惯", "speech"), ("办事习惯", "action"), ("在书里干啥用", "usage")):
            if payload.get(key):
                lines.append(f"{label}：{payload[key]}")
        if payload.get("traits"):
            lines.append(f"性格关键词：{'、'.join(payload['traits'])}")
        for ev in payload.get("evidence") or []:
            lines.append(f"原文佐证：「{ev}」")
    else:
        lines.append(f"桥段梗概：{beat['summary']}")
        for label, key in (("情绪钩子", "hook"), ("核心冲突", "conflict"),
                           ("爽点释放", "release"), ("局部闭环", "loop")):
            if payload.get(key):
                lines.append(f"{label}：{payload[key]}")
        lines.append(f"爽感机制：{beat['mechanism']}")
        lines.append(f"可迁移模板：{beat['template']}")
        lines.append(f"标签：{'、'.join(beat.get('tags') or [])}")
        lines.append(f"原文场景：\n{beat.get('scene_text') or beat.get('excerpt') or ''}")
    return "\n".join(lines)


def _split_list_spec(spec: str) -> list[str]:
    raw = str(spec or "").replace("，", ",").replace("、", ",")
    raw = raw.replace("；", ",").replace(";", ",").replace("\r", "\n")
    out: list[str] = []
    for chunk in raw.splitlines():
        for part in chunk.split(","):
            part = part.strip().strip("[]()（）'\"`").strip()
            if part:
                out.append(part)
    return out


def _clip_int(value: Any, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _format_index_ranges(indices: list[int]) -> str:
    if not indices:
        return ""
    spans: list[str] = []
    start = prev = indices[0]
    for n in indices[1:]:
        if n == prev + 1:
            prev = n
            continue
        spans.append(str(start) if start == prev else f"{start}-{prev}")
        start = prev = n
    spans.append(str(start) if start == prev else f"{start}-{prev}")
    return ",".join(spans)


def read_beats(beat_ids: str = "", max_total: int = 20000) -> str:
    """一次读取多张卡片的完整内容。命中多张卡时优先用本工具，不要逐张调用 read_beat。

    Args:
        beat_ids: 卡片 id 列表，用逗号或换行分隔，来自 search_beats / match_story_cards 的结果。
        max_total: 本次返回的总字符预算，2000-60000；超出时停止并提示剩余卡片。
    """
    ids: list[str] = []
    for item in _split_list_spec(beat_ids):
        if item.lower().startswith("beat_id:"):
            item = item.split(":", 1)[1].strip()
        if item and item not in ids:
            ids.append(item)
    if not ids:
        return "beat_ids 不能为空。请传入一个或多个卡片 id，例如 \"beat_xxx,beat_yyy\"。"
    max_total = _clip_int(max_total, 20000, 2000, 60000)
    blocks: list[str] = []
    used = 0
    remaining: list[str] = []
    for pos, beat_id in enumerate(ids):
        if used >= max_total:
            remaining.extend(ids[pos:])
            break
        block = read_beat(beat_id)
        if used and used + len(block) > max_total:
            remaining.extend(ids[pos:])
            break
        if len(block) > max_total:
            block = block[:max_total].rstrip() + f"\n\n…（内容过长已截断，原长 {len(block)} 字）"
        blocks.append(block)
        used += len(block)
    lines = [f"批量读取 {len(blocks)}/{len(ids)} 张卡片："]
    lines.append("\n\n---\n\n".join(blocks))
    if remaining:
        lines.append(
            f"\n还有 {len(remaining)} 张卡片未读取（{', '.join(remaining)}）。"
            f"继续用 read_beats(beat_ids=\"{','.join(remaining)}\")，或调大 max_total。"
        )
    return "\n".join(lines)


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


def read_draft(source: str = "draft", start: int = 0, length: int = 6000) -> str:
    """读取编辑器里的正文或选中内容，改稿前用来拿到完整原文。

    Args:
        source: draft=编辑器全文，selection=当前选中内容。
        start: 起始字符位置，从 0 开始；长文翻页时使用。
        length: 本次读取的字符数，1-12000。
    """
    ctx = current_context()
    text = ctx.get("selection") if source == "selection" else ctx.get("draft")
    text = text or ""
    if not text.strip():
        return "编辑器里没有可读取的正文。"
    start = max(0, int(start or 0))
    length = max(1, min(12000, int(length or 6000)))
    chunk = text[start:start + length]
    header = f"共 {len(text)} 字，本次读取 {start}-{start + len(chunk)} 字。"
    footer = ""
    if not chunk:
        return "起点超出正文长度。"
    if start + len(chunk) < len(text):
        footer = f"\n\n…还有 {len(text) - start - len(chunk)} 字，继续读取请用 start={start + len(chunk)}。"
    return header + "\n" + chunk + footer


def propose_edit(new_text: str, target: str = "auto", chapter: int = -1,
                 note: str = "") -> str:
    """把改稿结果提交到左侧编辑器，作者会看到逐段差异并决定接受或忽略。

    当用户要求改写、润色、扩写、精简、调整节奏或重写对白时，调用本工具提交完整新文本，
    不要在对话里贴长正文。作者会逐段接受，未接受的段落保持原样。
    只改作者点名的一章；一次要改多章时改用 propose_chapter_edits 一次批量提交。

    Args:
        new_text: 改写后的完整文本。target=selection 时是替换选中内容的完整新文本；target=chapter 时是该章的完整新文本（含章节标题行）；target=draft 时是全文改写后的完整文本。
        target: auto=有选中内容就改选区，否则改全文；selection=只改选中内容；chapter=只改某一章；draft=改全文。
        chapter: 章节序号，从 0 开始，只在 target=chapter 时使用。先用 list_chapters 确认序号。
        note: 一两句话说明这次改了什么，例如"压缩前两段铺垫，把冲突提前"。
    """
    ctx = current_context()
    draft = ctx.get("draft") or ""
    selection = ctx.get("selection") or ""
    files = ctx.get("files") or {}
    current_path = ctx.get("path") or ""
    target = (target or "auto").strip().lower()
    if target not in ("auto", "selection", "draft", "chapter", "file"):
        return "target 只能是 auto / selection / chapter / draft / file。"
    if target == "auto":
        target = "selection" if selection.strip() else "draft"
    if target == "file":
        target = "draft"

    range_start = range_end = None
    chapter_index = chapter_title = None
    path = current_path
    file_text = None

    if target == "chapter" and files:
        paths = _chapter_file_paths(files)
        if not paths:
            return "工作区里还没有章节文件。"
        try:
            idx = int(chapter)
        except (TypeError, ValueError):
            return "chapter 必须是章节序号，先用 list_chapters 确认。"
        if not 0 <= idx < len(paths):
            return f"章节序号超出范围：共 {len(paths)} 章，序号从 0 开始。"
        path = paths[idx]
        old = files[path]
        range_start, range_end = 0, len(old)
        chapter_index = idx
        chapter_title = path.split("/", 1)[-1].rsplit(".md", 1)[0]
        file_text = old
    elif target == "chapter":
        chapters = chapters_module.list_chapters(draft)
        if not chapters:
            return "编辑器里没有可改的正文，无法提交改动。"
        try:
            idx = int(chapter)
        except (TypeError, ValueError):
            return "chapter 必须是章节序号，先用 list_chapters 确认。"
        if not 0 <= idx < len(chapters):
            return f"章节序号超出范围：共 {len(chapters)} 章，序号从 0 开始。"
        ch = chapters[idx]
        old = draft[ch["start"]:ch["end"]]
        range_start, range_end = ch["start"], ch["end"]
        chapter_index, chapter_title = idx, ch["title"]
    elif target == "selection":
        old = selection
        range_start = ctx.get("selection_start")
        range_end = ctx.get("selection_end")
        if path:
            file_text = draft
    else:
        old = draft
        range_start, range_end = 0, len(draft)
        if path:
            file_text = draft

    if not (old or "").strip():
        return "编辑器里没有可改的正文，无法提交改动。"
    if not (new_text or "").strip():
        return "new_text 为空，未提交改动。"

    edit = build_edit(
        old, new_text, target, note,
        range_start=range_start, range_end=range_end,
        chapter_index=chapter_index, chapter_title=chapter_title,
        path=path, file_text=file_text,
    )
    if edit is None:
        return "提交的文本与原稿完全一致，没有产生改动。"

    if target == "chapter":
        scope = f"第 {chapter_index + 1} 章「{chapter_title}」"
    elif target == "selection":
        scope = "选中内容"
    else:
        scope = f"文件 {path}" if path else "全文"
    result = _queue_edit(ctx, edit, scope)
    if target == "chapter":
        try:
            ch_no = workspace_module.chapter_number(chapter_title or "") or (chapter_index + 1)
            report = story_state.check_chapter_text(new_text, chapter=ch_no)
            if report["status"] != "ok":
                tail = [f"写后体检（第{ch_no}章）：{report['status']}"]
                for issue in report["issues"][:6]:
                    tail.append(f"- [{issue['severity']}] {issue['title']}：{issue['advice']}")
                tail.append("请在回复中提醒作者这些问题；需要时用 story_post_check 复查。")
                result += "\n" + "\n".join(tail)
        except Exception:
            pass
    return result


def propose_chapter_edits(edits_json: str = "", note: str = "") -> str:
    """一次提交一章或多章的定向改稿提案。作者点名一章或多章修改时优先使用本工具（多章只占一次工具调用）。

    只提交作者要求修改的章节；严格按作者指令改，不擅自改动未点名章节、主线、人设或结局。
    提交后必须在同一轮同步更新受影响的 记忆/ 文件。

    Args:
        edits_json: JSON 数组，每项为 {"chapter": 章节序号(从0开始), "new_text": 该章完整新文本(含标题行), "note": 可选说明}；也支持 {"0": "新文本", "2": "新文本"} 映射。
        note: 默认改稿说明；条目自己的 note 优先。
    """
    ctx = current_context()
    raw = (edits_json or "").strip()
    if not raw:
        return "edits_json 不能为空。示例：[{\"chapter\": 1, \"new_text\": \"第2章 标题\\n正文\"}]"
    try:
        data = json.loads(raw)
    except ValueError as exc:
        return (
            f"edits_json 不是合法 JSON：{exc}。"
            "示例：[{\"chapter\": 1, \"new_text\": \"第2章 标题\\n正文\", \"note\": \"按作者要求改结尾\"}]"
        )
    if isinstance(data, dict) and "edits" in data:
        data = data["edits"]
    items: list[Any]
    if isinstance(data, dict):
        items = []
        for key, value in data.items():
            if isinstance(value, dict):
                item = dict(value)
                item.setdefault("chapter", key)
            else:
                item = {"chapter": key, "new_text": value}
            items.append(item)
    elif isinstance(data, list):
        items = data
    else:
        return "edits_json 必须是数组，或 {章节序号: 新文本} 对象。"
    if not items:
        return "edits_json 里没有改稿条目。"
    entries = _chapter_entries(ctx)
    if not entries:
        return "编辑器里还没有可改的正文。"
    results: list[str] = []
    submitted = 0
    seen: set[int] = set()
    for pos, item in enumerate(items, 1):
        if not isinstance(item, dict):
            results.append(f"- 第 {pos} 项无效：必须是对象。")
            continue
        raw_ch = item.get("chapter", item.get("index", item.get("chapter_index")))
        try:
            idx = int(raw_ch)
        except (TypeError, ValueError):
            results.append(f"- 第 {pos} 项无效：chapter 必须是章节序号（从 0 开始）。")
            continue
        if idx in seen:
            results.append(f"- 第 {pos} 项跳过：章节 {idx} 重复提交。")
            continue
        if not 0 <= idx < len(entries):
            results.append(
                f"- 第 {pos} 项跳过：章节序号 {idx} 超出范围（共 {len(entries)} 章，从 0 开始）。"
            )
            continue
        new_text = item.get("new_text")
        if not isinstance(new_text, str) or not new_text.strip():
            results.append(f"- 第 {pos} 项跳过：new_text 不能为空。")
            continue
        item_note = str(item.get("note") or note or "").strip()
        before = len(ctx.get("pending_edits") or [])
        out = propose_edit(new_text, target="chapter", chapter=idx, note=item_note)
        after = len(ctx.get("pending_edits") or [])
        seen.add(idx)
        if after > before:
            submitted += 1
        results.append(f"- [{idx}] {entries[idx]['title']}：{out}")
    header = f"已提交 {submitted}/{len(items)} 章定向改稿。"
    if submitted:
        header += "作者会逐段确认；请确认同一轮已同步更新受影响的 记忆/ 文件（没有变化就明确说「记忆无需更新」）。"
    return header + "\n" + "\n".join(results)


def _chapter_file_paths(files: dict[str, str]) -> list[str]:
    paths = [p for p in files if p.startswith("章节/")]
    def order(path: str) -> tuple[int, int, str]:
        title = path.split("/", 1)[1].rsplit(".md", 1)[0]
        num = workspace_module.chapter_number(title)
        return (1 if num is None else 0, num or 0, title)
    return sorted(paths, key=order)


def _chapter_entries(ctx: dict[str, Any]) -> list[dict[str, str]]:
    files = ctx.get("files") or {}
    if files:
        entries = []
        for path in _chapter_file_paths(files):
            title = path.split("/", 1)[1].rsplit(".md", 1)[0]
            entries.append({"title": title, "path": path, "text": files[path]})
        return entries
    draft = ctx.get("draft") or ""
    return [
        {"title": ch["title"], "path": "", "text": draft[ch["start"]:ch["end"]]}
        for ch in chapters_module.list_chapters(draft)
    ]


def _parse_chapter_indices(spec: str, total: int) -> tuple[list[int], list[str]]:
    raw = str(spec or "").strip()
    if raw.lower() in ("", "all", "*", "全部", "所有"):
        return list(range(total)), []
    indices: list[int] = []
    bad: list[str] = []
    for item in _split_list_spec(raw):
        match = re.fullmatch(r"(\d+)\s*[-~–—]\s*(\d+)", item)
        if match:
            a, b = int(match.group(1)), int(match.group(2))
            if a > b:
                a, b = b, a
            nums = range(a, b + 1)
        elif re.fullmatch(r"\d+", item):
            nums = [int(item)]
        else:
            if item not in bad:
                bad.append(item)
            continue
        for n in nums:
            if 0 <= n < total:
                if n not in indices:
                    indices.append(n)
            elif item not in bad:
                bad.append(item)
    return indices, bad


def _file_proposal(op: str, path: str, old: str, new: str, note: str) -> dict[str, Any]:
    return {
        "id": db.new_id("edit"),
        "op": op,
        "path": path,
        "target": "file",
        "note": note or "",
        "old_text": old,
        "new_text": new,
        "file_text": old,
        "hunks": [],
        "counts": {"replace": 0, "insert": 0, "delete": 0},
    }


def _batch_proposal(changes: list[dict[str, Any]], note: str) -> dict[str, Any]:
    total = sum(int(c.get("count") or 0) for c in changes)
    return {
        "id": db.new_id("edit"),
        "op": "batch",
        "path": "",
        "target": "batch",
        "note": note or "",
        "old_text": "",
        "new_text": "",
        "hunks": [],
        "counts": {"replace": total, "insert": 0, "delete": 0},
        "files": changes,
    }


def _queue_edit(ctx: dict[str, Any], edit: dict[str, Any], scope: str) -> str:
    pending = ctx.setdefault("pending_edits", [])
    if len(pending) >= 16:
        return "本轮已提交多处改动，请先等作者处理完再继续改稿。"
    pending.append(edit)
    op = edit.get("op") or "edit"
    if op == "batch":
        files = edit.get("files") or []
        return (
            f"已提交批量替换（{scope}，影响 {len(files)} 个文件、"
            f"{edit['counts']['replace']} 处），作者确认后写入。"
        )
    if op == "create":
        return f"已提交新建文件（{scope}），作者确认后写入。"
    if op == "delete":
        return f"已提交删除文件（{scope}），作者确认后生效。"
    counts = edit["counts"]
    return (
        f"已提交到编辑器（{scope}，共 {len(edit['hunks'])} 段变化："
        f"改写 {counts['replace']}、新增 {counts['insert']}、删除 {counts['delete']}），"
        "作者会逐段接受或忽略。不要在对话里重复正文，只用两三句话说明改了什么、为什么。"
    )


def list_chapters() -> str:
    """列出当前作品的章节结构：序号、标题、字数、文件路径。改某一章之前先用它确认序号。"""
    ctx = current_context()
    files = ctx.get("files") or {}
    if files:
        paths = _chapter_file_paths(files)
        if not paths:
            return "工作区里还没有章节文件。"
        total = sum(word_count(files[p]) for p in paths)
        lines = [f"共 {len(paths)} 章，总计 {total} 字："]
        for i, path in enumerate(paths):
            title = path.split("/", 1)[1].rsplit(".md", 1)[0]
            lines.append(f"- [{i}] {title}（{word_count(files[path])} 字，{path}）")
        lines.append("")
        lines.append("改某一章用 propose_edit(target='chapter', chapter=序号)；新增/删除章节用 add_chapter / delete_chapter。")
        return "\n".join(lines)

    chapters = chapters_module.list_chapters(ctx.get("draft") or "")
    if not chapters:
        return "编辑器里还没有正文。"
    total = sum(c["word_count"] for c in chapters)
    lines = [f"共 {len(chapters)} 章，总计 {total} 字："]
    for ch in chapters:
        lines.append(f"- [{ch['index']}] {ch['title']}（{ch['word_count']} 字）")
    lines.append("")
    lines.append("改某一章用 propose_edit(target='chapter', chapter=序号)；新增/删除章节用 add_chapter / delete_chapter。")
    return "\n".join(lines)


def read_chapter(index: int = 0, start: int = 0, length: int = 8000) -> str:
    """读取某一章的完整正文（含标题行），改稿或续写前使用。

    需要一次读多章时改用 read_chapters，不要逐章调用。

    Args:
        index: 章节序号，从 0 开始，来自 list_chapters。
        start: 章内起始字符位置，长章翻页时使用。
        length: 本次读取的字符数，1-12000。
    """
    ctx = current_context()
    files = ctx.get("files") or {}
    if files:
        paths = _chapter_file_paths(files)
        if not paths:
            return "工作区里还没有章节文件。"
        try:
            idx = int(index)
        except (TypeError, ValueError):
            return "index 必须是章节序号，先用 list_chapters 确认。"
        if not 0 <= idx < len(paths):
            return f"章节序号超出范围：共 {len(paths)} 章，序号从 0 开始。"
        path = paths[idx]
        block = files[path]
        title = path.split("/", 1)[1].rsplit(".md", 1)[0]
        start = max(0, int(start or 0))
        length = max(1, min(12000, int(length or 8000)))
        chunk = block[start:start + length]
        header = f"【[{idx}] {title}（{path}）】共 {len(block)} 字，本次读取 {start}-{start + len(chunk)} 字。"
        footer = ""
        if start + len(chunk) < len(block):
            footer = f"\n\n…本章还有 {len(block) - start - len(chunk)} 字，继续读取请用 start={start + len(chunk)}。"
        return header + "\n" + chunk + footer

    draft = ctx.get("draft") or ""
    chapters = chapters_module.list_chapters(draft)
    if not chapters:
        return "编辑器里还没有正文。"
    try:
        idx = int(index)
    except (TypeError, ValueError):
        return "index 必须是章节序号，先用 list_chapters 确认。"
    if not 0 <= idx < len(chapters):
        return f"章节序号超出范围：共 {len(chapters)} 章，序号从 0 开始。"
    ch = chapters[idx]
    block = draft[ch["start"]:ch["end"]]
    start = max(0, int(start or 0))
    length = max(1, min(12000, int(length or 8000)))
    chunk = block[start:start + length]
    header = f"【[{idx}] {ch['title']}】共 {len(block)} 字，本次读取 {start}-{start + len(chunk)} 字。"
    footer = ""
    if start + len(chunk) < len(block):
        footer = f"\n\n…本章还有 {len(block) - start - len(chunk)} 字，继续读取请用 start={start + len(chunk)}。"
    return header + "\n" + chunk + footer


def read_chapters(indices: str = "", start: int = 0, length: int = 6000,
                  max_total: int = 24000) -> str:
    """一次读取多章完整正文（含标题行）。需要读 2 章及以上时优先用本工具，不要逐章调用 read_chapter，能显著减少工具调用轮次。

    Args:
        indices: 章节序号，支持 "0-2,5" 或 "0,1,2"；留空或 all 表示读取全部章节。
        start: 每章起始字符位置，长章续读时使用。
        length: 每章最多读取的字符数，1-12000。
        max_total: 本次返回的总字符预算，2000-60000；超出时停止并提示剩余章节。
    """
    ctx = current_context()
    entries = _chapter_entries(ctx)
    if not entries:
        return "编辑器里还没有正文。" if not ctx.get("files") else "工作区里还没有章节文件。"
    total = len(entries)
    idxs, bad = _parse_chapter_indices(indices, total)
    if not idxs:
        hint = f"无效或超出范围的序号：{'、'.join(bad[:6])}。" if bad else ""
        return (
            f"{hint}共 {total} 章，序号从 0 开始，例如 indices=\"0-2,5\"。"
            "先用 list_chapters 确认章节序号。"
        )
    start = max(0, _clip_int(start, 0, 0, 10_000_000))
    length = _clip_int(length, 6000, 1, 12000)
    max_total = _clip_int(max_total, 24000, 2000, 60000)
    blocks: list[str] = []
    used = 0
    remaining: list[int] = []
    partial: list[int] = []
    for pos, idx in enumerate(idxs):
        budget = max_total - used
        if budget <= 0:
            remaining.extend(idxs[pos:])
            break
        entry = entries[idx]
        text = entry["text"]
        take = min(length, budget)
        chunk = text[start:start + take]
        path_part = f"（{entry['path']}）" if entry["path"] else ""
        header = (
            f"【[{idx}] {entry['title']}{path_part}】共 {len(text)} 字，"
            f"本次读取 {start}-{start + len(chunk)} 字。"
        )
        body = chunk if chunk else "（起点超出本章长度或本章为空）"
        footer = ""
        if start + len(chunk) < len(text):
            next_start = start + len(chunk)
            partial.append(idx)
            footer = (
                f"\n\n…本章还有 {len(text) - next_start} 字，继续读取请用 "
                f"read_chapters(indices=\"{idx}\", start={next_start})。"
            )
        block = header + "\n" + body + footer
        blocks.append(block)
        used += len(chunk)
    head = [
        f"批量读取 {len(blocks)}/{len(idxs)} 章（每章最多 {length} 字，本次总预算 {max_total} 字）："
    ]
    if bad:
        head.append(f"已忽略无效或超出范围的序号：{'、'.join(bad[:6])}。")
    tail: list[str] = []
    if remaining:
        tail.append(
            f"还有 {len(remaining)} 章未读取（序号：{_format_index_ranges(remaining)}）。"
            f"继续用 read_chapters(indices=\"{_format_index_ranges(remaining)}\") 分批读取。"
        )
    if partial:
        tail.append("部分章节未读完，按各章末尾提示用 start 继续读取。")
    return "\n".join(head) + "\n\n" + "\n\n---\n\n".join(blocks) + (
        ("\n\n" + "\n".join(tail)) if tail else ""
    )


def add_chapter(title: str, content: str, after: int = -1) -> str:
    """在作品中新增一章，提交为改稿提案，由作者接受后写入。

    Args:
        title: 章节标题行，例如"第9章 夜雨"。要符合本书现有的章节命名习惯。
        content: 本章正文，不含标题行。不要只写一句占位，至少给出这一章的主要场景与冲突。
        after: 追加位置提示。文件按章节名排序，新章总按序号追加，插入中间需要作者手动调整。
    """
    ctx = current_context()
    files = ctx.get("files") or {}
    if files:
        title = (title or "").strip()
        if not title or not (content or "").strip():
            return "title 和 content 都不能为空。"
        if workspace_module.chapter_number(title) is None:
            nums = [
                workspace_module.chapter_number(p.split("/", 1)[1].rsplit(".md", 1)[0])
                for p in _chapter_file_paths(files)
            ]
            nxt = max([n for n in nums if n] or [0]) + 1
            title = f"第{nxt}章 {title}"
        rel = f"章节/{workspace_module.safe_name(title)}.md"
        if rel in files:
            return f"章节文件已存在：{rel}"
        body = f"{title}\n{(content or '').strip()}"
        edit = _file_proposal("create", rel, "", body, f"新增章节：{title}")
        return _queue_edit(ctx, edit, f"新增章节「{title}」")

    draft = ctx.get("draft") or ""
    if not draft.strip():
        return "编辑器里还没有正文，无法新增章节。"
    if not (title or "").strip() or not (content or "").strip():
        return "title 和 content 都不能为空。"
    chapters = chapters_module.list_chapters(draft)
    if after < -1 or after >= len(chapters):
        return f"after 超出范围：共 {len(chapters)} 章，序号从 0 开始，-1 表示末尾。"
    new_text = chapters_module.insert_chapter(draft, title, content, after)
    edit = build_edit(draft, new_text, "draft", f"新增章节：{title.strip()}",
                      range_start=0, range_end=len(draft))
    if edit is None:
        return "没有产生改动。"
    return _queue_edit(ctx, edit, f"新增章节「{title.strip()}」")


def delete_chapter(index: int) -> str:
    """删除一章（整章移除），提交为改稿提案，由作者接受后写入。

    Args:
        index: 要删除的章节序号，从 0 开始，来自 list_chapters。
    """
    ctx = current_context()
    files = ctx.get("files") or {}
    if files:
        paths = _chapter_file_paths(files)
        if len(paths) <= 1:
            return "全书只有一章，不能删除。"
        try:
            idx = int(index)
        except (TypeError, ValueError):
            return "index 必须是章节序号，先用 list_chapters 确认。"
        if not 0 <= idx < len(paths):
            return f"章节序号超出范围：共 {len(paths)} 章，序号从 0 开始。"
        path = paths[idx]
        title = path.split("/", 1)[1].rsplit(".md", 1)[0]
        edit = _file_proposal("delete", path, files[path], "", f"删除章节：{title}")
        return _queue_edit(ctx, edit, f"删除章节「{title}」")

    draft = ctx.get("draft") or ""
    chapters = chapters_module.list_chapters(draft)
    if len(chapters) <= 1:
        return "全书只有一章，不能删除。"
    try:
        idx = int(index)
    except (TypeError, ValueError):
        return "index 必须是章节序号，先用 list_chapters 确认。"
    if not 0 <= idx < len(chapters):
        return f"章节序号超出范围：共 {len(chapters)} 章，序号从 0 开始。"
    new_text = chapters_module.delete_chapter(draft, idx)
    if new_text is None:
        return "全书只有一章，不能删除。"
    title = chapters[idx]["title"]
    edit = build_edit(draft, new_text, "draft", f"删除章节：{title}",
                      range_start=0, range_end=len(draft))
    if edit is None:
        return "没有产生改动。"
    return _queue_edit(ctx, edit, f"删除章节「{title}」")


def list_files() -> str:
    """列出作品工作区的文件：章节 / 构思 / 记忆 / 追踪，并给出每个文件的路径。"""
    files = current_context().get("files") or {}
    if not files:
        return "当前作品没有文件工作区（只有「我的作品」有）。"
    groups: dict[str, list[str]] = {}
    for path in files:
        folder, name = path.split("/", 1)
        groups.setdefault(folder, []).append(name)
    lines = []
    for folder in ("章节", "构思", "记忆", "追踪"):
        names = groups.get(folder, [])
        lines.append(f"{folder}/（{len(names)} 个文件）")
        for name in sorted(names):
            lines.append(f"- {folder}/{name}")
    return "\n".join(lines)


def read_file(path: str, start: int = 0, length: int = 8000) -> str:
    """读取工作区里的一个文件（章节 / 构思 / 记忆），长文件可分页。

    需要一次读多个文件或整个目录时改用 read_files，不要逐个调用。

    Args:
        path: 相对路径，例如"章节/第3章 夜雨.md"、"记忆/人设状态.md"。
        start: 起始字符位置。
        length: 本次读取的字符数，1-20000。
    """
    try:
        rel = workspace_module.safe_rel(path)
    except ValueError as exc:
        return str(exc)
    files = current_context().get("files") or {}
    if rel not in files:
        return f"没有这个文件：{rel}。先用 list_files 查看。"
    text = files[rel]
    start = max(0, int(start or 0))
    length = max(1, min(20000, int(length or 8000)))
    chunk = text[start:start + length]
    header = f"【{rel}】共 {len(text)} 字，本次读取 {start}-{start + len(chunk)} 字。"
    footer = ""
    if start + len(chunk) < len(text):
        footer = f"\n\n…还有 {len(text) - start - len(chunk)} 字，继续读取请用 start={start + len(chunk)}。"
    return header + "\n" + chunk + footer


def read_files(paths: str = "", start: int = 0, length: int = 6000,
               max_total: int = 30000) -> str:
    """一次读取多个工作区文件，或一次读取整个目录（如 构思/、记忆/）。需要读 2 个及以上文件时优先用本工具，不要逐个调用 read_file。

    Args:
        paths: 文件路径或目录名，多个用逗号或换行分隔，例如 "构思/作品大纲.md,记忆/人设状态.md" 或 "构思,记忆"。目录会自动展开其中的 md 文件。
        start: 每个文件的起始字符位置，长文件续读时使用。
        length: 每个文件最多读取的字符数，1-20000。
        max_total: 本次返回的总字符预算，2000-60000；超出时停止并提示剩余文件。
    """
    files = current_context().get("files") or {}
    if not files:
        return "当前作品没有文件工作区（只有「我的作品」有）。"
    tokens = _split_list_spec(paths)
    if not tokens:
        return "paths 不能为空。可传文件路径或目录名，例如 \"构思,记忆/人设状态.md\"。"
    resolved: list[str] = []
    seen: set[str] = set()
    missing: list[str] = []
    for token in tokens:
        folder = token.strip("/") + "/"
        children = [p for p in files if p.startswith(folder)]
        if children:
            ordered = _chapter_file_paths(files) if token.strip("/") == "章节" else sorted(children)
            for path in ordered:
                if path not in seen:
                    seen.add(path)
                    resolved.append(path)
            continue
        try:
            rel = workspace_module.safe_rel(token)
        except ValueError as exc:
            missing.append(f"{token}（{exc}）")
            continue
        if rel in files:
            if rel not in seen:
                seen.add(rel)
                resolved.append(rel)
        else:
            missing.append(token)
    if not resolved:
        return (
            f"没有找到这些文件：{'、'.join(missing[:8])}。"
            "先用 list_files 查看可用路径。"
        )
    start = max(0, _clip_int(start, 0, 0, 10_000_000))
    length = _clip_int(length, 6000, 1, 20000)
    max_total = _clip_int(max_total, 30000, 2000, 60000)
    blocks: list[str] = []
    used = 0
    remaining: list[str] = []
    for pos, rel in enumerate(resolved):
        budget = max_total - used
        if budget <= 0:
            remaining.extend(resolved[pos:])
            break
        text = files[rel]
        take = min(length, budget)
        chunk = text[start:start + take]
        header = f"【{rel}】共 {len(text)} 字，本次读取 {start}-{start + len(chunk)} 字。"
        body = chunk if chunk else "（起点超出文件长度或文件为空）"
        footer = ""
        if start + len(chunk) < len(text):
            next_start = start + len(chunk)
            footer = (
                f"\n\n…还有 {len(text) - next_start} 字，继续读取请用 "
                f"read_files(paths=\"{rel}\", start={next_start})。"
            )
        blocks.append(header + "\n" + body + footer)
        used += len(chunk)
    lines = [f"批量读取 {len(blocks)}/{len(resolved)} 个文件（每个最多 {length} 字，本次总预算 {max_total} 字）："]
    if missing:
        lines.append(f"未找到：{'、'.join(missing[:8])}。")
    lines.append("")
    lines.append("\n\n---\n\n".join(blocks))
    if remaining:
        quoted = ",".join(remaining[:20])
        more = f" 等 {len(remaining)} 个" if len(remaining) > 20 else ""
        lines.append(
            f"\n还有 {len(remaining)} 个文件未读取（{quoted}{more}）。"
            f"继续用 read_files(paths=\"{quoted}\")，或调大 max_total。"
        )
    return "\n".join(lines)


def write_file(path: str, content: str, note: str = "") -> str:
    """提交整份文件改写，以逐段差异交给作者确认。用于章节、构思、规则、记忆文件。

    Args:
        path: 文件相对路径，例如"记忆/人设状态.md"。
        content: 该文件的完整新内容（不要省略未改动的部分）。
        note: 一句话说明这次改了什么。
    """
    try:
        rel = workspace_module.safe_rel(path)
    except ValueError as exc:
        return str(exc)
    files = current_context().get("files") or {}
    if rel not in files:
        return f"没有这个文件：{rel}。新建文件用 create_file。"
    old = files[rel]
    edit = build_edit(old, content, "file", note,
                      range_start=0, range_end=len(old), path=rel, file_text=old)
    if edit is None:
        return "提交内容与原文件一致，没有产生改动。"
    return _queue_edit(current_context(), edit, f"文件 {rel}")


def create_file(path: str, content: str = "", note: str = "") -> str:
    """在工作区新建一个 md 文件（章节/构思/记忆），由作者接受后写入。

    Args:
        path: 相对路径，例如"记忆/新角色.md"或"章节/第10章 归来.md"。
        content: 文件初始内容。
        note: 一句话说明为什么建这个文件。
    """
    try:
        rel = workspace_module.safe_rel(path)
    except ValueError as exc:
        return str(exc)
    files = current_context().get("files") or {}
    if rel in files:
        return f"文件已存在：{rel}"
    edit = _file_proposal("create", rel, "", content or "", note or f"新建文件：{rel}")
    return _queue_edit(current_context(), edit, f"新建 {rel}")


def delete_file(path: str, note: str = "") -> str:
    """删除工作区里的一个文件（整份移除），由作者接受后删除。

    Args:
        path: 文件相对路径。
        note: 一句话说明为什么删除。
    """
    try:
        rel = workspace_module.safe_rel(path)
    except ValueError as exc:
        return str(exc)
    files = current_context().get("files") or {}
    if rel not in files:
        return f"没有这个文件：{rel}"
    edit = _file_proposal("delete", rel, files[rel], "", note or f"删除文件：{rel}")
    return _queue_edit(current_context(), edit, f"删除 {rel}")


def _filled(text: str) -> bool:
    return memory_index.is_filled(text)


def workspace_status() -> str:
    """检查 构思/ 与 记忆/ 哪些文件还是空模板，决定要不要先做设定采集。"""
    files = current_context().get("files") or {}
    if not files:
        return "当前作品没有文件工作区（只有「我的作品」有）。"
    rows: list[str] = []
    empty: list[str] = []
    for folder in ("构思", "记忆"):
        for path in sorted(p for p in files if p.startswith(folder + "/")):
            ok = _filled(files[path])
            rows.append(f"- {path}：{'已填写' if ok else '空/模板'}")
            if not ok:
                empty.append(path)
    head = (f"还有 {len(empty)} 个文件是空/模板。" if empty
            else "构思和记忆都已有内容。")
    tail = ("\n按「设定采集」一次问一两个问题，确认后用 write_file 写回；不要自己编设定。"
            if empty else "")
    return head + "\n" + "\n".join(rows) + tail


def recall(query: str, limit: int = 8) -> str:
    """在构思与记忆中按相关性检索，返回最相关的事实与出处。

    上下文里的设定是筛选过的节选；需要某个角色、道具、事件或伏笔的更多细节时
    调用本工具，不要要求整份读取记忆文件。

    Args:
        query: 角色名、道具名、事件或伏笔关键词。
        limit: 返回条数，1-20。
    """
    files = current_context().get("files") or {}
    if not files:
        return "当前作品没有文件工作区。"
    rows = memory_index.recall(files, query, max(1, min(20, limit)))
    if not rows:
        return f"构思和记忆里没有找到「{query}」。"
    lines = [f"与「{query}」相关的设定（按相关性排序）："]
    for i, row in enumerate(rows, 1):
        chapter = f"（第{row['chapter']}章）" if row.get("chapter") else ""
        lines.append(f"{i}. [{row['file']}]{chapter} {row['text']}")
    return "\n".join(lines)


def list_skills() -> str:
    """列出 skills/ 下的技能及描述。优化或合并技能前先调用。"""
    if not SKILLS_DIR.exists():
        return "没有 skills 目录。"
    rows = skills_store.list_skills(root=SKILLS_DIR)
    lines = [
        f"- {row['name']}（{row['title'] or row['name']}）：{row['description'] or '（无描述）'}"
        for row in rows
    ]
    return "\n".join(lines) or "skills/ 下还没有技能。"


def read_skill(name: str) -> str:
    """读取一个技能的完整 SKILL.md。

    Args:
        name: 技能目录名，例如「技能优化」「文风与台词」。
    """
    try:
        return skills_store.get_skill(name, root=SKILLS_DIR)["content"]
    except (ValueError, FileNotFoundError) as exc:
        return str(exc)


def list_skill_resources(name: str) -> str:
    """列出一个技能目录里的参考资源文件（题材包、模板等）。

    Args:
        name: 技能目录名，例如「写作工程」。
    """
    try:
        rows = skills_store.list_skill_resources(name, root=SKILLS_DIR)
    except (ValueError, FileNotFoundError) as exc:
        return str(exc)
    if not rows:
        return f"技能「{name}」没有额外参考资源。"
    return f"技能「{name}」的参考资源：\n" + "\n".join(f"- {r}" for r in rows)


def read_skill_resource(name: str, path: str) -> str:
    """读取技能目录里的参考资源（例如题材包、角色提示词、模板）。

    先用 list_skill_resources 查看路径，再用本工具按需读取；不要整包全读。

    Args:
        name: 技能目录名，例如「写作工程」。
        path: 技能目录内的相对路径，例如 references/题材包索引.md。
    """
    try:
        return skills_store.read_skill_resource(name, path, root=SKILLS_DIR)
    except (ValueError, FileNotFoundError) as exc:
        return str(exc)


def write_skill(name: str, content: str) -> str:
    """覆盖一个技能的 SKILL.md，旧版自动备份为 SKILL.md.bak。用于「技能优化」。

    Args:
        name: 已存在的技能目录名。
        content: 完整的 SKILL.md 内容，必须以 frontmatter（---）开头。
    """
    try:
        skills_store.update_skill(name, content, root=SKILLS_DIR)
    except (ValueError, FileNotFoundError) as exc:
        return str(exc)
    return f"已更新 skills/{name}/SKILL.md（旧版备份为 SKILL.md.bak）。"


def create_skill(name: str, content: str) -> str:
    """新增一个技能：在 skills/<name>/SKILL.md 创建文档（已存在会报错，不覆盖）。

    Args:
        name: 新的技能目录名，例如「人物塑造」。只允许目录名，不能带路径。
        content: 完整的 SKILL.md 内容；有 frontmatter（---）最好，缺少时会自动补 name/description。
    """
    try:
        skill = skills_store.create_skill(name, content, root=SKILLS_DIR)
    except (ValueError, FileExistsError) as exc:
        return str(exc)
    return f"已创建 skills/{skill['name']}/SKILL.md。"


def import_skill(content: str, name: str = "") -> str:
    """从外部粘贴的文档导入一个技能：自动整理 frontmatter，写入 skills/<name>/SKILL.md。

    用户把别处的 SKILL.md、提示词手册或方法论贴进来让你导入时使用。
    如果目标技能已存在，会返回错误；此时先 read_skill 对比，再用 write_skill 合并/覆盖。

    Args:
        content: 要导入的完整技能文档（Markdown 或带 frontmatter 的 SKILL.md）。
        name: 可选；目标技能目录名。留空时取 frontmatter 的 name 或第一个标题。
    """
    try:
        skill = skills_store.import_skill(content, name, root=SKILLS_DIR)
    except (ValueError, FileExistsError) as exc:
        return str(exc)
    return f"已导入技能「{skill['name']}」到 skills/{skill['name']}/SKILL.md。"


def delete_skill(name: str) -> str:
    """删除一个技能：把 skills/<name> 移入 skills/.trash 备份，之后可用 list_skills 确认。

    只有用户明确要求删除某个技能时才调用。

    Args:
        name: 要删除的技能目录名。
    """
    try:
        res = skills_store.delete_skill(name, root=SKILLS_DIR)
    except (ValueError, FileNotFoundError) as exc:
        return str(exc)
    return f"已删除技能「{res['name']}」，备份在 {res['archived']}。"


def list_roles(include_disabled: bool = False) -> str:
    """列出专职角色（职责摘要、阶段与主要工具）。切换角色前先用 read_role 读完整职责。

    Args:
        include_disabled: 是否包含已停用角色；通常留 False。
    """
    try:
        rows = agent_assets.list_assets(agent_assets.ROLE_FOLDER)
    except Exception as exc:  # noqa: BLE001
        return f"读取角色失败：{exc}"
    if not include_disabled:
        rows = [r for r in rows if r.get("enabled", True)]
    if not rows:
        return "当前没有启用的专职角色（可在后台管理界面新建/启用）。"
    lines = ["专职角色："]
    for r in rows:
        flag = "" if r.get("enabled", True) else "（已停用）"
        lines.append(
            f"- {r['name']}（{r.get('stage') or '通用'}）{flag}：{r.get('description') or ''}"
        )
        if r.get("tools"):
            lines.append(f"  主要工具：{'、'.join(r['tools'])}")
        if r.get("skills"):
            lines.append(f"  参考技能：{'、'.join(r['skills'])}")
    return "\n".join(lines)


def read_role(name: str) -> str:
    """读取一个专职角色的完整职责、工作方法、输入输出与边界。

    Args:
        name: 角色名，例如「审稿编辑」「正文写手」。
    """
    try:
        role = agent_assets.get_asset(agent_assets.ROLE_FOLDER, name)
    except (ValueError, FileNotFoundError) as exc:
        return str(exc)
    flag = "" if role.get("enabled", True) else "\n（注意：该角色当前已停用）"
    return f"{role['content'].strip()}{flag}"


def list_tool_defs(include_disabled: bool = False) -> str:
    """列出工具定义（内置执行器与自定义流程工具），可查看类别、启用状态与职责映射。

    Args:
        include_disabled: 是否包含已停用/已删除的工具定义；后台管理时用 True。
    """
    try:
        configs = agent_assets.tool_configs()
    except Exception as exc:  # noqa: BLE001
        return f"读取工具定义失败：{exc}"
    lines: list[str] = []
    for name in sorted(configs):
        c = configs[name]
        if c.get("deleted"):
            if include_disabled:
                lines.append(f"- {name}（已删除/停用）")
            continue
        if not c.get("enabled") and not include_disabled:
            continue
        flag = "" if c.get("enabled") else "（已停用）"
        kind = "内置" if c.get("kind") == "builtin" else "自定义流程"
        lines.append(
            f"- {name}｜{c.get('title') or name}｜{kind}｜{c.get('category') or '通用'}"
            f"{flag}：{c.get('description') or ''}"
        )
    return "工具定义：\n" + ("\n".join(lines) if lines else "- 暂无")

def read_tool_def(name: str) -> str:
    """读取一个工具的完整说明与边界；自定义流程工具执行前必须先读本文。

    Args:
        name: 工具名，例如「story_pre_write」或自定义流程工具名。
    """
    try:
        cfg = agent_assets.tool_config(name)
    except Exception as exc:  # noqa: BLE001
        return f"读取工具定义失败：{exc}"
    if not cfg or cfg.get("deleted"):
        return f"没有这个工具定义：{name}"
    flag = "" if cfg.get("enabled") else "\n（注意：该工具当前已停用）"
    roles = "、".join(cfg.get("roles") or []) or "—"
    return (
        f"【{cfg.get('title') or name}（{name}）】\n"
        f"类型：{'内置执行器' if cfg.get('kind') == 'builtin' else '自定义流程（提示词模板，用现有内置工具执行）'}\n"
        f"类别：{cfg.get('category') or '通用'}｜启用：{'是' if cfg.get('enabled') else '否'}｜适用角色：{roles}\n"
        f"说明：{cfg.get('description') or ''}\n\n"
        f"{cfg.get('body') or '（无补充说明）'}{flag}"
    )


def write_role(name: str, content: str) -> str:
    """更新已有角色的 Markdown 配置（旧版自动备份为 .bak）。仅后台资产助手使用。

    Args:
        name: 已存在的角色名。
        content: 完整角色文档，frontmatter 包含 name/title/description/stage/order/enabled/tools/skills。
    """
    try:
        row = agent_assets.update_asset(agent_assets.ROLE_FOLDER, name, content)
    except (ValueError, FileNotFoundError) as exc:
        return str(exc)
    return f"已更新角色「{row['name']}」（旧版备份为 {row['path']}.bak）。"


def create_role(name: str, content: str) -> str:
    """新建一个专职角色。仅后台资产助手使用。

    Args:
        name: 新的角色名，不能带路径。
        content: 完整角色文档；缺少 frontmatter 时会自动补全基本字段。
    """
    try:
        row = agent_assets.create_asset(agent_assets.ROLE_FOLDER, name, content)
    except (ValueError, FileExistsError) as exc:
        return str(exc)
    return f"已创建角色「{row['name']}」：{row['path']}"


def delete_role(name: str) -> str:
    """删除一个专职角色，移入 .trash 备份。只有用户明确要求删除时才调用。

    Args:
        name: 要删除的角色名。
    """
    try:
        res = agent_assets.delete_asset(agent_assets.ROLE_FOLDER, name)
    except (ValueError, FileNotFoundError) as exc:
        return str(exc)
    return f"已删除角色「{res['name']}」，备份在 {res['archived']}。"


def write_tool_def(name: str, content: str) -> str:
    """更新已有工具定义（旧版自动备份）。内置工具可改说明/启用/适用角色；自定义流程工具可改流程正文。

    Args:
        name: 已存在的工具名。
        content: 完整工具卡片 Markdown（frontmatter + 说明/流程）。
    """
    try:
        row = agent_assets.update_asset(agent_assets.TOOL_FOLDER, name, content)
    except (ValueError, FileNotFoundError) as exc:
        return str(exc)
    return f"已更新工具定义「{row['name']}」（旧版备份为 {row['path']}.bak）。"


def create_tool_def(name: str, content: str) -> str:
    """新建一个自定义流程工具（提示词模板，由现有内置工具执行，不运行任意代码）。仅后台资产助手使用。

    Args:
        name: 新的工具名（英文 snake_case 更清晰，不能与现有工具重名）。
        content: 完整工具卡片 Markdown；frontmatter 可写 title/description/category/roles，正文写可执行流程与输出格式。
    """
    try:
        row = agent_assets.create_asset(agent_assets.TOOL_FOLDER, name, content)
    except (ValueError, FileExistsError) as exc:
        return str(exc)
    return f"已创建工具定义「{row['name']}」：{row['path']}"


def delete_tool_def(name: str) -> str:
    """删除一个工具定义；内置工具会被停用并移入 .trash 备份。只有用户明确要求时才调用。

    Args:
        name: 要删除的工具名。
    """
    try:
        res = agent_assets.delete_asset(agent_assets.TOOL_FOLDER, name)
    except (ValueError, FileNotFoundError) as exc:
        return str(exc)
    return f"已删除工具定义「{res['name']}」，备份在 {res['archived']}。"


def editor_review(target: str = "auto", chapter: int = 0, text: str = "", focus: str = "") -> str:
    """审稿编辑规则体检：对中间稿（大纲/细纲/人设/开篇方案）或最终章节生成审稿底稿。

    返回规则证据、问题清单和人工审稿清单；审稿编辑需要结合内容再给专业判断，不要只复述结果。
    默认只出意见不改稿；作者明确要求修改时再用 propose_edit。

    Args:
        target: auto=当前打开文件（无则最新章节）；chapter=按章节号/最新章；outline=构思细纲；selection=选中内容。
        chapter: 章节号（从 1 开始）；0 表示当前/最新。
        text: 可选，直接审阅给定文字（中间稿或章节）。
        focus: 可选，审稿重点，例如「前三章留存」「签约推审」「细纲可执行性」。
    """
    ctx = current_context()
    resolved = review_module.resolve_review_input(
        ctx, target=target, chapter=chapter, text=text
    )
    if not resolved.get("ok"):
        return resolved.get("error") or "没有可审阅的内容。"
    report = review_module.review_text(
        resolved["text"],
        chapter=int(resolved.get("chapter") or 0),
        focus=focus,
        rules=str(ctx.get("rules") or ""),
        kind=resolved.get("kind") or "auto",
    )
    report["scope"] = resolved.get("scope") or report.get("scope") or ""
    return review_module.format_review(report, guidance=True)


def match_story_cards(query: str, limit: int = 4) -> str:
    """核心创作流程第一步：先匹配故事卡。

    规划卷纲/大纲、设计多章剧情、开书、卡文找剧情骨架时，先调用本工具匹配故事卡；
    命中后用 read_beat 读完整故事卡（10+ 剧情点与原文引用），按「故事卡改编」保留
    起承转合/情绪节拍/明暗双线/因果链，换掉人物、世界观和具体事件，改编成本书剧情；
    改编方案确定后，再用 search_beats(kind="trope") 匹配桥段卡细化单章爽点。
    适用性：故事卡=卷/多章/主线/开书/卡文；桥段卡=单章/单场景爽点；人设卡=人物设计。

    Args:
        query: 这本书想写的故事/桥段/冲突描述，例如"被退婚当天觉醒鉴宝系统""女主被家族赶出后三年归来"。
        limit: 返回条数，1-8。
    """
    query = (query or "").strip()
    if not query:
        return "query 不能为空：请先用一句话描述想写的故事或剧情。"
    ctx = current_context()
    scope = ctx.get("kb_novel_ids") or None
    limit = max(1, min(8, int(limit or 4)))
    result = retrieve.search(
        query, kind="story", precision=3, limit=limit, novel_ids=scope
    )
    if not result["results"]:
        result = retrieve.search(
            query, kind="story", precision=2, limit=limit, novel_ids=scope
        )
    if not result["results"]:
        result = retrieve.search(
            "", kind="story", precision=1, limit=min(3, limit), novel_ids=scope
        )
    ctx["last_refs"] = [
        {
            "id": b["id"],
            "title": b["title"],
            "type_name": b["type_name"],
            "kind": b.get("kind", "story"),
            "kind_name": b.get("kind_name", ""),
            "novel_title": b.get("novel_title", ""),
        }
        for b in result["results"]
    ]
    if not result["results"]:
        return (
            "故事卡未命中。\n"
            "可以换更贴近剧情的说法再匹配一次；仍未命中时，直接按「大纲规划」用本书设定搭主线/卷纲，"
            "再用 search_beats(kind=\"trope\") 参考单章爽点。不要用桥段卡硬拼长篇。"
        )
    header = (
        f"故事卡命中 {len(result['results'])} 条（{result['label']}）。\n"
        "下一步：先用 read_beat 读完整故事卡（10+ 剧情点、原文引用、明暗线）；"
        "再按「故事卡改编」把骨架改成本书剧情：保留起承转合、情绪节拍、因果链与明暗双线，"
        "换掉人物、世界观、具体事件和冲突载体；改编方向确定后，再用 search_beats(kind=\"trope\") "
        "匹配桥段卡，细化单章/场景的爽点与钩子。"
    )
    return header + "\n" + retrieve.format_cards(result["results"])


def update_story_card(beat_id: str, changes_json: str) -> str:
    """编辑一张故事卡：修改标题、故事梗概、目标、结局、剧情点、明暗线、影响、原文引用、标签或强度。

    用户要求改某张故事卡时使用。改后至少保留 10 个剧情点；先用 read_beat 读当前完整内容，
    只提交要改的字段（changes_json 是 JSON 对象）；改完告诉用户改了哪些地方。

    Args:
        beat_id: 故事卡 id，来自 search_beats / match_story_cards / read_beat。
        changes_json: JSON 字符串，可包含：title、summary、goal、outcome、steps
            （列表，每项含 phase/title/description/substeps）、lines（bright/dark）、
            impact（characters/plot/world）、quotes（列表，每项含 chapter/text）、
            tags、intensity、quality。
    """
    import json as _json

    raw = (changes_json or "").strip()
    if not raw:
        return "changes_json 不能为空。"
    try:
        data = _json.loads(raw)
    except ValueError as exc:
        return f"changes_json 不是合法 JSON：{exc}"
    if not isinstance(data, dict):
        return "changes_json 必须是一个 JSON 对象。"
    try:
        card = cards_module.update_story_card_sync(beat_id, data)[0]
    except (ValueError, FileNotFoundError) as exc:
        return str(exc)
    steps = (card.get("payload") or {}).get("steps") or []
    return (
        f"已更新故事卡「{card.get('title')}」（{len(steps)} 个剧情点，"
        f"质量 {card.get('quality')}）。改动已生效，可用 read_beat 复查。"
    )


def web_search(query: str, limit: int = 5) -> str:
    """联网搜索时效性信息：平台规则、榜单、新闻、新词、可查证的事实。

    只用于需要实时信息的场景，不要用它查剧情、设定或人物关系（那些用 search_book）。
    返回结果必须带链接；没有配置搜索服务时要明确告诉作者信息可能过时。

    Args:
        query: 搜索词，尽量具体。
        limit: 返回条数，1-8。
    """
    from . import websearch

    settings = websearch.resolve_search()
    if not settings.enabled:
        return (
            "没有配置联网搜索服务。配置 NOVELBUDDY_SEARCH_PROVIDER"
            "（tavily / bocha / serper）和 NOVELBUDDY_SEARCH_API_KEY 后可用；"
            "在此之前请明确告诉作者这条信息可能过时。"
        )
    try:
        results = websearch.search(query, max(1, min(8, limit)))
    except Exception as exc:  # noqa: BLE001 - surface any provider failure
        return f"联网搜索失败：{exc}"
    if not results:
        return f"没有搜到「{query}」的结果。"
    lines = [f"联网搜索「{query}」命中 {len(results)} 条（引用时必须给出链接）："]
    for i, item in enumerate(results, 1):
        date = f"（{item['date']}）" if item.get("date") else ""
        lines.append(
            f"{i}. {item['title']}{date}\n   {item['url']}\n   {item['snippet']}"
        )
    return "\n".join(lines)


def search_book(query: str, limit: int = 20) -> str:
    """在本书正文中全文检索，返回命中的章节、片段和字符位置。

    用户问“这个角色上次出场在哪章”“这个伏笔埋在哪里”时调用，不要凭印象回答。

    Args:
        query: 要找的文字，例如人名、物品名、台词片段。
        limit: 最多返回多少条，1-50。
    """
    from . import search as search_module

    ctx = current_context()
    limit = max(1, min(50, limit))
    files = ctx.get("files") or {}
    if files:
        rows = [
            (p, p.split("/", 1)[1].rsplit(".md", 1)[0], files[p])
            for p in _chapter_file_paths(files)
        ]
        results = search_module.search_files(rows, query, limit)
        if not results:
            return f"全书没有找到「{query}」。"
        lines = [f"全书命中 {len(results)} 处："]
        for i, r in enumerate(results, 1):
            lines.append(
                f"{i}. 【{r['chapter_title']}】…{r['snippet']}…"
                f"（{r['path']} 位置 {r['position']}）"
            )
        return "\n".join(lines)

    results = search_module.search_text(ctx.get("draft") or "", query, limit)
    if not results:
        return f"全书没有找到「{query}」。"
    lines = [f"全书命中 {len(results)} 处："]
    for i, r in enumerate(results, 1):
        lines.append(
            f"{i}. 【{r['chapter_title']}】…{r['snippet']}…（字符位置 {r['position']}）"
        )
    return "\n".join(lines)


def consistency_check() -> str:
    """检查全书的一致性隐患：章节序号、标题格式、标点混用、超长段落、本书禁用词。

    交付或改稿前调用一次，把问题清单给作者；不要替代真正的阅读判断。
    """
    from . import lint as lint_module

    ctx = current_context()
    files = ctx.get("files") or {}
    if files:
        joined = "\n\n".join(files[p].strip("\n") for p in _chapter_file_paths(files))
        issues = lint_module.lint_text(joined, ctx.get("rules") or "")
    else:
        issues = lint_module.lint_text(ctx.get("draft") or "", ctx.get("rules") or "")
    if not issues:
        return "没有发现机械性一致性问题。"
    lines = [f"发现 {len(issues)} 个问题："]
    for i, it in enumerate(issues, 1):
        lines.append(f"{i}. [{it['level']}] {it['title']}（{it['chapter']}）建议：{it['advice']}")
    return "\n".join(lines)


def _story_guard_label(status: str) -> str:
    return {"ok": "通过", "warn": "有提醒", "block": "阻断"}.get(status, status or "未知")


def story_pre_write(chapter: int = 0) -> str:
    """写作工程写前检查：章节细纲是否齐全、追踪是否异常、上一章是否入账、伏笔是否到期、角色快照是否完整。

    写新章、续写、补细纲或大改章节前必须调用；若返回「阻断」，不要动笔，先告诉作者缺什么并补齐。

    Args:
        chapter: 目标章节号（从 1 开始）。留 0 表示自动：当前打开的是章节文件就用它，否则取下一章。
    """
    ctx = current_context()
    novel_id = str(ctx.get("novel_id") or "")
    if not novel_id:
        return "当前对话没有关联作品，无法做写前检查（先在左侧选择一部「我的作品」）。"
    target = int(chapter or 0)
    if target <= 0:
        path = str(ctx.get("path") or "")
        if path.startswith("章节/"):
            title = path.split("/", 1)[1].rsplit(".md", 1)[0]
            target = workspace_module.chapter_number(title) or 0
    try:
        report = story_state.pre_write_check(
            novel_id, chapter=target or None, files=ctx.get("files") or None
        )
    except Exception as exc:  # noqa: BLE001
        return f"写前检查失败：{exc}"
    lines = [
        f"写前检查：目标第{report['chapter']}章 · {_story_guard_label(report['status'])}"
    ]
    if report["blocking"]:
        lines.append("阻断项（先解决，不要开始写正文）：")
        lines.extend(f"- {x}" for x in report["blocking"])
    if report["warnings"]:
        lines.append("提醒：")
        lines.extend(f"- {x}" for x in report["warnings"])
    if report["suggestions"]:
        lines.append("建议：")
        lines.extend(f"- {x}" for x in report["suggestions"])
    if report.get("outline_coverage"):
        lines.append(
            "已有细纲章节："
            + "、".join(str(n) for n in report["outline_coverage"])
        )
    lines.append("")
    lines.append("续写状态卡（追踪/上下文.md）：")
    lines.append(report.get("status_card") or "（尚无追踪状态）")
    return "\n".join(lines)


def story_post_check(chapter: int = 0, text: str = "") -> str:
    """写作工程写后体检：扫描半截断章、引号不配对、大纲词漏入正文、提示语/AI 腔、段落过于工整等。

    写完或改完一章后调用；有阻断项先修正再交付。传 text 可检查任意稿件；不传则读取指定章节或最新一章。

    Args:
        chapter: 章节号（从 1 开始）；0 表示最新一章（给定 text 时可忽略）。
        text: 可选，要检查的章节正文；留空时从工作区读取。
    """
    ctx = current_context()
    novel_id = str(ctx.get("novel_id") or "")
    ch = int(chapter or 0)
    if novel_id:
        try:
            report = story_state.post_write_check(
                novel_id, chapter=ch or None,
                text=text or None, files=ctx.get("files") or None,
            )
        except Exception as exc:  # noqa: BLE001
            return f"写后体检失败：{exc}"
    else:
        if not (text or ctx.get("draft")):
            return "当前没有可检查的章节正文或关联作品。"
        report = story_state.check_chapter_text(text or ctx.get("draft") or "", chapter=ch)
    lines = [
        f"写后体检：第{report.get('chapter') or ch or '?'}章 · "
        f"{_story_guard_label(report['status'])}"
    ]
    if not report["issues"]:
        lines.append("没有发现半截断章、大纲词漏入或明显 AI 腔问题。")
    for issue in report["issues"][:12]:
        severity = "阻断" if issue["severity"] == "block" else "提醒"
        snippet = f"（{issue['snippet']}）" if issue.get("snippet") else ""
        lines.append(
            f"- [{severity}] {issue['title']}：{issue['advice']}{snippet}"
        )
    stats = report.get("stats") or {}
    if stats:
        lines.append(
            f"统计：{stats.get('chars', 0)} 字，{stats.get('paragraphs', 0)} 段，"
            f"对话占比 {stats.get('dialogue_ratio', 0)}。"
        )
    return "\n".join(lines)


def update_story_tracking(chapter: int, summary: str, changes_json: str = "") -> str:
    """提交一章的追踪事务：更新 追踪/追踪状态.json 并自动生成上下文/伏笔/角色状态/作者真相/读者已知。

    写完或改完一章后调用；不要手改 追踪/上下文.md 等自动生成的派生文件。
    changes_json 是可选 JSON 对象，支持字段：
    result（一句话结果）、character_changes、foreshadow_changes、timeline_events、
    constraints、retired_constraints、next_chapter_commitments、context（position/long_term_constraints/
    active_character_names/continuity_risks）、character_snapshots。
    伏笔变更格式：{"action":"upsert","id":"F001","summary":"...","planted_chapter":1,
    "planned_resolution_chapter":5,"status":"已埋","importance":"中"}。
    时间线变更格式：{"action":"upsert","id":"E001","chapter":1,"story_time":"...",
    "objective_fact":"...","reader_knowledge":"...","reveal_status":"未揭示|部分揭示|已揭示",
    "reveal_chapter":null,"characters":["角色名"]}。

    Args:
        chapter: 章节号（从 1 开始）。
        summary: 本章 300-500 字摘要，写清发生了什么、留下什么后果、谁还不知道/误会什么。
        changes_json: 可选的 JSON 字符串，省略表示只更新章节摘要。
    """
    import json as _json

    ctx = current_context()
    novel_id = str(ctx.get("novel_id") or "")
    if not novel_id:
        return "当前对话没有关联作品，无法更新追踪。先选择一部「我的作品」。"
    changes: dict[str, Any] = {}
    if (changes_json or "").strip():
        try:
            parsed = _json.loads(changes_json)
        except ValueError as exc:
            return f"changes_json 不是合法 JSON：{exc}"
        if not isinstance(parsed, dict):
            return "changes_json 必须是一个 JSON 对象。"
        changes = parsed
    try:
        res = story_state.update_tracking(novel_id, int(chapter), summary, changes)
    except (ValueError, TypeError) as exc:
        return f"更新追踪失败：{exc}"
    try:
        snap = workspace_module.snapshot(novel_id)
        files = ctx.setdefault("files", {})
        for path in [p for p in files if p.startswith("追踪/")]:
            files.pop(path, None)
        for path, text in snap.items():
            if path.startswith("追踪/"):
                files[path] = text
    except Exception:
        pass
    lines = [
        f"已更新追踪：第{res['chapter']}章（last_chapter={res['last_chapter']}）",
        f"写入 {res['tracking_path']}，并刷新：{'、'.join(res['derived_files'])}",
    ]
    open_f = res.get("active_foreshadow") or []
    if open_f:
        lines.append("活跃伏笔：")
        for f in open_f[:8]:
            planned = f.get("planned_resolution_chapter")
            lines.append(
                f"- {f.get('id')} {f.get('summary') or ''}（状态：{f.get('status')}；"
                f"计划回收：{('第' + str(planned) + '章') if planned else '未定'}）"
            )
    commits = res.get("next_chapter_commitments") or []
    if commits:
        lines.append("下一章承诺：" + "；".join(commits))
    if not changes:
        lines.append("提示：还没记录伏笔/时间线/角色状态变化；若本章有变化，请补传 changes_json。")
    return "\n".join(lines)


def batch_replace(find_text: str, replace_text: str = "", chapters: str = "") -> str:
    """在全书或指定章节批量替换文字（改名、统一称谓、删口头禅），以改稿提案提交。

    大范围替换用它，不要逐章调用 propose_edit。

    Args:
        find_text: 要替换的原文，精确匹配。
        replace_text: 替换成什么。留空表示删除。
        chapters: 逗号分隔的章节序号（来自 list_chapters），留空表示全书。
    """
    ctx = current_context()
    if not (find_text or ""):
        return "find_text 不能为空。"
    indices: list[int] = []
    for part in (chapters or "").replace("，", ",").split(","):
        part = part.strip()
        if not part:
            continue
        try:
            indices.append(int(part))
        except ValueError:
            return "chapters 只能是逗号分隔的章节序号，例如 \"0,2\"。"

    files = ctx.get("files") or {}
    if files:
        changes = []
        for i, path in enumerate(_chapter_file_paths(files)):
            if indices and i not in indices:
                continue
            new_text, count = editops.batch_replace(
                files[path], find_text, replace_text, None
            )
            if count:
                changes.append({
                    "path": path,
                    "old_text": files[path],
                    "new_text": new_text,
                    "count": count,
                })
        if not changes:
            return f"全书没有找到「{find_text}」，未产生改动。"
        edit = _batch_proposal(
            changes, f"批量替换：{find_text} → {replace_text or '（删除）'}"
        )
        return _queue_edit(ctx, edit, f"批量替换「{find_text}」")

    draft = ctx.get("draft") or ""
    if not draft.strip():
        return "编辑器里还没有正文。"
    new_text, count = editops.batch_replace(draft, find_text, replace_text, indices)
    if count == 0:
        return f"全书没有找到「{find_text}」，未产生改动。"
    edit = build_edit(
        draft, new_text, "draft",
        f"批量替换：{find_text} → {replace_text or '（删除）'}（{count} 处）",
        range_start=0, range_end=len(draft),
    )
    if edit is None:
        return "没有产生改动。"
    return _queue_edit(ctx, edit, f"批量替换「{find_text}」")


def plot_outline(seed: str, genre: str = "", chapters: int = 8) -> str:
    """基于灵感种子生成可执行的分章大纲，并把知识库里的同类爽点作为参考嵌入。

    Args:
        seed: 一句话灵感，例如"废柴少年被退婚后觉醒剑骨"。
        genre: 题材，例如"玄幻""都市""仙侠""悬疑"。
        chapters: 期望章节数，4-20。
    """
    chapters = max(4, min(20, int(chapters or 8)))
    # Fast mode must not touch the knowledge base; deep mode enriches the sheet.
    ctx = current_context()
    include_refs = ctx.get("mode") != "fast"
    ref = retrieve.search(
        seed, precision=3, limit=6, novel_ids=ctx.get("kb_novel_ids") or None
    ) if include_refs else {"results": []}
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
    """查看知识库的规模、收录作品，以及桥段卡/故事卡/人设卡的分布。"""
    s = retrieve.stats()
    if s["cards"] == 0:
        return "知识库还是空的。请先在左侧「知识库」里导入 txt 全文并拆书。"
    with db.db() as conn:
        novels = conn.execute(
            "SELECT title, author, word_count FROM novels WHERE kind='kb' ORDER BY updated_at DESC"
        ).fetchall()
    lines = [
        f"知识库：{s['novels']} 部作品，{s['cards']} 张卡片"
        f"（桥段卡 {s['beats']}、故事卡 {s['stories']}、人设卡 {s['characters']}），"
        f"{s['scenes']} 个场景，平均质量 {s['avg_quality']}。"
    ]
    if s["types"]:
        lines.append("桥段类型分布：" + "、".join(f"{t['name']}×{t['count']}" for t in s["types"]))
    lines.append("收录作品：")
    for n in novels:
        lines.append(f"- 《{n['title']}》{n['author'] or ''}（{n['word_count']} 字）")
    return "\n".join(lines)


KB_TOOLS = [search_beats, read_beat, read_beats, kb_overview, list_beat_types]
WRITING_TOOLS = [
    analyze_draft, read_draft, list_chapters, read_chapter, read_chapters,
    list_files, read_file, read_files, workspace_status, recall,
    list_skills, read_skill, list_skill_resources, read_skill_resource, write_skill,
    list_roles, read_role, list_tool_defs, read_tool_def,
    match_story_cards, update_story_card,
    search_book, consistency_check, web_search, plot_outline,
    story_pre_write, story_post_check, update_story_tracking, editor_review,
    propose_edit, propose_chapter_edits, write_file, create_file, delete_file,
    add_chapter, delete_chapter, batch_replace, save_inspiration,
]


_UNSET = object()


def _function_tool(fn, cfg=_UNSET):
    from agentscope.tool import FunctionTool

    if cfg is _UNSET:
        try:
            cfg = agent_assets.tool_config(fn.__name__)
        except Exception:  # noqa: BLE001 - asset config must never break tools
            cfg = None
    description = None
    if cfg and cfg.get("description") and not cfg.get("deleted"):
        description = cfg["description"]
    readonly = {search_beats, read_beat, read_beats, list_beat_types, analyze_draft,
                read_draft, list_chapters, read_chapter, read_chapters,
                list_files, read_file, read_files,
                workspace_status, recall, list_skills, read_skill,
                list_skill_resources, read_skill_resource, web_search,
                list_roles, read_role, list_tool_defs, read_tool_def,
                match_story_cards,
                search_book, consistency_check, plot_outline,
                story_pre_write, story_post_check, editor_review, kb_overview}
    return FunctionTool(
        func=fn,
        permission=ALLOW,
        description=description,
        is_read_only=(fn in readonly),
    )


def _tool_configs() -> dict[str, dict[str, Any]]:
    try:
        return agent_assets.tool_configs()
    except Exception:  # noqa: BLE001
        return {}


def make_toolkit(*, include_kb: bool) -> Toolkit:
    tools = KB_TOOLS + WRITING_TOOLS if include_kb else WRITING_TOOLS + [list_beat_types]
    configs = _tool_configs()
    functions = []
    for fn in tools:
        cfg = configs.get(fn.__name__)
        if cfg and (cfg.get("deleted") or not cfg.get("enabled")):
            continue
        functions.append(_function_tool(fn, cfg))
    loaders = []
    if SKILLS_DIR.exists():
        loaders.append(LocalSkillLoader(str(SKILLS_DIR), scan_subdir=True))
    return Toolkit(tools=functions, skills_or_loaders=loaders)


def _admin_skill_tools():
    return [
        list_skills, read_skill, list_skill_resources, read_skill_resource,
        write_skill, create_skill, import_skill, delete_skill,
    ]


def _admin_asset_tools():
    return [
        list_roles, read_role, write_role, create_role, delete_role,
        list_tool_defs, read_tool_def, write_tool_def, create_tool_def, delete_tool_def,
    ]


def make_skill_admin_toolkit() -> Toolkit:
    """Toolkit for the admin-console agent that manages skills/ documents."""
    configs = _tool_configs()
    functions = [
        _function_tool(fn, configs.get(fn.__name__)) for fn in _admin_skill_tools()
    ]
    loaders = []
    if SKILLS_DIR.exists():
        loaders.append(LocalSkillLoader(str(SKILLS_DIR), scan_subdir=True))
    return Toolkit(tools=functions, skills_or_loaders=loaders)


def make_asset_admin_toolkit() -> Toolkit:
    """Toolkit for the unified admin agent managing skills, roles and tools."""
    configs = _tool_configs()
    functions = [
        _function_tool(fn, configs.get(fn.__name__))
        for fn in (_admin_skill_tools() + _admin_asset_tools())
    ]
    loaders = []
    if SKILLS_DIR.exists():
        loaders.append(LocalSkillLoader(str(SKILLS_DIR), scan_subdir=True))
    return Toolkit(tools=functions, skills_or_loaders=loaders)
