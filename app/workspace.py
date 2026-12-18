"""Per-novel workspace on disk.

A draft is a folder, not a text blob:

    章节/第1章 ....md      one file per chapter, filename is the chapter name
    构思/作品大纲.md        stable planning docs (outline, style, rules)
    记忆/人设状态.md        mutable continuity state (characters, timeline, ...)

``novels.content`` stays as a denormalized concatenation so search, lint and
legacy checkpoints keep working; the files are the source of truth.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .config import DATA_DIR
from .textproc import (
    CHAPTER_RE,
    indent_paragraphs,
    normalize_text,
    split_chapters,
    word_count,
)

WORKSPACE_ROOT = Path(str(DATA_DIR)) / "workspace"

CHAPTERS_DIR = "章节"
CONCEPT_DIR = "构思"
MEMORY_DIR = "记忆"
TRACKING_DIR = "追踪"
FOLDERS = (CHAPTERS_DIR, CONCEPT_DIR, MEMORY_DIR, TRACKING_DIR)

RULES_PATH = f"{CONCEPT_DIR}/创作规则.md"

CONCEPT_TEMPLATES: dict[str, str] = {
    "作品大纲.md": (
        "# 作品大纲\n\n"
        "## 一句话故事\n\n"
        "## 主线\n\n"
        "## 分卷规划\n\n"
        "## 核心爽点节奏\n"
    ),
    "章节细纲.md": (
        "# 章节细纲\n\n"
        "## 第1章\n"
        "- 功能：\n- 冲突：\n- 信息差：\n- 断章：\n"
    ),
    "作品风格.md": (
        "# 作品风格\n\n"
        "- 文风：\n- 叙事视角：\n- 句子节奏：\n- 常用意象：\n- 禁用表达：\n"
    ),
    "创作规则.md": (
        "# 创作规则\n\n"
        "文风：\n"
        "称谓：\n"
        "禁用词：\n"
        "世界观：\n"
    ),
}

MEMORY_TEMPLATES: dict[str, str] = {
    "人设状态.md": (
        "# 人设状态\n\n"
        "> 随剧情更新：表面身份 / 真实身份 / 当前目标 / 状态变化与弧光。\n\n"
    ),
    "主角状态.md": (
        "# 主角状态\n\n"
        "- 当前地点：\n- 当前等级/实力：\n- 当前目标：\n"
        "- 已知情报：\n- 伤势/限制：\n- 最近变化（第X章）：\n"
    ),
    "配角变化.md": "# 配角变化\n\n> 姓名 | 生死 | 等级 | 立场 | 最近变化（第X章）。\n\n",
    "道具状态.md": "# 道具状态\n\n> 名称 | 当前持有者 | 状态 | 最近变化（第X章）。\n\n",
    "组织状态.md": "# 组织状态\n\n> 组织 | 立场 | 力量 | 与主角关系 | 最近变化（第X章）。\n\n",
    "时间线.md": "# 时间线\n\n> 第X章 | 时间 | 地点 | 事件 | 影响。\n\n",
    "地点变化.md": "# 地点变化\n\n> 地点 | 首次出现 | 当前状态 | 归属/势力。\n\n",
    "关系变化.md": "# 关系变化\n\n> A ↔ B | 关系 | 变化（第X章）。\n\n",
    "事件.md": "# 事件\n\n> 第X章 | 事件 | 结果 | 影响。\n\n",
    "伏笔记录.md": "# 伏笔记录\n\n> 伏笔 | 埋下章节 | 计划回收 | 状态（未回收/已回收）。\n\n",
}

_BAD_NAME = re.compile(r'[\\/:*?"<>|\n\r\t]')
_CN_DIGITS = {
    "零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
    "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
}
_CN_UNITS = {"十": 10, "百": 100, "千": 1000}


def safe_name(name: str) -> str:
    name = _BAD_NAME.sub("_", (name or "").strip()).strip(" .")
    return (name or "未命名")[:80]


def safe_rel(path: str) -> str:
    """Validate ``folder/name.md`` and return the canonical relative path."""
    raw = (path or "").replace("\\", "/").strip().strip("/")
    rel = Path(raw)
    if rel.is_absolute() or ".." in rel.parts or len(rel.parts) != 2:
        raise ValueError("path 必须是「目录/文件名.md」")
    folder, name = rel.parts
    if folder not in FOLDERS:
        raise ValueError("目录只能是 章节 / 构思 / 记忆 / 追踪")
    if folder == TRACKING_DIR and name.endswith(".json"):
        return f"{folder}/{safe_name(name[:-5])}.json"
    if not name.endswith(".md"):
        name += ".md"
    return f"{folder}/{safe_name(name[:-3])}.md"


def novel_dir(novel_id: str) -> Path:
    if not novel_id or "/" in novel_id or ".." in novel_id:
        raise ValueError("bad novel id")
    return WORKSPACE_ROOT / novel_id


def remove_workspace(novel_id: str) -> None:
    """Drop a novel's workspace folder (used when the novel is deleted)."""
    base = novel_dir(novel_id)
    if not base.exists():
        return
    for item in sorted(base.rglob("*"), key=lambda p: len(p.parts), reverse=True):
        if item.is_file():
            item.unlink(missing_ok=True)
        elif item.is_dir():
            item.rmdir()
    base.rmdir()


def _cn_to_int(text: str) -> int:
    total = 0
    current = 0
    for ch in text:
        if ch in _CN_DIGITS:
            current = _CN_DIGITS[ch]
        elif ch in _CN_UNITS:
            total += (current or 1) * _CN_UNITS[ch]
            current = 0
    return total + current


def chapter_number(title: str) -> int | None:
    m = re.search(r"第\s*([0-9]+)\s*[章回节卷]", title or "")
    if m:
        return int(m.group(1))
    m = re.search(r"第\s*([零〇一二三四五六七八九十百千两]+)\s*[章回节卷]", title or "")
    if m:
        return _cn_to_int(m.group(1))
    return None


def _sort_key(path: str) -> tuple[int, int, str]:
    title = Path(path).stem
    num = chapter_number(title)
    return (1 if num is None else 0, num or 0, title)


def _chapter_paths(novel_id: str) -> list[str]:
    folder = novel_dir(novel_id) / CHAPTERS_DIR
    if not folder.exists():
        return []
    names = [f"{CHAPTERS_DIR}/{p.name}" for p in folder.glob("*.md") if p.is_file()]
    return sorted(names, key=_sort_key)


def ensure_workspace(novel_id: str, content: str | None = None) -> None:
    base = novel_dir(novel_id)
    for folder in FOLDERS:
        (base / folder).mkdir(parents=True, exist_ok=True)
    for name, text in CONCEPT_TEMPLATES.items():
        target = base / CONCEPT_DIR / name
        if not target.exists():
            target.write_text(text, encoding="utf-8")
    for name, text in MEMORY_TEMPLATES.items():
        target = base / MEMORY_DIR / name
        if not target.exists():
            target.write_text(text, encoding="utf-8")
    if not _chapter_paths(novel_id) and (content or "").strip():
        _seed_chapters(novel_id, content or "")
    try:
        from . import story_state
        story_state.ensure_tracking(novel_id)
    except Exception:  # noqa: BLE001 - tracking must never block workspace repair
        pass


def _unique_name(folder: Path, name: str) -> str:
    base = name[:-3] if name.endswith(".md") else name
    candidate = f"{base}.md"
    i = 2
    while (folder / candidate).exists():
        candidate = f"{base} ({i}).md"
        i += 1
    return candidate


def _seed_chapters(novel_id: str, content: str) -> None:
    text = normalize_text(content)
    if not text.strip():
        return
    folder = novel_dir(novel_id) / CHAPTERS_DIR
    matches = list(CHAPTER_RE.finditer(text))
    if not matches:
        # No heading: keep the text byte-for-byte, name the file synthetically.
        (folder / "第1章 正文.md").write_text(text, encoding="utf-8")
        return
    for i, m in enumerate(matches):
        start = m.start()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        block = text[start:end].strip("\n")
        title = m.group(1).strip()
        name = _unique_name(folder, safe_name(title) + ".md")
        (folder / name).write_text(block, encoding="utf-8")
    if matches[0].start() > 0:
        head = text[:matches[0].start()].strip("\n")
        if head:
            name = _unique_name(folder, "第0章 卷首.md")
            (folder / name).write_text(head, encoding="utf-8")


def list_chapters(novel_id: str) -> list[dict[str, Any]]:
    out = []
    for i, path in enumerate(_chapter_paths(novel_id)):
        name = Path(path).stem
        body = read_file(novel_id, path)
        out.append({
            "index": i,
            "name": name,
            "title": name,
            "path": path,
            "word_count": word_count(body),
        })
    return out


def tree(novel_id: str) -> dict[str, list[dict[str, Any]]]:
    base = novel_dir(novel_id)

    def items(folder: str) -> list[dict[str, Any]]:
        d = base / folder
        if not d.exists():
            return []
        rows = []
        patterns = ("*.md", "*.json") if folder == TRACKING_DIR else ("*.md",)
        files = []
        for pattern in patterns:
            files.extend(p for p in d.glob(pattern) if p.is_file())
        for p in sorted(files, key=lambda x: _sort_key(x.name)):
            text = p.read_text(encoding="utf-8")
            rows.append({
                "name": p.name,
                "title": p.stem,
                "path": f"{folder}/{p.name}",
                "word_count": word_count(text),
            })
        return rows

    chapters = list_chapters(novel_id)
    return {
        "章节": chapters,
        "构思": items(CONCEPT_DIR),
        "记忆": items(MEMORY_DIR),
        "追踪": items(TRACKING_DIR),
    }


def read_file(novel_id: str, path: str) -> str:
    rel = safe_rel(path)
    target = novel_dir(novel_id) / rel
    if not target.exists():
        raise FileNotFoundError(rel)
    return target.read_text(encoding="utf-8")


def file_exists(novel_id: str, path: str) -> bool:
    try:
        return (novel_dir(novel_id) / safe_rel(path)).exists()
    except ValueError:
        return False


class ConflictError(RuntimeError):
    pass


def write_file(novel_id: str, path: str, content: str,
               base: str | None = None) -> dict[str, Any]:
    rel = safe_rel(path)
    target = novel_dir(novel_id) / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    if base is not None and target.exists():
        current = target.read_text(encoding="utf-8")
        if current != base:
            raise ConflictError("文件已被修改，请重新生成建议")
    target.write_text(content or "", encoding="utf-8")
    total = rebuild_content(novel_id)
    return {"path": rel, "word_count": word_count(content or ""),
            "total_word_count": word_count(total)}


def create_file(novel_id: str, path: str, content: str = "") -> dict[str, Any]:
    rel = safe_rel(path)
    target = novel_dir(novel_id) / rel
    if target.exists():
        raise ConflictError(f"文件已存在：{rel}")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content or "", encoding="utf-8")
    total = rebuild_content(novel_id)
    return {"path": rel, "word_count": word_count(content or ""),
            "total_word_count": word_count(total)}


def delete_file(novel_id: str, path: str) -> dict[str, Any]:
    rel = safe_rel(path)
    target = novel_dir(novel_id) / rel
    if not target.exists():
        raise FileNotFoundError(rel)
    target.unlink()
    total = rebuild_content(novel_id)
    return {"path": rel, "total_word_count": word_count(total)}


def snapshot(novel_id: str) -> dict[str, str]:
    base = novel_dir(novel_id)
    files: dict[str, str] = {}
    for folder in FOLDERS:
        d = base / folder
        if not d.exists():
            continue
        patterns = ("*.md", "*.json") if folder == TRACKING_DIR else ("*.md",)
        seen: set[Path] = set()
        for pattern in patterns:
            for p in sorted(d.glob(pattern)):
                if p in seen or not p.is_file():
                    continue
                seen.add(p)
                files[f"{folder}/{p.name}"] = p.read_text(encoding="utf-8")
    return files


def restore_snapshot(novel_id: str, files: dict[str, str]) -> None:
    base = novel_dir(novel_id)
    for folder in FOLDERS:
        (base / folder).mkdir(parents=True, exist_ok=True)
    keep = set()
    for path, text in files.items():
        rel = safe_rel(path)
        keep.add(rel)
        target = base / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    for path in _chapter_paths(novel_id):
        if path not in keep:
            (base / path).unlink()
    ensure_workspace(novel_id)
    rebuild_content(novel_id)


def read_all_chapters(novel_id: str) -> str:
    parts = []
    for path in _chapter_paths(novel_id):
        parts.append(read_file(novel_id, path).strip("\n"))
    return "\n\n".join(p for p in parts if p)


def joined_chapters(novel_id: str) -> tuple[str, list[tuple[str, int, int]]]:
    """Concatenated chapter text plus (path, start, end) offsets into it."""
    parts: list[str] = []
    offsets: list[tuple[str, int, int]] = []
    cursor = 0
    for path in _chapter_paths(novel_id):
        text = read_file(novel_id, path).strip("\n")
        start = cursor
        parts.append(text)
        cursor += len(text)
        offsets.append((path, start, cursor))
        cursor += 2
    return "\n\n".join(parts), offsets


def indent_workspace(novel_id: str) -> str:
    base = novel_dir(novel_id)
    for path in _chapter_paths(novel_id):
        target = base / path
        old = target.read_text(encoding="utf-8")
        lines = []
        for line in old.split("\n"):
            stripped = line.strip(" 　\t")
            if not stripped:
                lines.append("")
            elif CHAPTER_RE.match(stripped):
                lines.append(stripped)
            elif stripped.startswith("　　"):
                lines.append(stripped)
            else:
                lines.append("　　" + stripped)
        new = "\n".join(lines)
        if new != old:
            target.write_text(new, encoding="utf-8")
    return rebuild_content(novel_id)


def restore_legacy(novel_id: str, text: str) -> None:
    """Overwrite the workspace with a legacy plain-text checkpoint."""
    base = novel_dir(novel_id)
    for folder in FOLDERS:
        (base / folder).mkdir(parents=True, exist_ok=True)
    for path in _chapter_paths(novel_id):
        (base / path).unlink()
    (base / CHAPTERS_DIR / "第1章 回滚内容.md").write_text(text or "", encoding="utf-8")
    ensure_workspace(novel_id)
    rebuild_content(novel_id)


def rebuild_content(novel_id: str) -> str:
    text = read_all_chapters(novel_id)
    from . import db

    with db.db() as conn:
        conn.execute(
            "UPDATE novels SET content=?, word_count=?, updated_at=?"
            " WHERE id=? AND kind='draft'",
            (text, word_count(text), db.now(), novel_id),
        )
    return text


def get_rules(novel_id: str) -> str:
    try:
        text = read_file(novel_id, RULES_PATH).strip()
    except (FileNotFoundError, ValueError):
        return ""
    if text == CONCEPT_TEMPLATES["创作规则.md"].strip():
        return ""
    return text


def set_rules(novel_id: str, rules: str) -> str:
    rel = RULES_PATH
    target = novel_dir(novel_id) / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(rules or "", encoding="utf-8")
    return rules


def rules_body(novel_id: str) -> str:
    """Rules text without the leading markdown heading, for prompt injection."""
    text = get_rules(novel_id)
    lines = text.splitlines()
    if lines and lines[0].startswith("#"):
        lines = lines[1:]
    return "\n".join(lines).strip()


def memory_digest(novel_id: str, limit: int = 700) -> list[dict[str, str]]:
    out = []
    base = novel_dir(novel_id)
    for name in MEMORY_TEMPLATES:
        target = base / MEMORY_DIR / name
        if not target.exists():
            continue
        text = target.read_text(encoding="utf-8").strip()
        if len(text) > limit:
            text = text[:limit].rstrip() + "…"
        out.append({"title": name[:-3], "path": f"{MEMORY_DIR}/{name}", "content": text})
    return out


def planning_digest(novel_id: str, limit: int = 1600) -> list[dict[str, str]]:
    out = []
    base = novel_dir(novel_id)
    for name in ("作品大纲.md", "章节细纲.md", "作品风格.md"):
        target = base / CONCEPT_DIR / name
        if not target.exists():
            continue
        text = target.read_text(encoding="utf-8").strip()
        if len(text) > limit:
            text = text[:limit].rstrip() + "…"
        out.append({"title": name[:-3], "path": f"{CONCEPT_DIR}/{name}", "content": text})
    return out


def dump_checkpoint(novel_id: str) -> str:
    return json.dumps({"v": 2, "files": snapshot(novel_id)}, ensure_ascii=False)


def load_checkpoint(novel_id: str, raw: str) -> bool:
    """Restore a checkpoint. Returns False when it was a legacy plain-text one."""
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return False
    if not isinstance(data, dict) or data.get("v") != 2 or not isinstance(data.get("files"), dict):
        return False
    restore_snapshot(novel_id, data["files"])
    return True


def ensure_all_drafts() -> None:
    from . import db

    with db.db() as conn:
        rows = conn.execute("SELECT id, content FROM novels WHERE kind='draft'").fetchall()
    for row in rows:
        try:
            ensure_workspace(row["id"], row["content"] or "")
        except Exception:  # noqa: BLE001 - one bad workspace must not block startup
            continue
