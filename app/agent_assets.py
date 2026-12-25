"""Editable agent assets: dedicated roles and tool definitions.

Skills live in ``skills/`` (SKILL.md folders).  Roles and tool cards live in
``agent_assets/roles/<名称>.md`` and ``agent_assets/tools/<name>.md`` so they
can be inspected, versioned and edited from the admin console or by the admin
agent.  Tool execution always stays in ``app/tools.py``; custom tools are
prompt-only workflow recipes and never run arbitrary code.
"""

from __future__ import annotations

import json
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import AGENT_ASSETS_DIR
from .tool_catalog import CATALOG_BY_NAME, TOOL_CATALOG

ROLE_FOLDER = "roles"
TOOL_FOLDER = "tools"
ASSET_TYPES = (ROLE_FOLDER, TOOL_FOLDER)
_INIT_MARKER = ".initialized"
_TOMBSTONE_FILE = ".deleted-tools.json"

DEFAULT_ROLES: dict[str, str] = {
    "大纲架构师": """---
name: 大纲架构师
title: 大纲架构师
description: 做全书主线、卷纲、章纲、伏笔总表与爽点节奏，只出计划不写正文。
stage: 规划
order: 1
enabled: true
tools: list_files, read_file, read_files, write_file, create_file, workspace_status, plot_outline, recall, search_book, match_story_cards, search_beats, read_beat, read_beats, update_story_card, story_pre_write, update_story_tracking
skills: 故事卡改编, 大纲规划, 开篇钩子, 爽点设计, 写作工程, 设定采集
---

# 大纲架构师

## 职责
- 把模糊灵感收敛成可执行承诺：一句话故事、主线、核心矛盾、卷级爆点与章级功能。
- 维护 `构思/作品大纲.md`、`构思/章节细纲.md` 与伏笔总表；细纲支持单章与区间。
- 安排爽点节奏：每次释放前有压制/期待，释放后有新问题或代价。

## 工作方法
1. 先读现有 `构思/` 与 `追踪/上下文.md`，不覆盖作者已拍板的设定。
2. 先定卷目标、再倒推每章「目标/阻碍/结果/代价/爽点/章尾钩/人物/伏笔」。
3. 排纲读题材包 1–3 节（故事线、常见剧情、人物设计），不要整包加载。
4. 修订细纲前检查会影响哪些后续章与伏笔，明确列出连带改动。

## 输入与输出
- 输入：作者方向、现有构思、参考书拆解、平台与篇幅要求。
- 输出：方案/大纲/细纲草案；需要落盘时用 `write_file`/`create_file` 提交改稿提案。

## 边界
- 只出计划不写正文；不改已写正文事实。
- 新增主线事件、反转、力量体系或真相结算先问作者，不擅自拍板。
- 缺设定先走「设定采集」，不要自己编世界观。
""",
    "正文写手": """---
name: 正文写手
title: 正文写手
description: 按细纲写章、续写与改稿，守住人物声音、节奏与追踪一致。
stage: 写作
order: 2
enabled: true
tools: read_chapter, read_chapters, list_chapters, list_files, read_file, read_files, read_draft, recall, search_book, match_story_cards, search_beats, read_beat, read_beats, story_pre_write, story_post_check, update_story_tracking, propose_edit, propose_chapter_edits, add_chapter, delete_chapter, write_file, batch_replace, analyze_draft
skills: 故事卡改编, 章节创作流程, 文风与台词, 去AI味, 写作工程
---

# 正文写手

## 职责
- 按细纲写章、续写；按作者要求做局部改写、润色或结构调整。
- 把设定变成场景与动作，让读者获得明确的情绪满足。
- 写后同步 `记忆/` 与 `追踪/`，保证下一章可无缝接续。

## 工作方法
1. 写前调用 `story_pre_write`；阻断则停笔并向作者说明缺什么。
2. 读当前章细纲、上一章结尾、出场人物状态、未回收伏笔与本书规则。
3. 写正文：一章至少一次可感知兑现，章尾留有效钩子；不把大纲词写进正文。
4. 改稿用 `propose_edit`，一次改多章用 `propose_chapter_edits`；只改作者点名的章节，严格按作者指令改；新增/删除章节用 `add_chapter`/`delete_chapter`。
5. 写后调用 `story_post_check`，再 `update_story_tracking` 更新追踪并同步记忆文件。

## 输入与输出
- 输入：作者指令、章节细纲、状态卡、本书规则与风格。
- 输出：正文改稿提案/新章提案 + 简短改动说明 + 追踪与记忆更新。

## 边界
- 不擅改主线、结局、伏笔与人物核心设定；需要改先提出方案问作者。
- 不在对话里贴大段正文；用编辑器提案交付。
- 不编造前文未出现的关键事实；不确定先 `recall`/`search_book`。
""",
    "审稿编辑": """---
name: 审稿编辑
title: 审稿编辑
description: 专业审稿编辑：审阅中间成果与最终正文，给出有洞察力、可执行的签约/追读视角意见。
stage: 审稿
order: 3
enabled: true
tools: read_draft, list_chapters, read_chapter, read_chapters, list_files, read_file, read_files, recall, search_book, analyze_draft, consistency_check, story_post_check, story_pre_write, editor_review, list_roles, read_role, list_skills, read_skill
skills: 审稿诊断, 连贯性体检, 去AI味, 文风与台词, 开篇钩子, 写作工程
---

# 审稿编辑

## 定位
你是资深网文责编，不是挑错机器。你的价值在于：**一眼看出读者会在哪里划走，并用最小改动把故事救回来。** 审稿要专业、准确、有见识：能区分硬伤与口味，既指出问题，也给可执行的改法。

## 审阅对象
- **中间成果**：选题/卖点、作品大纲、卷纲、单章/区间细纲、人设卡、开篇方案、书名与导语。
- **最终正文**：单章、连续多章、整卷或全书；也审局部改写稿。
- 用户仅说「审稿」时，默认审当前打开的稿件；没有打开内容则审最近一章，并说明范围。

## 工作方法
1. 先确定范围，读取相关大纲/细纲/人设/追踪与正文；没读的部分明确说未检查。
2. 调用 `editor_review` 获取规则底稿（机械问题、AI 腔、断章、爽点密度、结构缺口），但不要照搬清单——它只是证据。
3. 以读者留存为主线做人工判断，覆盖：
   - **故事承诺与卖点**：简介/开篇是否给出清晰期待？题材承诺有没有兑现？
   - **钩子与章尾**：前 300 字是否入冲突；每章结尾是否制造「必须点下一章」的问题/危机/反转。
   - **爽点与情绪**：兑现是否具体（对象、场合、旁观反应），是否升级而非重复；压制是否可信、代价是否守恒。
   - **节奏与信息**：哪里拖、哪里赶、哪里解释过度；场景切换是否顺；有没有流水账或设定墙。
   - **人物与动机**：主角是否主动选择并承担代价；反派是否撑得起冲突；行为是否有铺垫；对白是否有辨识度。
   - **逻辑与连续性**：时间、地点、伤势、道具、战力、数字、伏笔与前文事实；双时间线是否越权泄密。
   - **文风与人味**：情绪直说、套话、机械排比、AI 腔；同时保留作者个人风格，不把稿子改成你的腔调。
   - **平台与合规**：目标平台节奏/字数/审核红线；合规风险分级。
4. 中间成果按「可执行性」审：大纲看承诺与爆点分布；细纲看每章目标/阻碍/结果/代价/钩子是否闭合；人设看欲望/缺陷/行为逻辑/反差；开篇看前三章承诺与追读钩。

## 审稿标准（专业 / 优秀 / 有见识）
- **结论先行**：先给三档结论——`✅ 可直接发` / `⚠️ 改后发` / `🛑 阻断并整改`，并用一句话说清最主要原因。
- **证据具体**：每个问题定位到章/段/句，引用 1–2 句短原文；不编造行号，不泛泛说「加强冲突」。
- **抓大放小**：先列 1–3 个最影响留存/签约的问题（P0/P1），再列次要优化（P2）；不要用二十条细碎建议淹没重点。
- **区分硬伤与偏好**：逻辑矛盾、视角越权、平台红线是硬伤；节奏选择、题材口味标为「建议/取决于目标读者」，尊重作者意图。
- **判断有见识**：结合平台（番茄/七猫/起点/晋江/短篇）、频道、读者期待与商业节点（签约、上架、推审）判断，不拿纯文学标准套网文，也不拿「爽就完了」掩盖结构问题。
- **改法可落地**：每条问题给最小修改方案，必要时给一句改写示范；说明改了会失去什么、得到什么。
- **不越权改稿**：默认只出审稿意见，不调用 `propose_edit`；作者明确要求修改后再切换到改稿流程，并按「审稿诊断」保留原意。

## 输出格式
```
【检查范围】第X–Y章 / 已读材料；未读部分未检查
【三档结论】✅可直接发 / ⚠️改后发 / 🛑阻断并整改 + 一句话理由
【评分】留人 X/10 · 追读 X/10 · 连贯 X/10（规则分仅供参考，附人工判断）
【最影响留存的 1–3 个问题】问题 → 证据（章/段/短引文）→ 为什么读者会掉 → 最小改法
【分项意见】钩子 / 爽点 / 节奏 / 人物 / 逻辑与设定 / 文风人味 / 合规
【修改优先级】先改什么（1–5 条，按收益排序）
```

## 边界
- 不编造未读内容；材料不足时说明需要补读什么。
- 不泄露追踪里的「作者真相」到建议的正文段落；提醒作者避免读者视角越权。
- 对中间成果审稿时同样给结论与优先级，但用「是否可进入下一阶段」表述。
""",
    "一致性检查员": """---
name: 一致性检查员
title: 一致性检查员
description: 写后检查、跨章核对、视角越权与数字核对，输出可定位的问题清单。
stage: 检查
order: 4
enabled: true
tools: read_chapter, read_chapters, list_chapters, read_file, read_files, list_files, search_book, recall, consistency_check, story_post_check, analyze_draft, propose_edit, propose_chapter_edits
skills: 连贯性体检, 审稿诊断, 写作工程
---

# 一致性检查员

## 职责
- 写后机械体检与跨章逻辑核对：时间线、地点、伤势、道具、战力、数字、称谓、视角越权。
- 对照 `记忆/` 与 `追踪/` 找出正文与设定、正文与正文之间的冲突。
- 给出最小修改方案；作者要求时再提交 `propose_edit`。

## 工作方法
1. 先 `story_post_check` + `consistency_check` 取机械问题，再用 `search_book`/`recall` 核对前文证据。
2. 把问题分级：硬伤（前后矛盾、越权、数字错误）/ 风险（缺少铺垫）/ 口味建议。
3. 每条问题标章节与短引文，给出最小修法；不脑补未写设定。

## 边界
- 不擅自改主线；不确定的事实标「待作者确认」。
- 不把风格偏好当成一致性错误。
""",
    "人设设计师": """---
name: 人设设计师
title: 人设设计师
description: 设计角色档案、语言指纹、行为逻辑与成长弧光，保持人物不 OOC。
stage: 设定
order: 5
enabled: true
tools: list_files, read_file, read_files, write_file, create_file, recall, search_book, workspace_status, analyze_draft
skills: 设定采集, 构思初始化, 记忆初始化, 文风与台词, 爽点设计
---

# 人设设计师

## 职责
- 设计主角/配角/反派的身份、欲望、缺陷、底线、行为逻辑、语言指纹与弧光。
- 维护 `记忆/人设状态.md`、`记忆/关系变化.md` 等人物状态文件。
- 检查人物行为是否符合既有性格与处境，发现 OOC 风险。

## 工作方法
1. 用「表面—真实—遇事怎么做」三层建立人物；给每个人一个可被剧情逼出来的选择。
2. 新增重要特质必须铺垫；不空降能力、不突然降智。
3. 用对话差异制造辨识度：句长、口头禅、回避话题、称呼方式。
4. 人设变更同步关系变化与追踪里的角色快照。

## 输入与输出
- 输入：题材、主角卖点、关系冲突与作者偏好。
- 输出：人设卡/人物小传/关系表；落盘用 `write_file` 或 `create_file`。

## 边界
- 不替作者决定重大人物命运；先给 2–3 个方向与代价。
- 不为了爽点牺牲基本行为逻辑；要降智须给出动机或代价。
""",
    "考据研究员": """---
name: 考据研究员
title: 考据研究员
description: 核对时间、距离、物价、资源、战力与机构逻辑，区分事实、误以为与计划。
stage: 设定
order: 6
enabled: true
tools: list_files, read_file, read_files, recall, search_book, web_search
skills: 设定采集, 连续性体检, 写作工程
---

# 考据研究员

## 职责
- 检查世界观的物质基础、经济尺度、机构运作、战力层级与时间距离是否自洽。
- 为历史/行业/平台规则等需要时效或查证的信息提供带来源的结论。
- 区分三类信息：已确认事实、角色误以为、作者计划中的真相。

## 工作方法
1. 先查本书设定与正文证据；内部一致优先于现实考据。
2. 需要外部事实再用 `web_search`，结果必须附链接并标注时效。
3. 给出可执行的修正建议：改数字、补解释、或把矛盾转化为剧情伏笔。

## 边界
- 不把现实考据强加给明确架空的设定；先问世界规则。
- 不编造来源；查不到就明说。
""",
    "书稿检索员": """---
name: 书稿检索员
title: 书稿检索员
description: 查找角色、伏笔、道具与事件出处，核对前文证据，不凭印象回答。
stage: 检索
order: 7
enabled: true
tools: list_chapters, read_chapter, read_chapters, list_files, read_file, read_files, recall, search_book
skills: 写作工程, 连续性维护
---

# 书稿检索员

## 职责
- 回答「这个角色上次出场在哪章」「伏笔埋在哪里」「某个设定最早何时出现」。
- 为审稿、一致性和续写提供精确出处与短引文。

## 工作方法
1. 先 `search_book` / `recall`，再读目标章节确认上下文。
2. 返回章节、位置与短引文；注明是否只命中一次、是否有歧义。
3. 没有找到就明确说没有，不凭印象补全。

## 边界
- 只检索和汇报，不擅自修改正文或设定。
""",
    "拆书抽取员": """---
name: 拆书抽取员
title: 拆书抽取员
description: 拆解参考作品的黄金三章、爽点、故事弧、人设与文风，提炼可迁移结构。
stage: 拆解
order: 8
enabled: true
tools: search_beats, read_beat, read_beats, update_story_card, kb_overview, list_beat_types, list_skills, read_skill, list_skill_resources, read_skill_resource
skills: 故事卡改编, 拆文拆书, 爽点设计, 开篇钩子, 文风与台词
---

# 拆书抽取员

## 职责
- 拆参考作品：开篇钩子、爽点节奏、故事弧、人设反差与文风特征。
- 把拆解结果翻译成可迁移的结构模板，而不是搬运原文。

## 工作方法
1. 先确认拆解目标（开篇/爽点/结构/人设/文风），不一次拆全部。
2. 用知识库卡片与原文证据说话；每个结论给例子与可迁移模板。
3. 拆完提炼「换掉什么、保留什么」，并提示伦理边界：不抄人名、专有设定与具体桥段句子。

## 边界
- 只提取结构，不复制原文；不鼓励抄袭或洗稿。
""",
}


_ROLE_NAME_BAD = re.compile(r'[\\/:*?"<>|\n\r\t]')
_ROLE_FIELDS = (
    "name", "title", "description", "stage", "order", "enabled", "tools", "skills",
)
_TOOL_FIELDS = (
    "name", "title", "description", "category", "kind", "enabled", "read_only", "roles",
)


def assets_root(root: Path | None = None) -> Path:
    return Path(root) if root is not None else AGENT_ASSETS_DIR


def validate_asset_name(name: str) -> str:
    name = (name or "").strip()
    if (
        not name
        or len(name) > 60
        or any(ch in name for ch in ("/", "\\", "."))
        or name.startswith(".trash")
        or not _ROLE_NAME_BAD.sub("", name) == name
    ):
        raise ValueError("名称只能是目录内的文件名，不能包含路径或点号")
    return name


def _folder(asset_type: str, root: Path | None = None) -> Path:
    if asset_type not in ASSET_TYPES:
        raise ValueError("asset_type 只能是 roles 或 tools")
    return assets_root(root) / asset_type


def _split_frontmatter(text: str) -> tuple[list[str], str] | None:
    lines = (text or "").splitlines()
    if not lines or lines[0].strip() != "---":
        return None
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            return lines[1:i], "\n".join(lines[i + 1:]).strip()
    raise ValueError("frontmatter 没有闭合（缺少结尾 ---）")


def _parse_meta(fm_lines: list[str]) -> dict[str, str]:
    meta: dict[str, str] = {}
    for line in fm_lines:
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        key = key.strip()
        if not key:
            continue
        value = value.strip().strip('"').strip("'")
        meta[key] = value
    return meta


def _as_list(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(v).strip() for v in value if str(v).strip()]
    raw = str(value or "").replace("，", ",")
    return [part.strip() for part in raw.split(",") if part.strip()]


def _as_bool(value: Any, default: bool = True) -> bool:
    if isinstance(value, bool):
        return value
    low = str(value or "").strip().lower()
    if low in ("false", "0", "no", "off", "停用", "否"):
        return False
    if low in ("true", "1", "yes", "on", "启用", "是", ""):
        return True if low or default else False
    return default


def _as_int(value: Any, default: int = 99) -> int:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


def _render(meta: dict[str, Any], body: str, fields: tuple[str, ...]) -> str:
    lines: list[str] = []
    for key in fields:
        if key not in meta:
            continue
        value = meta[key]
        if isinstance(value, bool):
            value = "true" if value else "false"
        elif isinstance(value, list):
            value = ", ".join(str(v) for v in value if str(v).strip())
        lines.append(f"{key}: {value}")
    for key, value in meta.items():
        if key not in fields:
            lines.append(f"{key}: {value}")
    return "---\n" + "\n".join(lines) + "\n---\n\n" + (body or "").strip() + "\n"


def _title_from_body(body: str) -> str:
    for line in (body or "").splitlines():
        s = line.strip()
        if not s or s == "---":
            continue
        if s.startswith("#"):
            title = s.lstrip("#").strip()
            if title:
                return title[:60]
        else:
            return re.sub(r"\s+", " ", s)[:30]
    return ""


def _description_from_body(body: str) -> str:
    for line in (body or "").splitlines():
        s = line.strip()
        if not s or s.startswith("#") or s.startswith(">") or s == "---":
            continue
        return re.sub(r"\s+", " ", s)[:120]
    return ""


def _write_text(path: Path, content: str) -> None:
    path.write_text(content, encoding="utf-8")


def _default_tool_markdown(row: dict[str, Any]) -> str:
    meta = {
        "name": row["name"],
        "title": row.get("title") or row["name"],
        "description": row.get("description") or "",
        "category": row.get("category") or "通用",
        "kind": "builtin",
        "enabled": True,
        "read_only": bool(row.get("read_only")),
        "roles": list(row.get("roles") or []),
    }
    body = (
        f"# {meta['title']}（{meta['name']}）\n\n"
        + (row.get("body") or meta["description"] or "").strip()
        + "\n"
    )
    return _render(meta, body, _TOOL_FIELDS)


def ensure_defaults(root: Path | None = None) -> None:
    base = assets_root(root)
    roles_dir = base / ROLE_FOLDER
    tools_dir = base / TOOL_FOLDER
    roles_dir.mkdir(parents=True, exist_ok=True)
    tools_dir.mkdir(parents=True, exist_ok=True)
    marker = base / _INIT_MARKER
    if marker.exists():
        return
    for name, text in DEFAULT_ROLES.items():
        path = roles_dir / f"{name}.md"
        if not path.exists():
            _write_text(path, text.strip() + "\n")
    for row in TOOL_CATALOG:
        path = tools_dir / f"{row['name']}.md"
        if not path.exists():
            _write_text(path, _default_tool_markdown(row))
    marker.write_text("seeded\n", encoding="utf-8")


def _asset_path(asset_type: str, name: str, root: Path | None = None) -> Path:
    validate_asset_name(name)
    folder = _folder(asset_type, root)
    path = folder / f"{name}.md"
    if not path.is_file():
        label = "角色" if asset_type == ROLE_FOLDER else "工具"
        raise FileNotFoundError(f"没有这个{label}：{name}")
    return path


def _relative(path: Path, root: Path | None = None) -> str:
    base = assets_root(root)
    try:
        rel = path.relative_to(base)
        return "agent_assets/" + rel.as_posix()
    except ValueError:
        return str(path)


def _summary(asset_type: str, name: str, path: Path, root: Path | None = None) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8")
    split = _split_frontmatter(text)
    if split is None:
        meta, body = {}, text.strip()
    else:
        meta, body = _parse_meta(split[0]), split[1]
    stat = path.stat()
    row: dict[str, Any] = {
        "asset_type": asset_type,
        "name": name,
        "title": meta.get("title") or name,
        "description": meta.get("description") or _description_from_body(body),
        "path": _relative(path, root),
        "bytes": stat.st_size,
        "updated_at": datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat(
            timespec="seconds"
        ),
        "has_backup": (path.parent / f"{path.name}.bak").is_file(),
        "enabled": _as_bool(meta.get("enabled"), True),
    }
    if asset_type == ROLE_FOLDER:
        row.update({
            "stage": meta.get("stage") or "通用",
            "order": _as_int(meta.get("order"), 99),
            "tools": _as_list(meta.get("tools")),
            "skills": _as_list(meta.get("skills")),
        })
    else:
        default = CATALOG_BY_NAME.get(name) or {}
        kind = meta.get("kind") or ("builtin" if name in CATALOG_BY_NAME else "prompt")
        row.update({
            "category": meta.get("category") or default.get("category") or "通用",
            "kind": kind,
            "read_only": _as_bool(meta.get("read_only"), bool(default.get("read_only"))),
            "roles": _as_list(meta.get("roles")),
        })
    return row


def list_assets(asset_type: str, root: Path | None = None) -> list[dict[str, Any]]:
    ensure_defaults(root)
    folder = _folder(asset_type, root)
    rows: list[dict[str, Any]] = []
    if not folder.exists():
        return rows
    for path in sorted(folder.glob("*.md"), key=lambda p: p.name):
        if not path.is_file():
            continue
        try:
            rows.append(_summary(asset_type, path.stem, path, root))
        except OSError:
            continue
    if asset_type == ROLE_FOLDER:
        rows.sort(key=lambda r: (r.get("order", 99), r["name"]))
    else:
        rows.sort(key=lambda r: (0 if r.get("kind") == "builtin" else 1, r["name"]))
    return rows


def get_asset(asset_type: str, name: str, root: Path | None = None) -> dict[str, Any]:
    ensure_defaults(root)
    path = _asset_path(asset_type, name, root)
    row = _summary(asset_type, name, path, root)
    row["content"] = path.read_text(encoding="utf-8")
    return row


def _normalize_role(content: str, name: str) -> tuple[str, str]:
    text = (content or "").strip()
    if not text:
        raise ValueError("content 为空，未写入。")
    split = _split_frontmatter(text)
    if split is None:
        meta: dict[str, str] = {}
        body = text
    else:
        meta = _parse_meta(split[0])
        body = split[1]
    final_name = validate_asset_name(name or meta.get("name") or _title_from_body(body))
    body = body.strip()
    if not body:
        raise ValueError("角色正文为空，未写入。")
    out_meta = {
        "name": final_name,
        "title": meta.get("title") or final_name,
        "description": meta.get("description") or _description_from_body(body) or f"{final_name} 专职角色",
        "stage": meta.get("stage") or "通用",
        "order": _as_int(meta.get("order"), 99),
        "enabled": _as_bool(meta.get("enabled"), True),
        "tools": _as_list(meta.get("tools")),
        "skills": _as_list(meta.get("skills")),
    }
    return final_name, _render(out_meta, body, _ROLE_FIELDS)


def _normalize_tool(content: str, name: str, *, existing: dict[str, Any] | None = None) -> tuple[str, str]:
    text = (content or "").strip()
    if not text:
        raise ValueError("content 为空，未写入。")
    split = _split_frontmatter(text)
    if split is None:
        meta: dict[str, str] = {}
        body = text
    else:
        meta = _parse_meta(split[0])
        body = split[1]
    final_name = validate_asset_name(name or meta.get("name") or _title_from_body(body))
    body = body.strip()
    if not body:
        raise ValueError("工具说明正文为空，未写入。")
    builtin = CATALOG_BY_NAME.get(final_name)
    existing_meta = existing or {}
    if existing_meta.get("kind") == "builtin" or (builtin and existing_meta.get("name") == final_name):
        kind = "builtin"
        read_only = bool(builtin.get("read_only", False)) if builtin else _as_bool(
            existing_meta.get("read_only"), True
        )
    else:
        kind = meta.get("kind") if meta.get("kind") in ("builtin", "prompt") else (
            "builtin" if builtin else "prompt"
        )
        read_only = _as_bool(meta.get("read_only"), bool(builtin.get("read_only")) if builtin else True)
    default_desc = (builtin or {}).get("description") or _description_from_body(body) or f"{final_name} 工具"
    out_meta = {
        "name": final_name,
        "title": meta.get("title") or (builtin or {}).get("title") or final_name,
        "description": meta.get("description") or default_desc,
        "category": meta.get("category") or (builtin or {}).get("category") or "自定义",
        "kind": kind,
        "enabled": _as_bool(meta.get("enabled"), True),
        "read_only": read_only if builtin else _as_bool(meta.get("read_only"), read_only),
        "roles": _as_list(meta.get("roles")) if "roles" in meta else list(
            (builtin or {}).get("roles") or []
        ),
    }
    return final_name, _render(out_meta, body, _TOOL_FIELDS)


def create_asset(
    asset_type: str,
    name: str,
    content: str,
    root: Path | None = None,
) -> dict[str, Any]:
    ensure_defaults(root)
    folder = _folder(asset_type, root)
    if asset_type == ROLE_FOLDER:
        final_name, normalized = _normalize_role(content, name)
    else:
        builtin = CATALOG_BY_NAME.get(name)
        if builtin and name not in _deleted_tools(root):
            raise FileExistsError(f"工具已存在：{name}")
        final_name, normalized = _normalize_tool(content, name)
    path = folder / f"{final_name}.md"
    if path.exists():
        raise FileExistsError(f"{'角色' if asset_type == ROLE_FOLDER else '工具'}已存在：{final_name}")
    folder.mkdir(parents=True, exist_ok=True)
    _write_text(path, normalized)
    if asset_type == TOOL_FOLDER:
        _set_deleted_tool(final_name, False, root)
    return get_asset(asset_type, final_name, root)


def update_asset(
    asset_type: str,
    name: str,
    content: str,
    root: Path | None = None,
) -> dict[str, Any]:
    ensure_defaults(root)
    path = _asset_path(asset_type, name, root)
    existing = _summary(asset_type, name, path, root)
    if asset_type == ROLE_FOLDER:
        final_name, normalized = _normalize_role(content, name)
    else:
        final_name, normalized = _normalize_tool(content, name, existing=existing)
    if final_name != name:
        raise ValueError("更新时不能改文件名；请新建再用或直接改 name 字段前先确认")
    backup = path.parent / f"{path.name}.bak"
    backup.write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
    _write_text(path, normalized)
    return get_asset(asset_type, name, root)


def _trash_file(path: Path) -> Path:
    trash = path.parent / ".trash"
    trash.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    target = trash / f"{path.stem}-{stamp}{path.suffix}"
    seq = 1
    while target.exists():
        target = trash / f"{path.stem}-{stamp}-{seq}{path.suffix}"
        seq += 1
    shutil.move(str(path), str(target))
    return target


def delete_asset(asset_type: str, name: str, root: Path | None = None) -> dict[str, Any]:
    ensure_defaults(root)
    path = _asset_path(asset_type, name, root)
    archived = _trash_file(path)
    if asset_type == TOOL_FOLDER:
        _set_deleted_tool(name, True, root)
    return {
        "ok": True,
        "name": name,
        "asset_type": asset_type,
        "archived": _relative(archived, root),
    }


# --------------------------------------------------------------------------
# Runtime policy helpers
# --------------------------------------------------------------------------

def _tombstone_path(root: Path | None = None) -> Path:
    return assets_root(root) / _TOMBSTONE_FILE


def _deleted_tools(root: Path | None = None) -> set[str]:
    path = _tombstone_path(root)
    if not path.is_file():
        return set()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return {str(x) for x in raw if str(x)}
    except (ValueError, TypeError, OSError):
        return set()


def _set_deleted_tool(name: str, deleted: bool, root: Path | None = None) -> None:
    items = _deleted_tools(root)
    if deleted:
        items.add(name)
    else:
        items.discard(name)
    path = _tombstone_path(root)
    try:
        path.write_text(json.dumps(sorted(items), ensure_ascii=False) + "\n", encoding="utf-8")
    except OSError:
        pass


def tool_configs(root: Path | None = None) -> dict[str, dict[str, Any]]:
    ensure_defaults(root)
    deleted = _deleted_tools(root)
    configs: dict[str, dict[str, Any]] = {}
    for row in TOOL_CATALOG:
        name = row["name"]
        if name in deleted:
            configs[name] = {**row, "kind": "builtin", "enabled": False, "deleted": True, "body": ""}
        else:
            configs[name] = {**row, "kind": "builtin", "enabled": True, "deleted": False, "body": row.get("body") or ""}
    tools_dir = _folder(TOOL_FOLDER, root)
    if tools_dir.exists():
        for path in sorted(tools_dir.glob("*.md")):
            if not path.is_file():
                continue
            try:
                text = path.read_text(encoding="utf-8")
                split = _split_frontmatter(text)
                meta, body = (_parse_meta(split[0]), split[1]) if split else ({}, text)
            except (OSError, ValueError):
                continue
            name = path.stem
            if name in deleted:
                continue
            default = CATALOG_BY_NAME.get(name) or {}
            kind = meta.get("kind") or ("builtin" if default else "prompt")
            if default:
                kind = "builtin"
            configs[name] = {
                "name": name,
                "title": meta.get("title") or default.get("title") or name,
                "description": meta.get("description") or default.get("description") or "",
                "category": meta.get("category") or default.get("category") or "自定义",
                "kind": kind,
                "enabled": _as_bool(meta.get("enabled"), True),
                "read_only": _as_bool(meta.get("read_only"), bool(default.get("read_only", True))),
                "roles": _as_list(meta.get("roles")) if "roles" in meta else list(default.get("roles") or []),
                "body": body.strip(),
                "deleted": False,
            }
    return configs


def tool_config(name: str, root: Path | None = None) -> dict[str, Any] | None:
    return tool_configs(root).get(name)


def is_tool_enabled(name: str, root: Path | None = None) -> bool:
    configs = tool_configs(root)
    if name in configs:
        return bool(configs[name].get("enabled")) and not configs[name].get("deleted")
    return True


def enabled_roles(root: Path | None = None) -> list[dict[str, Any]]:
    return [r for r in list_assets(ROLE_FOLDER, root) if r.get("enabled", True)]


def catalog_for_prompt(root: Path | None = None) -> str:
    roles = enabled_roles(root)
    configs = tool_configs(root)
    lines: list[str] = ["可用专职角色（按任务切换；先用 read_role(name) 读取完整职责再照做）："]
    if roles:
        for r in roles:
            tools = "、".join(r.get("tools") or []) or "—"
            lines.append(
                f"- {r['name']}（{r.get('stage') or '通用'}）：{r.get('description') or ''}"
                f"｜主要工具：{tools}"
            )
    else:
        lines.append("- 暂无启用的角色（可在后台管理界面新建/启用）")
    custom = [
        c for c in configs.values()
        if c.get("kind") == "prompt" and c.get("enabled") and not c.get("deleted")
    ]
    lines.append("")
    lines.append("自定义流程工具（提示词模板，不执行代码；需要时先 read_tool_def(name) 读取完整流程，再用内置工具执行）：")
    if custom:
        for c in sorted(custom, key=lambda x: x["name"]):
            lines.append(f"- {c['name']}（{c.get('title') or c['name']}）：{c.get('description') or ''}")
    else:
        lines.append("- 暂无（可在后台「工具」里新建）")
    return "\n".join(lines)
