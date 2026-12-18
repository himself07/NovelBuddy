"""File-backed story tracking and writing guards for drafts.

Inspired by Oh Story's tracking state protocol: a single JSON source of truth
under ``追踪/追踪状态.json`` plus derived Markdown views (context card,
foreshadowing, character states, author-truth / reader-known timelines) and
pre/post-write checks that keep long serialized novels coherent.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from . import workspace

TRACKING_DIR = "追踪"
STATE_FILENAME = "追踪状态.json"
STATE_REL_PATH = f"{TRACKING_DIR}/{STATE_FILENAME}"

DERIVED_FILES = (
    "上下文.md",
    "伏笔.md",
    "角色状态.md",
    "作者真相.md",
    "读者已知.md",
)

REVEAL_STATUSES = ("未揭示", "部分揭示", "已揭示")
DEFAULT_POSITION = {
    "volume": "第一卷",
    "volume_start_chapter": 1,
    "story_time": "",
    "scene": "",
}
SNAPSHOT_FIELDS = (
    "identity", "location", "goal", "state",
    "abilities_resources", "relationships", "knowledge", "open_threads",
)
LIST_SNAPSHOT_FIELDS = (
    "abilities_resources", "relationships", "knowledge", "open_threads",
)

CN_NUM_RE = re.compile(r"^[零〇一二三四五六七八九十百千万两]+$")
CHAPTER_TOKEN_RE = re.compile(
    r"第\s*([0-9]+|[零〇一二三四五六七八九十百千万两]+)\s*章"
)
CHAPTER_RANGE_RE = re.compile(
    r"第\s*([0-9]+|[零〇一二三四五六七八九十百千万两]+)\s*章?"
    r"\s*[-—–~～至到]\s*(?:第\s*)?"
    r"([0-9]+|[零〇一二三四五六七八九十百千万两]+)\s*章"
)


# --------------------------------------------------------------------------
# State storage
# --------------------------------------------------------------------------

def new_state(book_title: str = "") -> dict[str, Any]:
    return {
        "schema_version": 1,
        "book_title": book_title,
        "last_chapter": 0,
        "updated_at": "",
        "context": {
            "position": dict(DEFAULT_POSITION),
            "long_term_constraints": [],
            "active_character_names": [],
            "continuity_risks": [],
            "recent_chapters": [],
            "next_chapter_commitments": [],
        },
        "character_snapshots": {},
        "foreshadow": [],
        "timeline_events": [],
        "chapter_records": {},
    }


def _list_str(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        return [str(x).strip() for x in value if str(x).strip()]
    text = str(value).strip()
    return [text] if text else []


def _int_or_none(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _normalize_snapshot(raw: Any) -> dict[str, Any]:
    raw = raw if isinstance(raw, dict) else {}
    snap: dict[str, Any] = {}
    for field in SNAPSHOT_FIELDS:
        if field in LIST_SNAPSHOT_FIELDS:
            snap[field] = _list_str(raw.get(field))
        else:
            snap[field] = str(raw.get(field) or "").strip()
    return snap


def normalize_state(raw: Any) -> dict[str, Any]:
    raw = raw if isinstance(raw, dict) else {}
    state = new_state(str(raw.get("book_title") or ""))
    state["schema_version"] = 1
    state["last_chapter"] = max(0, _int_or_none(raw.get("last_chapter")) or 0)
    state["updated_at"] = str(raw.get("updated_at") or "")

    raw_ctx = raw.get("context") if isinstance(raw.get("context"), dict) else {}
    ctx = state["context"]
    pos = raw_ctx.get("position") if isinstance(raw_ctx.get("position"), dict) else {}
    ctx["position"] = {
        "volume": str(pos.get("volume") or DEFAULT_POSITION["volume"]),
        "volume_start_chapter": _int_or_none(pos.get("volume_start_chapter"))
        or DEFAULT_POSITION["volume_start_chapter"],
        "story_time": str(pos.get("story_time") or ""),
        "scene": str(pos.get("scene") or ""),
    }
    for key in ("long_term_constraints", "active_character_names",
                "continuity_risks", "next_chapter_commitments"):
        ctx[key] = _list_str(raw_ctx.get(key))
    recent = raw_ctx.get("recent_chapters")
    ctx["recent_chapters"] = []
    if isinstance(recent, list):
        for item in recent:
            if isinstance(item, dict) and _int_or_none(item.get("chapter")):
                ctx["recent_chapters"].append({
                    "chapter": int(item["chapter"]),
                    "summary": str(item.get("summary") or "").strip(),
                })

    snaps = raw.get("character_snapshots")
    if isinstance(snaps, dict):
        for name, snap in snaps.items():
            key = str(name).strip()
            if key:
                state["character_snapshots"][key] = _normalize_snapshot(snap)

    foreshadow = raw.get("foreshadow")
    if isinstance(foreshadow, list):
        for item in foreshadow:
            if not isinstance(item, dict):
                continue
            state["foreshadow"].append({
                "id": str(item.get("id") or "").strip(),
                "summary": str(item.get("summary") or "").strip(),
                "planted_chapter": _int_or_none(item.get("planted_chapter")),
                "planned_resolution_chapter": _int_or_none(
                    item.get("planned_resolution_chapter")
                ),
                "status": str(item.get("status") or "已埋").strip(),
                "importance": str(item.get("importance") or "中").strip(),
                "notes": str(item.get("notes") or "").strip(),
            })

    events = raw.get("timeline_events")
    if isinstance(events, list):
        for item in events:
            if not isinstance(item, dict):
                continue
            reveal_status = str(item.get("reveal_status") or "已揭示").strip()
            if reveal_status not in REVEAL_STATUSES:
                reveal_status = "已揭示"
            reveal_chapter = _int_or_none(item.get("reveal_chapter"))
            if reveal_status == "未揭示":
                reveal_chapter = None
            state["timeline_events"].append({
                "id": str(item.get("id") or "").strip(),
                "chapter": _int_or_none(item.get("chapter")),
                "story_time": str(item.get("story_time") or "").strip(),
                "objective_fact": str(item.get("objective_fact") or "").strip(),
                "reader_knowledge": str(item.get("reader_knowledge") or "").strip(),
                "reveal_status": reveal_status,
                "reveal_chapter": reveal_chapter,
                "characters": _list_str(item.get("characters")),
            })

    records = raw.get("chapter_records")
    if isinstance(records, dict):
        for key, rec in records.items():
            num = _int_or_none(key)
            if not num or num < 1 or not isinstance(rec, dict):
                continue
            state["chapter_records"][str(num)] = {
                "title": str(rec.get("title") or "").strip(),
                "summary": str(rec.get("summary") or "").strip(),
                "result": str(rec.get("result") or "").strip(),
                "body_sha256": str(rec.get("body_sha256") or "").strip(),
                "updated_at": str(rec.get("updated_at") or "").strip(),
                "character_changes": rec.get("character_changes")
                if isinstance(rec.get("character_changes"), list) else [],
                "constraints": _list_str(rec.get("constraints")),
                "next_chapter_commitments": _list_str(
                    rec.get("next_chapter_commitments")
                ),
            }

    _assign_missing_ids(state)
    _refresh_recent(state)
    return state


def _assign_missing_ids(state: dict[str, Any]) -> None:
    for prefix, rows in (("F", state["foreshadow"]), ("E", state["timeline_events"])):
        used = {r.get("id") for r in rows if r.get("id")}
        used_nums = []
        for rid in used:
            m = re.match(rf"^{prefix}(\d+)$", str(rid))
            if m:
                used_nums.append(int(m.group(1)))
        next_num = max(used_nums, default=0) + 1
        for row in rows:
            if row.get("id"):
                continue
            while f"{prefix}{next_num:03d}" in used:
                next_num += 1
            row["id"] = f"{prefix}{next_num:03d}"
            used.add(row["id"])
            next_num += 1


def _next_id(rows: list[dict[str, Any]], prefix: str) -> str:
    nums = []
    for row in rows:
        m = re.match(rf"^{prefix}(\d+)$", str(row.get("id") or ""))
        if m:
            nums.append(int(m.group(1)))
    return f"{prefix}{max(nums, default=0) + 1:03d}"


def _refresh_recent(state: dict[str, Any]) -> None:
    records = state.get("chapter_records") or {}
    nums = sorted(int(k) for k in records if str(k).isdigit())[-3:]
    state["context"]["recent_chapters"] = [
        {
            "chapter": n,
            "summary": str(records.get(str(n), {}).get("summary") or ""),
        }
        for n in nums
        if str(records.get(str(n), {}).get("summary") or "").strip()
    ]


def _now() -> str:
    from . import db

    return db.now()


def state_path(novel_id: str) -> Path:
    return workspace.novel_dir(novel_id) / TRACKING_DIR / STATE_FILENAME


def _lookup_book_title(novel_id: str) -> str:
    try:
        from . import db

        with db.db() as conn:
            row = conn.execute(
                "SELECT title FROM novels WHERE id=?", (novel_id,)
            ).fetchone()
        return str(row["title"]) if row else ""
    except Exception:
        return ""


def _load_raw_state(novel_id: str) -> dict[str, Any]:
    path = state_path(novel_id)
    if not path.exists():
        return {"status": "missing", "data": None}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"status": "corrupt", "data": None}
    if not isinstance(raw, dict):
        return {"status": "corrupt", "data": None}
    return {"status": "ok", "data": raw}


def _write_text_if_changed(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        try:
            if path.read_text(encoding="utf-8") == text:
                return
        except OSError:
            pass
    path.write_text(text, encoding="utf-8")


def _derive_views(state: dict[str, Any]) -> dict[str, str]:
    ctx = state["context"]
    pos = ctx["position"]
    lines: list[str] = [
        "# 续写上下文",
        "",
        "> 由 追踪/追踪状态.json 自动生成；更新请用 update_story_tracking，不要手改派生文件。",
        "",
        "## 当前位置",
        f"- 卷：{pos.get('volume') or '未定'}（起始第{pos.get('volume_start_chapter') or 1}章）",
        f"- 故事内时间：{pos.get('story_time') or '未定'}",
        f"- 场景：{pos.get('scene') or '未定'}",
        "",
        "## 长期约束",
    ]
    constraints = ctx.get("long_term_constraints") or []
    lines.extend([f"- {c}" for c in constraints] or ["- 暂无"])
    lines.extend(["", "## 核心角色状态"])
    active_names = ctx.get("active_character_names") or []
    snaps = state.get("character_snapshots") or {}
    names = [n for n in active_names if n in snaps] or list(snaps.keys())
    if not names:
        lines.append("- 暂无")
    for name in names[:20]:
        s = snaps[name]
        pieces = []
        for label, key in (
            ("身份", "identity"), ("位置", "location"), ("目标", "goal"),
            ("状态", "state"),
        ):
            if s.get(key):
                pieces.append(f"{label}：{s[key]}")
        for label, key in (
            ("能力/资源", "abilities_resources"), ("关系", "relationships"),
            ("已知", "knowledge"), ("未结", "open_threads"),
        ):
            if s.get(key):
                pieces.append(f"{label}：{'、'.join(s[key])}")
        lines.append(f"- {name}：" + "；".join(pieces))
    lines.extend(["", "## 活跃伏笔"])
    open_f = [
        f for f in state.get("foreshadow") or []
        if not _is_resolved(f.get("status"))
    ]
    if not open_f:
        lines.append("- 暂无")
    for f in open_f:
        planned = f.get("planned_resolution_chapter")
        plan_txt = f"计划第{planned}章回收" if planned else "回收计划未定"
        lines.append(
            f"- {f.get('id')} [{'/'.join(filter(None, [f.get('status'), f.get('importance')]))}] "
            f"{f.get('summary') or ''}（埋于第{f.get('planted_chapter') or '?'}章；{plan_txt}）"
        )
    lines.extend(["", "## 近三章速记"])
    recent = ctx.get("recent_chapters") or []
    lines.extend(
        [f"- 第{r['chapter']}章：{r['summary']}" for r in recent] or ["- 暂无"]
    )
    lines.extend(["", "## 下一章承诺"])
    commitments = ctx.get("next_chapter_commitments") or []
    lines.extend([f"- {c}" for c in commitments] or ["- 暂无"])
    lines.extend(["", "## 连贯性风险"])
    risks = ctx.get("continuity_risks") or []
    lines.extend([f"- {r}" for r in risks] or ["- 暂无"])
    context_md = "\n".join(lines) + "\n"
    if len(context_md) > 65536:
        context_md = context_md[:65500].rstrip() + "\n…（已截断）\n"

    f_lines = [
        "# 伏笔", "",
        "| ID | 内容 | 埋下章节 | 计划回收 | 状态 | 重要度 |",
        "|---|---|---|---|---|---|",
    ]
    for f in state.get("foreshadow") or []:
        f_lines.append(
            f"| {f.get('id')} | {f.get('summary') or ''} | "
            f"{f.get('planted_chapter') if f.get('planted_chapter') is not None else '—'} | "
            f"{f.get('planned_resolution_chapter') if f.get('planned_resolution_chapter') is not None else '—'} | "
            f"{f.get('status') or '已埋'} | {f.get('importance') or '中'} |"
        )
    foreshadow_md = "\n".join(f_lines) + "\n"

    c_lines = ["# 角色状态", ""]
    if not snaps:
        c_lines.append("- 暂无")
    for name, s in snaps.items():
        c_lines.append(f"## {name}")
        for label, key in (
            ("身份", "identity"), ("位置", "location"), ("目标", "goal"),
            ("状态", "state"), ("能力/资源", "abilities_resources"),
            ("关系", "relationships"), ("已知", "knowledge"),
            ("未结", "open_threads"),
        ):
            value = s.get(key)
            if isinstance(value, list):
                value = "、".join(value)
            if value:
                c_lines.append(f"- {label}：{value}")
        c_lines.append("")
    characters_md = "\n".join(c_lines).rstrip() + "\n"

    events = sorted(
        state.get("timeline_events") or [],
        key=lambda e: (
            e.get("chapter") or 0,
            e.get("reveal_chapter") or 0,
            e.get("id") or "",
        ),
    )
    truth_lines = ["# 作者真相（完整时间线）", ""]
    if not events:
        truth_lines.append("- 暂无")
    for e in events:
        ch = f"第{e['chapter']}章" if e.get("chapter") else "章号待定"
        when = f"｜{e['story_time']}" if e.get("story_time") else ""
        truth_lines.append(
            f"- [{ch}{when}｜{e.get('reveal_status') or '已揭示'}] "
            f"{e.get('objective_fact') or ''}"
            + (f"（涉及：{'、'.join(e['characters'])}）" if e.get("characters") else "")
        )
    truth_md = "\n".join(truth_lines) + "\n"

    reader_lines = ["# 读者已知（截至当前进度）", ""]
    revealed = [e for e in events if e.get("reveal_status") != "未揭示"]
    if not revealed:
        reader_lines.append("- 暂无已揭示信息")
    for e in revealed:
        ch = f"第{e.get('reveal_chapter') or e.get('chapter') or '?'}章"
        note = "部分揭示" if e.get("reveal_status") == "部分揭示" else "已揭示"
        fact = e.get("reader_knowledge") or e.get("objective_fact") or ""
        reader_lines.append(f"- [{ch}｜{note}] {fact}")
    hidden_count = len(events) - len(revealed)
    if hidden_count > 0:
        reader_lines.append("")
        reader_lines.append(f"> 另有 {hidden_count} 条未揭示信息只记录在作者真相中，正文不得提前泄露。")
    reader_md = "\n".join(reader_lines) + "\n"

    return {
        "上下文.md": context_md,
        "伏笔.md": foreshadow_md,
        "角色状态.md": characters_md,
        "作者真相.md": truth_md,
        "读者已知.md": reader_md,
    }


def _is_resolved(status: Any) -> bool:
    text = str(status or "")
    return any(token in text for token in ("已回收", "已收线", "已解决", "closed", "done"))


def _persist_state(novel_id: str, state: dict[str, Any], *, touch_time: bool = False) -> dict[str, Any]:
    state = normalize_state(state)
    if touch_time:
        state["updated_at"] = _now()
    base = workspace.novel_dir(novel_id) / TRACKING_DIR
    base.mkdir(parents=True, exist_ok=True)
    text = json.dumps(state, ensure_ascii=False, indent=2) + "\n"
    _write_text_if_changed(base / STATE_FILENAME, text)
    for name, content in _derive_views(state).items():
        _write_text_if_changed(base / name, content)
    return state


def ensure_tracking(novel_id: str) -> dict[str, Any]:
    """Load tracking state, creating an empty baseline and derived views if absent."""
    raw = _load_raw_state(novel_id)
    if raw["status"] == "ok":
        state = normalize_state(raw["data"])
        # Repair missing derived views without rewriting user-edited state unless needed.
        base = workspace.novel_dir(novel_id) / TRACKING_DIR
        base.mkdir(parents=True, exist_ok=True)
        for name, content in _derive_views(state).items():
            target = base / name
            if not target.exists():
                _write_text_if_changed(target, content)
        return state
    base = workspace.novel_dir(novel_id) / TRACKING_DIR
    base.mkdir(parents=True, exist_ok=True)
    if raw["status"] == "corrupt":
        # Preserve the damaged file for recovery and do NOT silently overwrite it.
        backup = base / (STATE_FILENAME + ".corrupt.bak")
        if not backup.exists():
            try:
                backup.write_text(state_path(novel_id).read_text(encoding="utf-8"), encoding="utf-8")
            except OSError:
                pass
        return new_state(_lookup_book_title(novel_id))
    state = new_state(_lookup_book_title(novel_id))
    return _persist_state(novel_id, state, touch_time=True)


def get_state(novel_id: str) -> dict[str, Any]:
    return ensure_tracking(novel_id)


def save_state(novel_id: str, state: dict[str, Any]) -> dict[str, Any]:
    return _persist_state(novel_id, state, touch_time=True)


# --------------------------------------------------------------------------
# Chapter/outline helpers
# --------------------------------------------------------------------------

def _chapter_entries(novel_id: str, files: dict[str, str] | None = None) -> list[dict[str, Any]]:
    if files is not None:
        paths = sorted(
            (p for p in files if p.startswith("章节/") and p.endswith(".md")),
            key=workspace._sort_key,
        )
        entries = []
        for idx, path in enumerate(paths):
            title = path.split("/", 1)[1].rsplit(".md", 1)[0]
            num = workspace.chapter_number(title)
            if num is None:
                num = idx + 1
            entries.append({
                "number": num, "title": title, "path": path,
                "text": files.get(path, ""),
            })
        return entries
    entries = []
    for idx, ch in enumerate(workspace.list_chapters(novel_id)):
        title = ch.get("title") or ""
        num = workspace.chapter_number(title)
        if num is None:
            num = idx + 1
        try:
            text = workspace.read_file(novel_id, ch["path"])
        except (FileNotFoundError, ValueError):
            text = ""
        entries.append({
            "number": num, "title": title, "path": ch["path"], "text": text,
        })
    return entries


def _sha(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def _file_text(novel_id: str, files: dict[str, str] | None, rel: str) -> str:
    if files is not None and rel in files:
        return files[rel]
    try:
        return workspace.read_file(novel_id, rel)
    except (FileNotFoundError, ValueError):
        return ""


def _token_to_int(token: str) -> int | None:
    token = (token or "").strip()
    if not token:
        return None
    if token.isdigit():
        return int(token)
    if CN_NUM_RE.match(token):
        value = workspace._cn_to_int(token)
        return value or None
    return None


def _chapters_in_line(line: str) -> list[int]:
    nums: set[int] = set()
    for m in CHAPTER_RANGE_RE.finditer(line):
        a, b = _token_to_int(m.group(1)), _token_to_int(m.group(2))
        if a and b and b >= a:
            nums.update(range(a, b + 1))
    cleaned = CHAPTER_RANGE_RE.sub(" ", line)
    for m in CHAPTER_TOKEN_RE.finditer(cleaned):
        n = _token_to_int(m.group(1))
        if n:
            nums.add(n)
    return sorted(nums)


def _outline_line_filled(line: str) -> bool:
    s = (line or "").strip()
    if not s or s.startswith("#") or s.startswith(">"):
        return False
    s = re.sub(r"^[-*+]\s+", "", s)
    s = re.sub(r"^\d+[.、)]\s*", "", s)
    s = CHAPTER_RANGE_RE.sub(" ", s)
    s = CHAPTER_TOKEN_RE.sub(" ", s)
    s = s.strip(" |｜-—–—\t")
    if not s:
        return False
    if "：" in s or ":" in s:
        after = re.split(r"[:：]", s, maxsplit=1)[1].strip(" |｜\t")
        if not after or after in ("—", "-", "待定", "略", "……"):
            return False
    return bool(re.search(r"[\w一-鿿]{2,}", s))


def _outline_body_filled(lines: list[str]) -> bool:
    return any(_outline_line_filled(line) for line in lines)


def parse_outline_coverage(text: str) -> dict[int, bool]:
    """Map chapter number -> whether its outline section has real content."""
    text = text or ""
    sections: list[dict[str, Any]] = []
    current = {"title": "", "lines": []}
    for line in text.splitlines():
        if re.match(r"^\s*#{1,6}\s+", line):
            if current["title"] or current["lines"]:
                sections.append(current)
            current = {"title": line, "lines": []}
        else:
            current["lines"].append(line)
    if current["title"] or current["lines"]:
        sections.append(current)

    coverage: dict[int, bool] = {}
    for sec in sections:
        head_nums = _chapters_in_line(sec["title"])
        if head_nums:
            filled = _outline_body_filled(sec["lines"])
            # Heading-only text isn't a real outline; body must carry details.
            for n in head_nums:
                coverage[n] = coverage.get(n, False) or filled
            continue
        # Preamble or non-chapter section: scan lines for inline chapter plans.
        for line in sec["lines"]:
            nums = _chapters_in_line(line)
            if not nums:
                continue
            filled = _outline_line_filled(line)
            for n in nums:
                coverage[n] = coverage.get(n, False) or filled
    return coverage


# --------------------------------------------------------------------------
# Pre-write guard
# --------------------------------------------------------------------------

def pre_write_check(
    novel_id: str,
    chapter: int | None = None,
    files: dict[str, str] | None = None,
) -> dict[str, Any]:
    raw = _load_raw_state(novel_id)
    state = ensure_tracking(novel_id)
    entries = _chapter_entries(novel_id, files)
    existing_nums = sorted({e["number"] for e in entries if e["number"]})
    if chapter and int(chapter) > 0:
        target = int(chapter)
    else:
        target = (max(existing_nums) + 1) if existing_nums else 1

    blocking: list[str] = []
    warnings: list[str] = []
    suggestions: list[str] = []

    if raw["status"] == "corrupt":
        blocking.append("追踪/追踪状态.json 格式损坏；先修复或重新初始化追踪，再继续写作。")
        suggestions.append("检查追踪文件，或用 update_story_tracking 按当前章节重新入账。")

    outline_text = _file_text(novel_id, files, "构思/章节细纲.md")
    coverage = parse_outline_coverage(outline_text)
    if not coverage.get(target, False):
        blocking.append(
            f"第{target}章缺少可执行的章节细纲（构思/章节细纲.md）："
            "需写清目标/阻碍/结果/代价、主爽点、章尾钩与出场人物。"
        )
        suggestions.append("先按「大纲规划」补第目标章细纲，可单章或写区间细纲，再开始写正文。")

    records = state.get("chapter_records") or {}
    last_chapter = int(state.get("last_chapter") or 0)
    latest_existing = max(existing_nums) if existing_nums else 0
    if latest_existing > last_chapter:
        missing = [
            n for n in existing_nums
            if n > last_chapter or str(n) not in records
            or not str(records[str(n)].get("summary") or "").strip()
        ]
        if missing:
            warnings.append(
                f"第{missing[0]}章尚未入账（last_chapter={last_chapter}，正文已到第{latest_existing}章）。"
                "建议先补齐章节摘要、伏笔、时间线与角色状态，再写下一章。"
            )
    elif last_chapter and target > last_chapter + 1:
        warnings.append(
            f"第{last_chapter + 1}章尚未入账，当前目标是第{target}章；先补齐中间章节追踪。"
        )

    for entry in entries:
        rec = records.get(str(entry["number"]))
        if rec and rec.get("body_sha256") and rec["body_sha256"] != _sha(entry["text"]):
            warnings.append(
                f"第{entry['number']}章正文在追踪入账后被修改过，摘要/伏笔/时间线可能过期；"
                "请重新更新追踪。"
            )

    if latest_existing and str(latest_existing) in records:
        rec = records.get(str(latest_existing)) or {}
        if not str(rec.get("summary") or "").strip():
            warnings.append(f"第{latest_existing}章追踪缺少摘要。")

    for item in state.get("foreshadow") or []:
        planned = item.get("planned_resolution_chapter")
        if planned and not _is_resolved(item.get("status")) and int(planned) < target:
            warnings.append(
                f"伏笔 {item.get('id')}「{item.get('summary') or ''}」计划第{planned}章回收，"
                f"现已到第{target}章仍未回收。"
            )

    snap_names = set(state.get("character_snapshots") or {})
    missing_chars = [
        n for n in (state["context"].get("active_character_names") or [])
        if n not in snap_names
    ]
    if missing_chars:
        warnings.append("活跃角色缺少状态快照：" + "、".join(missing_chars))

    if not _outline_body_filled(_file_text(novel_id, files, "构思/作品大纲.md").splitlines()):
        suggestions.append("构思/作品大纲.md 还是空模板，建议先补齐一句话故事、主线与分卷。")

    status = "block" if blocking else ("warn" if warnings else "ok")
    return {
        "novel_id": novel_id,
        "chapter": target,
        "status": status,
        "blocking": blocking,
        "warnings": warnings,
        "suggestions": suggestions,
        "outline_coverage": sorted(k for k, ok in coverage.items() if ok),
        "status_card": _derive_views(state)["上下文.md"],
        "next_chapter_commitments": list(
            state["context"].get("next_chapter_commitments") or []
        ),
        "active_foreshadow": [
            f for f in state.get("foreshadow") or []
            if not _is_resolved(f.get("status"))
        ],
        "there_are_unaccounted_chapters": latest_existing > last_chapter,
    }


# --------------------------------------------------------------------------
# Post-write checks
# --------------------------------------------------------------------------

META_TERMS_RE = re.compile(
    r"本章(?:目标|冲突|任务|功能|钩子)?|上一章|下一章|章节细纲|卷纲|细纲|"
    r"作品大纲|大纲要求|爽点设计|桥段卡|故事卡|人设卡|情绪曲线|剧情节点|"
    r"读者留存|黄金三章|写作计划|伏笔(?:埋设|回收)|核心卖点"
)
TELL_EMOTION_RE = re.compile(
    r"(?:他|她|我)(?:感到|觉得)(?:一阵|十分|非常|有些)?(?:愤怒|悲伤|恐惧|震惊|痛苦|绝望|开心|难过)"
    r"|心中(?:充满|涌起)|无比(?:愤怒|悲伤|震惊|痛苦)|不禁|猛地|狠狠地|瞬间"
    r"|瞳孔骤缩|嘴角(?:微微)?上扬"
)
AI_CONNECTOR_RE = re.compile(
    r"总而言之|综上所述|与此同时|不仅如此|值得一提的是|然而，|因此，|首先，.*其次"
)
ASCII_ELLIPSIS_RE = re.compile(r"(?<!\.)\.\.\.(?!\.)")


def _issue(kind: str, severity: str, title: str, advice: str,
           snippet: str = "", position: int = 0) -> dict[str, Any]:
    return {
        "kind": kind,
        "severity": severity,
        "title": title,
        "advice": advice,
        "snippet": snippet[:80],
        "position": position,
    }


def check_chapter_text(text: str, chapter: int = 0) -> dict[str, Any]:
    text = text or ""
    issues: list[dict[str, Any]] = []
    stripped = text.strip()
    if not stripped:
        issues.append(_issue(
            "empty", "block", "章节正文为空",
            "先写正文或用 list_chapters 确认章节文件。",
        ))
        return {
            "chapter": chapter, "status": "block", "issues": issues,
            "blocking": [issues[0]["title"]], "warnings": [],
            "stats": {"chars": 0, "paragraphs": 0, "dialogue_ratio": 0.0},
        }

    last = stripped[-1]
    terminal = "。！？!?…」』”’）)】~～\"'"
    if last not in terminal:
        tail = stripped.splitlines()[-1][-40:]
        issues.append(_issue(
            "truncated_ending", "block", "章末疑似半截断章",
            "最后一句话没有收束，检查是否截断、漏写结尾或停在半句；用完整动作/信息卡断。",
            tail, max(0, len(stripped) - len(tail)),
        ))
    elif last in "，、；：,;:—":
        tail = stripped.splitlines()[-1][-40:]
        issues.append(_issue(
            "truncated_ending", "block", "章末停在逗号/破折号处",
            "补完这一句，或把悬念落到一个完整动作/信息上。",
            tail, max(0, len(stripped) - len(tail)),
        ))

    if text.count("“") != text.count("”"):
        issues.append(_issue(
            "quote_unbalanced", "warn", "中文双引号数量不匹配",
            "检查漏掉的“或”，保持对话引号成对。",
            f"“×{text.count('“')} / ”×{text.count('”')}",
        ))
    if text.count("「") != text.count("」"):
        issues.append(_issue(
            "quote_unbalanced", "warn", "直角引号数量不匹配",
            "检查「」是否成对；简体网文通常统一用“”。",
            f"「×{text.count('「')} / 」×{text.count('」')}",
        ))

    meta_hits: list[str] = []
    for m in META_TERMS_RE.finditer(text):
        term = m.group(0)
        if term not in meta_hits:
            meta_hits.append(term)
        if len(meta_hits) >= 6:
            break
    for term in meta_hits:
        pos = text.find(term)
        issues.append(_issue(
            "outline_leak", "warn", f"正文疑似漏入大纲/工作词「{term}」",
            "正文里不要出现写给作者看的大纲术语；改成故事里的动作、对话或事实。",
            text[max(0, pos - 12):pos + len(term) + 18], pos,
        ))

    dash_count = text.count("——")
    if dash_count > max(2, len(text) // 1000):
        issues.append(_issue(
            "ai_dash", "warn", f"破折号使用偏多（{dash_count} 处）",
            "能用短句、逗号、句号就别用破折号；一章一两处足够。",
        ))

    m = ASCII_ELLIPSIS_RE.search(text)
    if m:
        issues.append(_issue(
            "punctuation", "warn", "出现英文省略号（...）",
            "中文正文统一用“……”六点省略号。",
            text[max(0, m.start() - 10):m.start() + 16], m.start(),
        ))

    tell_hits = [m.group(0) for m in TELL_EMOTION_RE.finditer(text)]
    if len(tell_hits) >= 2:
        issues.append(_issue(
            "ai_tell", "warn", f"情绪/程度直说与套话偏多（{len(tell_hits)} 处）",
            "把“感到/无比/猛地/瞬间”等换成角色身体反应、动作和潜台词，见「去AI味」。",
            "、".join(dict.fromkeys(tell_hits[:5])),
        ))

    connector_hits = AI_CONNECTOR_RE.findall(text)
    if len(connector_hits) >= 2:
        issues.append(_issue(
            "ai_connector", "warn", "出现模板化连接词/说明腔",
            "删掉“总而言之/与此同时/不仅如此/值得一提的是”等空转连接，直接切下一拍。",
            "、".join(dict.fromkeys(connector_hits[:4])),
        ))

    paragraphs = [p.strip() for p in text.splitlines() if p.strip()]
    long_paras = [p for p in paragraphs if len(p) > 220]
    if long_paras:
        issues.append(_issue(
            "long_paragraph", "warn", f"段落过长（{len(long_paras)} 段超过 220 字）",
            "手机竖屏阅读拆成 2–3 段；动作、对话、反应分拆。",
            long_paras[0][:60], text.find(long_paras[0][:20]),
        ))

    if len(paragraphs) >= 4:
        run = 1
        for prev, cur in zip(paragraphs, paragraphs[1:]):
            if abs(len(prev) - len(cur)) <= 3 and len(cur) >= 10:
                run += 1
                if run >= 4:
                    issues.append(_issue(
                        "ai_uniform_paragraphs", "warn", "连续多段长度过于工整",
                        "打破对称：插入短句、单句成段或对话变速，避免每段像复制粘贴。",
                        cur[:50], text.find(cur[:20]),
                    ))
                    break
            else:
                run = 1

    sentences = re.split(r"[。！？!?…\n]+", text)
    starts: dict[str, int] = {}
    seen_sentences: dict[str, int] = {}
    for s in sentences:
        s = s.strip()
        if len(s) >= 8:
            seen_sentences[s] = seen_sentences.get(s, 0) + 1
        if len(s) >= 6:
            head = s[:4]
            starts[head] = starts.get(head, 0) + 1
    repeated_start = sorted(
        ((k, v) for k, v in starts.items() if v >= 4),
        key=lambda kv: kv[1], reverse=True,
    )
    if repeated_start:
        issues.append(_issue(
            "ai_repetition", "warn",
            f"多句使用相同开头（「{repeated_start[0][0]}」×{repeated_start[0][1]}）",
            "换主语位置、拆短句或改动作承接，避免机械复读句式。",
            repeated_start[0][0],
        ))
    repeat_sentence = sorted(
        ((k, v) for k, v in seen_sentences.items() if v >= 2),
        key=lambda kv: kv[1], reverse=True,
    )
    if repeat_sentence:
        issues.append(_issue(
            "ai_repetition", "warn", "同句重复出现",
            "删掉重复句，或改成有推进的新动作/新信息。",
            repeat_sentence[0][0][:60],
        ))

    blocking = [i["title"] for i in issues if i["severity"] == "block"]
    warnings = [i["title"] for i in issues if i["severity"] == "warn"]
    dialogue_chars = 0
    for m in re.finditer(r"“[^”]*”|「[^」]*」", text):
        dialogue_chars += len(m.group(0))
    return {
        "chapter": chapter,
        "status": "block" if blocking else ("warn" if warnings else "ok"),
        "issues": issues,
        "blocking": blocking,
        "warnings": warnings,
        "stats": {
            "chars": len(text),
            "paragraphs": len(paragraphs),
            "dialogue_ratio": round(dialogue_chars / max(1, len(text)), 2),
        },
    }


def post_write_check(
    novel_id: str,
    chapter: int | None = None,
    text: str | None = None,
    files: dict[str, str] | None = None,
) -> dict[str, Any]:
    entries = _chapter_entries(novel_id, files)
    target_entry = None
    target_no = _int_or_none(chapter) or 0
    if text is None or not str(text).strip():
        if target_no > 0:
            target_entry = next((e for e in entries if e["number"] == target_no), None)
        elif entries:
            target_entry = entries[-1]
        if target_entry:
            text = target_entry["text"]
            target_no = target_entry["number"]
        else:
            text = ""
    report = check_chapter_text(text or "", chapter=target_no)
    report["novel_id"] = novel_id
    report["chapter"] = target_no
    if target_no:
        rec = (ensure_tracking(novel_id).get("chapter_records") or {}).get(str(target_no))
        # A report can note that tracking is already recorded for this chapter.
        report["tracked"] = bool(rec)
    return report


# --------------------------------------------------------------------------
# Tracking updates
# --------------------------------------------------------------------------

def update_tracking(
    novel_id: str,
    chapter: int,
    summary: str = "",
    changes: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Apply a chapter tracking transaction and regenerate derived views."""
    chapter = int(chapter)
    if chapter < 1:
        raise ValueError("chapter 必须是大于等于 1 的章节号")
    changes = changes if isinstance(changes, dict) else {}
    state = ensure_tracking(novel_id)
    raw_ctx = changes.get("context") if isinstance(changes.get("context"), dict) else {}

    ctx = state["context"]
    if isinstance(raw_ctx.get("position"), dict):
        pos = dict(ctx.get("position") or DEFAULT_POSITION)
        pos.update({
            k: raw_ctx["position"][k]
            for k in ("volume", "volume_start_chapter", "story_time", "scene")
            if k in raw_ctx["position"]
        })
        if _int_or_none(pos.get("volume_start_chapter")):
            pos["volume_start_chapter"] = int(pos["volume_start_chapter"])
        else:
            pos["volume_start_chapter"] = 1
        ctx["position"] = pos
    if "long_term_constraints" in raw_ctx:
        ctx["long_term_constraints"] = _list_str(raw_ctx["long_term_constraints"])
    if "active_character_names" in raw_ctx:
        ctx["active_character_names"] = _list_str(raw_ctx["active_character_names"])
    if "continuity_risks" in raw_ctx:
        ctx["continuity_risks"] = _list_str(raw_ctx["continuity_risks"])
    if "next_chapter_commitments" in changes:
        ctx["next_chapter_commitments"] = _list_str(changes["next_chapter_commitments"])
    elif "next_chapter_commitments" in raw_ctx:
        ctx["next_chapter_commitments"] = _list_str(raw_ctx["next_chapter_commitments"])

    # Constraints.
    for c in _list_str(changes.get("constraints")):
        if c not in ctx["long_term_constraints"]:
            ctx["long_term_constraints"].append(c)
    for c in _list_str(changes.get("retired_constraints")):
        ctx["long_term_constraints"] = [
            x for x in ctx["long_term_constraints"] if x != c
        ]

    # Chapter record & body hash.
    entries = _chapter_entries(novel_id)
    entry = next((e for e in entries if e["number"] == chapter), None)
    prev_rec = state["chapter_records"].get(str(chapter)) or {}
    rec = {
        "title": entry["title"] if entry else str(prev_rec.get("title") or ""),
        "summary": (summary or str(prev_rec.get("summary") or "")).strip(),
        "result": str(changes.get("result") or prev_rec.get("result") or "").strip(),
        "body_sha256": _sha(entry["text"]) if entry else str(prev_rec.get("body_sha256") or ""),
        "updated_at": _now(),
        "character_changes": changes.get("character_changes")
        if isinstance(changes.get("character_changes"), list)
        else list(prev_rec.get("character_changes") or []),
        "constraints": _list_str(changes.get("constraints")),
        "next_chapter_commitments": _list_str(
            changes.get("next_chapter_commitments")
            or ctx.get("next_chapter_commitments")
        ),
    }
    state["chapter_records"][str(chapter)] = rec
    state["last_chapter"] = max(int(state.get("last_chapter") or 0), chapter)

    # Foreshadow changes.
    foreshadow = state["foreshadow"]
    for item in changes.get("foreshadow_changes") or []:
        if not isinstance(item, dict):
            continue
        action = str(item.get("action") or "upsert").lower()
        fid = str(item.get("id") or "").strip()
        if action in ("remove", "delete", "retire"):
            if fid:
                state["foreshadow"] = [f for f in foreshadow if f.get("id") != fid]
                foreshadow = state["foreshadow"]
            continue
        if fid and any(f.get("id") == fid for f in foreshadow):
            target = next(f for f in foreshadow if f.get("id") == fid)
        else:
            if not fid:
                fid = _next_id(foreshadow, "F")
            target = {
                "id": fid, "summary": "", "planted_chapter": chapter,
                "planned_resolution_chapter": None, "status": "已埋",
                "importance": "中", "notes": "",
            }
            foreshadow.append(target)
        if "summary" in item:
            target["summary"] = str(item.get("summary") or "").strip()
        if "planted_chapter" in item:
            target["planted_chapter"] = _int_or_none(item.get("planted_chapter")) or chapter
        if "planned_resolution_chapter" in item:
            target["planned_resolution_chapter"] = _int_or_none(
                item.get("planned_resolution_chapter")
            )
        if "status" in item and item.get("status"):
            target["status"] = str(item["status"]).strip()
        if "importance" in item and item.get("importance"):
            target["importance"] = str(item["importance"]).strip()
        if "notes" in item:
            target["notes"] = str(item.get("notes") or "").strip()

    # Timeline events.
    events = state["timeline_events"]
    for item in changes.get("timeline_events") or []:
        if not isinstance(item, dict):
            continue
        action = str(item.get("action") or "upsert").lower()
        eid = str(item.get("id") or "").strip()
        if action in ("remove", "delete"):
            if eid:
                state["timeline_events"] = [e for e in events if e.get("id") != eid]
                events = state["timeline_events"]
            continue
        if eid and any(e.get("id") == eid for e in events):
            target = next(e for e in events if e.get("id") == eid)
        else:
            if not eid:
                eid = _next_id(events, "E")
            target = {
                "id": eid, "chapter": chapter, "story_time": "",
                "objective_fact": "", "reader_knowledge": "",
                "reveal_status": "已揭示", "reveal_chapter": None,
                "characters": [],
            }
            events.append(target)
        if "chapter" in item and _int_or_none(item.get("chapter")):
            target["chapter"] = int(item["chapter"])
        for key in ("story_time", "objective_fact", "reader_knowledge"):
            if key in item:
                target[key] = str(item.get(key) or "").strip()
        if "reveal_status" in item and item.get("reveal_status") in REVEAL_STATUSES:
            target["reveal_status"] = item["reveal_status"]
        if "reveal_chapter" in item:
            target["reveal_chapter"] = _int_or_none(item.get("reveal_chapter"))
        if "characters" in item:
            target["characters"] = _list_str(item.get("characters"))
        if target.get("reveal_status") == "未揭示":
            target["reveal_chapter"] = None

    # Character snapshots.
    snapshots = changes.get("character_snapshots")
    if isinstance(snapshots, dict):
        for name, snap in snapshots.items():
            key = str(name).strip()
            if not key:
                continue
            existing = state["character_snapshots"].get(key) or _normalize_snapshot({})
            merged = _normalize_snapshot({**existing, **(snap if isinstance(snap, dict) else {})})
            state["character_snapshots"][key] = merged

    _refresh_recent(state)
    state = save_state(novel_id, state)
    return {
        "ok": True,
        "chapter": chapter,
        "last_chapter": state["last_chapter"],
        "tracking_path": STATE_REL_PATH,
        "derived_files": [f"{TRACKING_DIR}/{n}" for n in DERIVED_FILES],
        "active_foreshadow": [
            f for f in state["foreshadow"] if not _is_resolved(f.get("status"))
        ],
        "next_chapter_commitments": state["context"]["next_chapter_commitments"],
        "derived": _derive_views(state),
    }


def tracking_summary(novel_id: str) -> dict[str, Any]:
    state = ensure_tracking(novel_id)
    openings = [
        f for f in state["foreshadow"] if not _is_resolved(f.get("status"))
    ]
    return {
        "state": state,
        "state_rel_path": STATE_REL_PATH,
        "derived_files": [f"{TRACKING_DIR}/{n}" for n in DERIVED_FILES],
        "last_chapter": state["last_chapter"],
        "active_foreshadow": openings,
        "open_threads": openings,
    }
