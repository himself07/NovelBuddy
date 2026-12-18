"""Index 构思/记忆 files and select only what the current task needs.

Long novels accumulate hundreds of state lines. Dumping whole files into the
prompt is both expensive and noisy, so we parse every meaningful line into a
record (file, entity, key, chapter, text), then rank by entity mention,
recency, field importance and unresolved threads.
"""

from __future__ import annotations

import re
from typing import Any

CHAPTER_REF = re.compile(r"第\s*(\d+)\s*章")
IMPORTANT_KEYS = (
    "当前地点", "地点", "等级", "实力", "境界", "生死", "立场",
    "目标", "状态", "身份", "持有", "归属", "关系",
)
OPEN_RE = re.compile(r"未回收|未收线|待回收|open", re.I)
DONE_RE = re.compile(r"已回收|已收线|closed", re.I)
ENTITY_SPLIT = re.compile(r"[↔、，,／/]|与|和")


def _meaningful_line(line: str) -> bool:
    s = line.strip()
    if not s or s.startswith("#") or s.startswith(">"):
        return False
    if s.startswith("- ") or s.startswith("* "):
        s = s[2:].strip()
    if not s:
        return False
    if "：" in s:
        _, _, value = s.partition("：")
        if not value.strip():
            return False
    return True


def is_filled(text: str) -> bool:
    """Filled means at least two lines with real values, not template keys."""
    count = sum(1 for line in (text or "").splitlines() if _meaningful_line(line))
    return count >= 2


def _entity_parts(entity: str) -> list[str]:
    parts = []
    for part in ENTITY_SPLIT.split(entity or ""):
        part = part.strip()
        if len(part) >= 2 and not CHAPTER_REF.fullmatch(part):
            parts.append(part)
    return parts


def parse_records(files: dict[str, str]) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for path, text in (files or {}).items():
        if not (path.startswith("构思/") or path.startswith("记忆/")):
            continue
        title = path.split("/", 1)[1].rsplit(".md", 1)[0]

        for line in (text or "").splitlines():
            raw = line.strip()
            if not raw or raw.startswith("#") or raw.startswith(">"):
                continue
            if raw.startswith("- ") or raw.startswith("* "):
                raw = raw[2:].strip()
            if not raw:
                continue

            match = CHAPTER_REF.search(raw)
            chapter = int(match.group(1)) if match else 0
            entity = ""
            key = ""

            if "|" in raw:
                parts = [p.strip() for p in raw.strip("|").split("|")]
                head = parts[0] if parts else ""
                if not CHAPTER_REF.fullmatch(head):
                    entity = head
                key = head
            elif "：" in raw:
                head, _, _value = raw.partition("：")
                head = head.strip()
                key = head
                if path.endswith("人设状态.md") and len(head) <= 8:
                    entity = head
                elif path.endswith("主角状态.md"):
                    entity = "主角"

            if not entity and path.startswith("记忆/") and not path.endswith("伏笔记录.md"):
                entity = re.sub(r"(状态|变化|记录)$", "", title)

            records.append({
                "file": path,
                "title": title,
                "entity": entity,
                "key": key,
                "text": raw,
                "chapter": chapter,
                "open": bool(OPEN_RE.search(raw)) and not DONE_RE.search(raw),
            })
    return records


def _score(record: dict[str, Any], query: str, current_chapter: int) -> int:
    score = 0
    parts = _entity_parts(record.get("entity") or "")
    if parts and any(part in query for part in parts):
        score += 10
    if record.get("key") in IMPORTANT_KEYS:
        score += 4
    chapter = int(record.get("chapter") or 0)
    if current_chapter and chapter:
        if chapter >= current_chapter - 8:
            score += 6
        elif chapter >= current_chapter - 30:
            score += 3
    if record.get("open"):
        score += 5
    return score


def select_records(records: list[dict[str, Any]], query: str,
                   current_chapter: int = 0, budget: int = 2200,
                   limit: int = 40) -> dict[str, Any]:
    query = query or ""
    ranked = sorted(
        records,
        key=lambda r: (_score(r, query, current_chapter), int(r.get("chapter") or 0)),
        reverse=True,
    )
    selected: list[dict[str, Any]] = []
    seen: set[str] = set()
    used = 0
    for record in ranked:
        text = record["text"]
        if text in seen:
            continue
        if used + len(text) + 1 > budget or len(selected) >= limit:
            continue
        seen.add(text)
        selected.append(record)
        used += len(text) + 1

    open_threads = [r for r in records if r.get("open")][:6]
    return {"records": selected, "open_threads": open_threads, "used": used}


def recall(files: dict[str, str], query: str, limit: int = 8) -> list[dict[str, Any]]:
    query = (query or "").strip()
    if not query:
        return []
    matched = []
    for record in parse_records(files):
        parts = _entity_parts(record.get("entity") or "")
        if (parts and any(part in query for part in parts)) \
                or query in record["text"] \
                or (record.get("key") and record["key"] in query):
            matched.append(record)
    ranked = sorted(
        matched,
        key=lambda r: (_score(r, query, 0), int(r.get("chapter") or 0)),
        reverse=True,
    )
    return ranked[: max(1, min(20, limit))]


def _section(text: str, name: str, max_chars: int = 800) -> str:
    lines = (text or "").splitlines()
    out: list[str] = []
    capturing = False
    for line in lines:
        if line.startswith("#"):
            if capturing:
                break
            if name in line:
                capturing = True
                continue
        if capturing and line.strip():
            out.append(line.strip())
            if sum(len(x) + 1 for x in out) > max_chars:
                break
    return "\n".join(out)


def _body(text: str, max_chars: int = 500) -> str:
    lines = []
    for line in (text or "").splitlines():
        s = line.strip()
        if not s or s.startswith("#") or s.startswith(">"):
            continue
        lines.append(s)
        if sum(len(x) + 1 for x in lines) > max_chars:
            break
    return "\n".join(lines)


def _chapter_outline(text: str, chapter_title: str, chapter_no: int,
                     max_chars: int = 800) -> str:
    if not (text or "").strip():
        return ""
    sections: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for line in text.splitlines():
        if line.startswith("##"):
            if current:
                sections.append(current)
            current = {"head": line.strip("# ").strip(), "lines": []}
        elif current is not None:
            current["lines"].append(line)
    if current:
        sections.append(current)

    def matched(section: dict[str, Any]) -> bool:
        head = section["head"]
        if chapter_title and chapter_title in head:
            return True
        return bool(chapter_no and re.search(rf"第\s*{chapter_no}\s*章", head))

    pool = [s for s in sections if matched(s)] or sections[-1:]
    if not pool:
        return ""
    section = pool[0]
    body = "\n".join(l.strip() for l in section["lines"] if l.strip())
    return _clip(f"{section['head']}\n{body}", max_chars)


def _clip(text: str, limit: int) -> str:
    text = (text or "").strip()
    return text if len(text) <= limit else text[:limit].rstrip() + "…"


def _chapter_paths(files: dict[str, str]) -> list[str]:
    def order(path: str) -> tuple[int, int, str]:
        title = path.split("/", 1)[1].rsplit(".md", 1)[0]
        match = CHAPTER_REF.search(title)
        num = int(match.group(1)) if match else None
        return (1 if num is None else 0, num or 0, title)

    return sorted((p for p in files if p.startswith("章节/")), key=order)


def build_novel_context(files: dict[str, str], path: str, query: str,
                        selection: str = "", memory_budget: int = 2200,
                        planning_budget: int = 1500) -> dict[str, Any]:
    files = files or {}
    chapters = _chapter_paths(files)
    current_title = ""
    current_no = 0
    prev_tail = ""

    if path and path in files:
        current_title = path.split("/", 1)[1].rsplit(".md", 1)[0]
        match = CHAPTER_REF.search(current_title)
        current_no = int(match.group(1)) if match else 0
        if path in chapters:
            idx = chapters.index(path)
            if idx > 0:
                prev = files.get(chapters[idx - 1], "").strip()
                prev_tail = prev[-500:] if len(prev) > 500 else prev

    planning: list[dict[str, str]] = []
    outline = files.get("构思/作品大纲.md", "")
    if outline.strip():
        pieces = [
            _section(outline, "一句话故事", 300),
            _section(outline, "主线", 500),
        ]
        content = "\n".join(p for p in pieces if p) or _body(outline, 600)
        planning.append({
            "title": "作品大纲", "path": "构思/作品大纲.md",
            "content": _clip(content, 700),
        })

    detail = files.get("构思/章节细纲.md", "")
    if detail.strip():
        section = _chapter_outline(detail, current_title, current_no)
        if section:
            planning.append({
                "title": "章节细纲", "path": "构思/章节细纲.md",
                "content": _clip(section, 800),
            })

    style = files.get("构思/作品风格.md", "")
    if style.strip():
        planning.append({
            "title": "作品风格", "path": "构思/作品风格.md",
            "content": _clip(_body(style, 400), 400),
        })

    used_planning = sum(len(p["content"]) + 1 for p in planning)
    if used_planning > planning_budget:
        trimmed: list[dict[str, str]] = []
        used = 0
        for item in planning:
            if used + len(item["content"]) > planning_budget:
                continue
            trimmed.append(item)
            used += len(item["content"]) + 1
        planning = trimmed

    records = parse_records(files)
    query_text = " ".join(x for x in (query, selection, current_title) if x)
    picked = select_records(records, query_text, current_no, memory_budget)

    grouped: dict[str, list[str]] = {}
    for record in picked["records"]:
        grouped.setdefault(record["file"], []).append(record["text"])
    memory = [
        {"title": p.split("/", 1)[1].rsplit(".md", 1)[0], "path": p,
         "content": "\n".join(lines)}
        for p, lines in grouped.items()
    ]

    open_threads = [
        {"title": r["title"], "path": r["file"], "text": r["text"]}
        for r in picked["open_threads"]
    ]

    index = [
        {"path": p, "filled": is_filled(text)}
        for p, text in files.items()
        if p.startswith("构思/") or p.startswith("记忆/")
    ]

    return {
        "planning": planning,
        "memory": memory,
        "open_threads": open_threads,
        "memory_index": index,
        "prev_tail": prev_tail,
        "chapter_title": current_title,
        "used_memory_chars": picked["used"],
    }
