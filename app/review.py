"""Rule-based editorial review base for the 审稿编辑 role.

The rules never pretend to replace a professional editor.  They collect hard
evidence (mechanics, AI tells, beat density, structure gaps) and package it so
the 审稿编辑 role can make a judgment instead of guessing.
"""

from __future__ import annotations

import re
from typing import Any

from . import lint as lint_module
from . import story_state, workspace
from .extract import analyze_text

CATEGORY_BY_KIND = {
    "truncated_ending": "钩子",
    "empty": "钩子",
    "quote_unbalanced": "文风",
    "outline_leak": "文风",
    "ai_dash": "文风",
    "punctuation": "文风",
    "ai_tell": "文风",
    "ai_connector": "文风",
    "long_paragraph": "节奏",
    "ai_uniform_paragraphs": "文风",
    "ai_repetition": "文风",
    "heading": "连贯",
    "paragraph": "节奏",
    "forbidden": "文风",
}

CONFLICT_RE = re.compile(
    r"冷笑|嘲讽|羞辱|退婚|打脸|废物|滚|挑战|威胁|杀|血|跪|死|逼|骂|指责|"
    r"不对|竟然|居然|猛地|突然|凭什么|还敢|找死|拒绝|争吵|质问|冲突"
)
HOOK_RE = re.compile(
    r"原来|竟然|不料|却|突然|就在这时|门被|电话|信|声音|身后|秘密|真相|"
    r"不为人知|怎么会|是谁|为什么|等着|明天|三天后|与此同时"
)
PLAN_CONFLICT_RE = re.compile(r"冲突|阻碍|危机|对手|反派|困境|矛盾|阻力|目标")
PLAN_RESULT_RE = re.compile(r"结果|兑现|反转|爽点|打脸|立威|突破|胜利|揭露|解决|回收")
PLAN_HOOK_RE = re.compile(r"钩子|断章|悬念|反转|结尾|伏笔|未解|问题")
PLAN_PERSON_RE = re.compile(r"人物|角色|主角|配角|反派|动机|弧光|关系|感情")


def _finding(priority: str, category: str, title: str, advice: str,
             evidence: str = "", source: str = "rule") -> dict[str, Any]:
    return {
        "priority": priority,
        "category": category,
        "title": title,
        "advice": advice,
        "evidence": (evidence or "")[:120],
        "source": source,
    }


def _opening_text(text: str) -> str:
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    if lines and re.match(r"^第\s*[0-9一二三四五六七八九十百千两]+\s*[章回节卷]", lines[0]):
        lines = lines[1:]
    return "".join(lines)[:300]


def _ending_text(text: str) -> str:
    stripped = (text or "").strip()
    if not stripped:
        return ""
    parts = [p.strip() for p in stripped.splitlines() if p.strip()]
    return (parts[-1] if parts else stripped)[-120:]


def _review_plan(text: str, focus: str = "") -> dict[str, Any]:
    text = (text or "").strip()
    findings: list[dict[str, Any]] = []
    chars = len(text)
    if chars < 80:
        findings.append(_finding(
            "P0", "结构", "中间成果内容过少", "先把核心设定/目标/冲突/结果写出来，再进入下一步。",
            text[:60],
        ))
    if not PLAN_CONFLICT_RE.search(text):
        findings.append(_finding(
            "P1", "结构", "缺少明确的冲突或阻碍",
            "补上「谁/什么在阻止主角」以及失败代价；没有阻碍就没有可兑现的爽点。",
            text[:60],
        ))
    if not PLAN_RESULT_RE.search(text):
        findings.append(_finding(
            "P1", "结构", "缺少可兑现的结果/爽点",
            "写清这一章/这一卷读者最终获得什么情绪满足（打脸、突破、揭露、关系推进）。",
            text[:60],
        ))
    if not PLAN_HOOK_RE.search(text):
        findings.append(_finding(
            "P1", "钩子", "缺少章尾钩或后续悬念",
            "补一个未解问题、新危机或反转，让读者必须点下一章。",
            text[-80:],
        ))
    if not PLAN_PERSON_RE.search(text):
        findings.append(_finding(
            "P2", "人物", "人物动机/关系不明显",
            "标出主要人物的欲望、选择与代价，避免剧情变成事件流水账。",
            text[:60],
        ))
    if len(re.findall(r"(?m)^\s*#{1,6}\s+", text)) >= 8 and not any(
        k in text for k in ("节奏", "爽点", "钩子", "伏笔")
    ):
        findings.append(_finding(
            "P2", "节奏", "规划缺少节奏/爽点/伏笔视角",
            "长规划除事件外，标出爽点分布、伏笔埋收和卷末爆点。",
        ))
    p0 = [f for f in findings if f["priority"] == "P0"]
    p1 = [f for f in findings if f["priority"] == "P1"]
    verdict = "🛑 阻断并整改" if p0 else ("⚠️ 改后发" if p1 else "✅ 可直接发")
    rule_text = f"[中间稿] {focus or '大纲/细纲/设定'} 共 {chars} 字"
    return {
        "scope": "中间成果",
        "kind": "plan",
        "focus": focus,
        "verdict": verdict,
        "summary": rule_text,
        "findings": findings,
        "scores": {"留人": max(1, 10 - len(p1) * 2), "追读": max(1, 10 - len(p1) * 2),
                   "连贯": max(1, 10 - len(p0) * 4 - len(p1))},
        "stats": {"chars": chars, "paragraphs": len([x for x in text.splitlines() if x.strip()])},
        "issues": [],
        "manual_checklist": [
            "核心卖点能否用一句话说清，且与目标平台/频道匹配？",
            "主角在这一段是否有主动选择，而不是被事件推着走？",
            "每个爽点/反转前是否有足够期待与压制，而不是突然发生？",
            "新增设定是否会与既有记忆/追踪中的事实冲突？",
        ],
    }


def review_text(
    text: str,
    *,
    chapter: int = 0,
    focus: str = "",
    rules: str = "",
    kind: str = "auto",
) -> dict[str, Any]:
    text = (text or "").strip()
    if not text:
        return {
            "scope": "未知", "kind": kind, "focus": focus,
            "verdict": "🛑 阻断并整改", "summary": "没有可审阅的内容。",
            "findings": [_finding("P0", "结构", "未找到可审稿内容",
                                  "先选择章节、构思文件或粘贴要审的文字。")],
            "scores": {"留人": 1, "追读": 1, "连贯": 1},
            "stats": {"chars": 0, "paragraphs": 0},
            "issues": [], "manual_checklist": [],
        }
    if kind == "auto":
        looks_like_plan = (
            not re.search(r"第\s*[0-9一二三四五六七八九十百千两]+\s*[章回节卷]", text[:200])
            and bool(re.search(r"(?m)^\s*#{1,6}\s*", text))
            and any(k in text for k in ("细纲", "大纲", "人设", "设定", "卷纲", "主线", "角色"))
        )
        kind = "plan" if looks_like_plan else "chapter"
    if kind == "plan":
        return _review_plan(text, focus)

    base = story_state.check_chapter_text(text, chapter=chapter)
    lint_issues = lint_module.lint_text(text, rules)
    analysis = analyze_text(text)
    findings: list[dict[str, Any]] = []

    for it in base.get("issues") or []:
        priority = "P0" if it.get("severity") == "block" else "P1"
        if it.get("kind") in ("ai_uniform_paragraphs", "ai_repetition", "long_paragraph", "ai_dash"):
            priority = "P2"
        findings.append(_finding(
            priority,
            CATEGORY_BY_KIND.get(it.get("kind") or "", "文风"),
            it.get("title") or "规则问题",
            it.get("advice") or "",
            it.get("snippet") or "",
            source="story_post_check",
        ))
    for it in lint_issues[:10]:
        priority = "P1" if it.get("level") == "error" else "P2"
        if it.get("kind") in ("heading", "padding"):
            priority = "P2"
        findings.append(_finding(
            priority,
            "连贯",
            it.get("title") or "一致性问题",
            it.get("advice") or "",
            f"{it.get('chapter') or ''} {it.get('snippet') or ''}".strip(),
            source="lint",
        ))

    opening = _opening_text(text)
    ending = _ending_text(text)
    stats: dict[str, Any] = {
        "chars": len(text),
        "paragraphs": base.get("stats", {}).get("paragraphs", 0),
        "dialogue_ratio": base.get("stats", {}).get("dialogue_ratio", 0.0),
        "scenes": analysis.get("scenes", 0),
        "beat_count": analysis.get("beat_count", 0),
        "density_per_1k": analysis.get("density_per_1k", 0.0),
        "type_counts": analysis.get("type_counts") or {},
    }
    if opening and not CONFLICT_RE.search(opening) and not re.search(r"[“‘「]", opening):
        findings.append(_finding(
            "P1", "钩子", "开篇进入冲突偏慢",
            "前 300 字尽快给出目标、危机、反差或冲突对话；不要用纯景物/设定墙开场。",
            opening[:60], source="editorial_rule",
        ))
    if ending and not re.search(r"[？?！!]", ending) and not HOOK_RE.search(ending):
        # only flag when the ending is a long flat statement; short punch lines are fine.
        last_sentence = re.split(r"[。！？!?…]", ending.strip("。！？!?…"))[-1]
        if len(ending) > 60 and len(last_sentence) > 18:
            findings.append(_finding(
                "P2", "钩子", "章末钩子可能偏弱（规则提醒）",
                "确认结尾是否留下未解问题/新危机；必要时把最后一句改短或翻出反转。",
                ending[-60:], source="editorial_rule",
            ))
    if stats["chars"] < 800:
        findings.append(_finding(
            "P2", "节奏", f"章节偏短（{stats['chars']} 字）",
            "按目标平台单章字数检查是否信息量不足；短章要有高密度推进。",
            source="editorial_rule",
        ))
    elif stats["chars"] > 6000:
        findings.append(_finding(
            "P2", "节奏", f"章节偏长（{stats['chars']} 字）",
            "检查是否有重复解释或可合并场景；连载章过长会影响追读节奏。",
            source="editorial_rule",
        ))
    density = float(stats.get("density_per_1k") or 0)
    if stats["chars"] >= 500 and analysis.get("beat_count", 0) >= 0:
        if density < 0.8:
            findings.append(_finding(
                "P1", "爽点", "爽点/情绪兑现密度偏低",
                "检查这一章是否只有铺垫没有兑现；补一次具体的小胜利/信息揭露/关系推进。",
                f"规则识别 {analysis.get('beat_count', 0)} 个爽点，{density}/千字",
                source="analyze_draft",
            ))
        elif density > 3.5:
            findings.append(_finding(
                "P2", "节奏", "爽点密度偏高，注意疲劳",
                "连续高潮后插一个换气/情感/日常场景，再做下一次爆发。",
                f"{density}/千字", source="analyze_draft",
            ))
    ratio = float(stats.get("dialogue_ratio") or 0)
    if stats["paragraphs"] >= 6 and ratio > 0.68:
        findings.append(_finding(
            "P2", "人物", "对话占比偏高",
            "检查是否用对话交代设定或人物轮番解释；补动作、停顿与潜台词。",
            f"对话占比 {ratio}", source="editorial_rule",
        ))

    p0 = [f for f in findings if f["priority"] == "P0"]
    p1 = [f for f in findings if f["priority"] == "P1"]
    verdict = "🛑 阻断并整改" if p0 else ("⚠️ 改后发" if p1 else "✅ 可直接发")
    hook_penalty = 2 * len([f for f in findings if f["category"] == "钩子" and f["priority"] == "P1"])
    hook_penalty += len([f for f in findings if f["category"] == "钩子" and f["priority"] == "P2"])
    pacing_penalty = len([f for f in findings if f["category"] in ("节奏", "爽点")])
    prose_penalty = len([f for f in findings if f["category"] == "文风"])
    consist_penalty = len([f for f in findings if f["category"] == "连贯"]) + len(p0) * 2
    return {
        "scope": f"第{chapter}章" if chapter else "章节正文",
        "kind": "chapter",
        "focus": focus,
        "verdict": verdict,
        "summary": f"{stats['chars']} 字，{stats['paragraphs']} 段，对话占比 {ratio}，爽点密度 {density}/千字",
        "findings": findings,
        "scores": {
            "留人": max(1, 10 - hook_penalty),
            "追读": max(1, 10 - pacing_penalty),
            "连贯": max(1, 10 - consist_penalty),
        },
        "stats": stats,
        "issues": base.get("issues") or [],
        "manual_checklist": [
            "主角在本章是否有主动选择并承担代价，而不是被剧情推着走？",
            "主要人物的行为是否符合其性格、目标与当前处境（有无 OOC/降智）？",
            "核心爽点是否有具体的对象、场合、旁观反应与升级，而不是重复？",
            "章尾是否让读者产生「必须点下一章」的问题/危机/反转？",
            "时间、地点、伤势、道具、战力、数字与前文/追踪是否一致？",
            "是否出现读者视角越权（提前知道未揭示真相）？",
            "与目标平台/频道的节奏、字数、合规要求是否匹配？",
        ],
    }


def format_review(report: dict[str, Any], *, guidance: bool = True) -> str:
    lines = [
        f"审稿底稿（规则体检）：{report.get('scope') or ''} · {report.get('summary') or ''}",
        f"三档结论（规则初判）：{report.get('verdict') or ''}",
        f"评分（规则初判）：留人 {report.get('scores', {}).get('留人', '?')}/10 · "
        f"追读 {report.get('scores', {}).get('追读', '?')}/10 · "
        f"连贯 {report.get('scores', {}).get('连贯', '?')}/10",
    ]
    findings = report.get("findings") or []
    if findings:
        lines.append("")
        lines.append("问题清单（按优先级）：")
        for f in findings[:15]:
            evidence = f"（证据：{f['evidence']}）" if f.get("evidence") else ""
            lines.append(
                f"- [{f['priority']}][{f['category']}] {f['title']}：{f['advice']}{evidence}"
            )
    else:
        lines.append("规则体检没有发现明显硬伤。")
    stats = report.get("stats") or {}
    if stats.get("type_counts"):
        dist = "、".join(f"{k}×{v}" for k, v in sorted(stats["type_counts"].items(), key=lambda kv: -kv[1]))
        lines.append(f"规则识别爽点类型：{dist}")
    checklist = report.get("manual_checklist") or []
    if checklist:
        lines.append("")
        lines.append("需要人工/审稿编辑判断的内容：")
        lines.extend(f"- {q}" for q in checklist)
    if guidance:
        lines.append("")
        lines.append(
            "请以「审稿编辑」身份，基于以上证据给出最终专业审稿意见：结论先行，"
            "按 P0/P1/P2 分层，引用短原文定位，先给 1–3 个最影响留存/签约的改法；"
            "只给意见不擅自改稿，作者明确要求修改时才调用 propose_edit。"
        )
    return "\n".join(lines)


def format_local_review(report: dict[str, Any]) -> str:
    """Offline editorial report: structured, prioritized, honest about limits."""
    scores = report.get("scores") or {}
    findings = report.get("findings") or []
    top = [f for f in findings if f["priority"] in ("P0", "P1")][:3]
    p2 = [f for f in findings if f["priority"] == "P2"]
    lines = [
        "审稿底稿（本地规则辅助 · 审稿编辑视角）",
        f"【检查范围】{report.get('scope') or '当前稿件'} · {report.get('summary') or ''}",
        f"【三档结论】{report.get('verdict') or ''}",
        f"【评分（规则初判）】留人 {scores.get('留人', '?')}/10 · "
        f"追读 {scores.get('追读', '?')}/10 · 连贯 {scores.get('连贯', '?')}/10",
        "",
    ]
    if top:
        lines.append("【最影响读者的 1–3 个问题】")
        for i, f in enumerate(top, 1):
            evidence = f" 证据：{f['evidence']}" if f.get("evidence") else ""
            lines.append(f"{i}. [{f['priority']}][{f['category']}] {f['title']}：{f['advice']}{evidence}")
    else:
        lines.append("【最影响读者的 1–3 个问题】规则层没有发现 P0/P1 硬伤；人物动机、对手强度、伏笔兑现仍需结合全文人工判断。")
    if p2:
        lines.append("")
        lines.append("【次要优化（P2）】")
        for f in p2[:6]:
            lines.append(f"- [{f['category']}] {f['title']}：{f['advice']}")
    checklist = report.get("manual_checklist") or []
    if checklist:
        lines.append("")
        lines.append("【专业审稿检查清单】")
        lines.extend(f"- {q}" for q in checklist)
    if not findings:
        lines.append("")
        lines.append("规则体检未发现明显 AI 腔、截断或结构缺口；发布前仍建议通读核对人物与伏笔。")
    lines.append("")
    lines.append("> 当前未配置大模型，以上为规则辅助底稿；配置模型后「审稿编辑」会结合全文给出更细的专业判断与示范改法。")
    return "\n".join(lines)


def resolve_review_input(
    ctx: dict[str, Any],
    *,
    target: str = "auto",
    chapter: int = 0,
    text: str = "",
) -> dict[str, Any]:
    """Resolve what should be reviewed from the agent context."""
    target = (target or "auto").strip().lower()
    ctx_files = ctx.get("files") or {}
    path = str(ctx.get("path") or "")
    if text and text.strip():
        kind = "plan" if target in ("plan", "outline") else "auto"
        return {"ok": True, "text": text, "scope": "用户提供的稿件", "kind": kind, "chapter": chapter}
    if target == "selection":
        sel = ctx.get("selection") or ""
        if not sel.strip():
            return {"ok": False, "error": "当前没有选中的内容可审。"}
        return {"ok": True, "text": sel, "scope": "选中内容", "kind": "auto", "chapter": chapter}
    if ctx_files:
        def entry_name(p: str) -> str:
            return p.split("/", 1)[1].rsplit(".md", 1)[0]

        def chapter_sort(p: str) -> tuple[int, int, str]:
            name = entry_name(p)
            num = workspace.chapter_number(name)
            return (1 if num is None else 0, num or 0, name)

        if target in ("outline", "plan"):
            for candidate in ("构思/章节细纲.md", "构思/作品大纲.md", "构思/作品风格.md"):
                if candidate in ctx_files:
                    return {
                        "ok": True, "text": ctx_files[candidate],
                        "scope": candidate, "kind": "plan", "chapter": chapter,
                    }
            if path in ctx_files and path.startswith("构思/"):
                return {
                    "ok": True, "text": ctx_files[path],
                    "scope": path, "kind": "plan", "chapter": chapter,
                }
            return {"ok": False, "error": "工作区里还没有已填写的大纲/细纲可审。"}
        if target == "auto" and path in ctx_files and (
            path.startswith("章节/") or path.startswith("构思/") or path.startswith("记忆/")
        ):
            is_chapter = path.startswith("章节/")
            return {
                "ok": True, "text": ctx_files[path], "scope": path,
                "kind": "chapter" if is_chapter else "plan",
                "chapter": workspace.chapter_number(entry_name(path)) or chapter if is_chapter else chapter,
            }
        chapter_paths = sorted(
            [p for p in ctx_files if p.startswith("章节/") and p.endswith(".md")],
            key=chapter_sort,
        )
        if chapter_paths:
            chosen = chapter_paths[-1]
            if chapter:
                for p in chapter_paths:
                    if workspace.chapter_number(entry_name(p)) == int(chapter):
                        chosen = p
                        break
            elif path.startswith("章节/") and path in ctx_files:
                chosen = path
            return {
                "ok": True, "text": ctx_files[chosen], "scope": chosen, "kind": "chapter",
                "chapter": workspace.chapter_number(entry_name(chosen)) or int(chapter or 0),
            }
    draft = ctx.get("draft") or ""
    if draft.strip():
        return {
            "ok": True, "text": draft, "scope": "编辑器正文", "kind": "auto",
            "chapter": chapter,
        }
    return {"ok": False, "error": "没有可审阅的文稿：先打开章节/构思文件，或在编辑器里写一段。"}
