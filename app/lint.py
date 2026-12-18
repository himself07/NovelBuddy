"""Offline consistency checks for manuscripts.

No model required: these are the mechanical problems that every long draft
accumulates (heading drift, mixed punctuation, runaway paragraphs, banned
phrases from the book's own rules). The agent can also call this as a tool.
"""

from __future__ import annotations

import re
from typing import Any

from .chapters import list_chapters

FORBIDDEN_RE = re.compile(r"^(?:禁用词|禁用)\s*[：:]\s*(.+)$")
HEADING_NUM_RE = re.compile(r"第\s*([零〇一二三四五六七八九十百千万两0-9]+)\s*[章回节卷]")
ASCII_ELLIPSIS_RE = re.compile(r"(?<!\.)\.\.\.(?!\.)")


def parse_forbidden_words(rules: str) -> list[str]:
    words: list[str] = []
    for line in (rules or "").splitlines():
        m = FORBIDDEN_RE.match(line.strip())
        if not m:
            continue
        for word in re.split(r"[、,，;；/\s]+", m.group(1)):
            word = word.strip()
            if word:
                words.append(word)
    return words


def _issue(kind: str, level: str, title: str, chapter: str,
           position: int, snippet: str, advice: str) -> dict[str, Any]:
    return {
        "kind": kind,
        "level": level,
        "title": title,
        "chapter": chapter,
        "position": position,
        "snippet": snippet,
        "advice": advice,
    }


def _chapter_at(chapters: list[dict[str, Any]], position: int) -> dict[str, Any]:
    current = chapters[0] if chapters else {"index": 0, "title": "全文"}
    for ch in chapters:
        if ch["start"] <= position < ch["end"]:
            return ch
        current = ch
    return current


def lint_text(text: str, rules: str = "", limit: int = 60) -> list[dict[str, Any]]:
    text = text or ""
    if not text.strip():
        return []

    chapters = list_chapters(text)
    issues: list[dict[str, Any]] = []

    def add(issue: dict[str, Any]) -> None:
        if len(issues) < limit:
            issues.append(issue)

    # 1. Chapter headings: numbering style, gaps, duplicates.
    real = [c for c in chapters if c["title"] not in ("（卷首）", "全文")]
    numbered: list[tuple[dict[str, Any], str]] = []
    for ch in real:
        m = HEADING_NUM_RE.search(ch["title"])
        if m:
            numbered.append((ch, m.group(1)))
        else:
            add(_issue(
                "heading", "warn", f"章节标题格式不统一：{ch['title']}",
                ch["title"], ch["start"], ch["title"][:40],
                "统一成「第X章 标题」的写法，方便切章和导航。",
            ))

    arabic = [n for _, n in numbered if n.isdigit()]
    chinese = [n for _, n in numbered if not n.isdigit()]
    if arabic and chinese:
        ch = numbered[0][0]
        add(_issue(
            "heading", "warn", "章序号混用阿拉伯数字和汉字",
            ch["title"], ch["start"], ch["title"][:40],
            "全书统一一种序号写法，例如都用「第1章」或都用「第一章」。",
        ))
    if arabic:
        numbers = [int(n) for n in arabic]
        for prev, cur in zip(numbers, numbers[1:]):
            if cur != prev + 1:
                idx = numbers.index(cur)
                ch = numbered[idx][0]
                add(_issue(
                    "heading", "error" if cur < prev else "warn",
                    f"章节序号不连续：从 {prev} 跳到 {cur}",
                    ch["title"], ch["start"], ch["title"][:40],
                    "检查是否漏章、重复粘贴或序号写错。",
                ))
                break

    seen_titles: dict[str, int] = {}
    for ch in real:
        if ch["title"] in seen_titles:
            add(_issue(
                "heading", "warn", f"章节标题重复：{ch['title']}",
                ch["title"], ch["start"], ch["title"][:40],
                "重名章节会让导航和引用混淆，改掉其中一个。",
            ))
        seen_titles[ch["title"]] = ch["start"]

    # 2. Empty chapters.
    for ch in real:
        if ch["word_count"] == 0:
            add(_issue(
                "heading", "warn", f"章节没有正文：{ch['title']}",
                ch["title"], ch["start"], ch["title"][:40],
                "补上正文，或删掉这个空章。",
            ))

    # 3. Punctuation consistency.
    quote_pos = text.find('"')
    if quote_pos != -1:
        ch = _chapter_at(chapters, quote_pos)
        add(_issue(
            "punctuation", "warn", "出现英文直引号（\"）",
            ch["title"], quote_pos, text[quote_pos:quote_pos + 30],
            "中文正文用「」或“”，避免直引号影响排版和阅读。",
        ))

    m = ASCII_ELLIPSIS_RE.search(text)
    if m:
        ch = _chapter_at(chapters, m.start())
        add(_issue(
            "punctuation", "warn", "出现英文省略号（...）",
            ch["title"], m.start(), text[max(0, m.start() - 15):m.start() + 20],
            "统一用中文省略号「……」。",
        ))

    # 4. Runaway paragraphs.
    offset = 0
    for line in text.split("\n"):
        if len(line) > 220:
            ch = _chapter_at(chapters, offset)
            add(_issue(
                "paragraph", "warn", f"段落过长（{len(line)} 字）",
                ch["title"], offset, line[:40] + "…",
                "拆成 2-3 段。手机上一段不宜超过四行，长段会劝退读者。",
            ))
        offset += len(line) + 1

    # 5. Banned phrases declared in the book's rules.
    for word in parse_forbidden_words(rules)[:20]:
        pos = text.find(word)
        if pos == -1:
            continue
        ch = _chapter_at(chapters, pos)
        add(_issue(
            "forbidden", "warn", f"出现本书禁用词：{word}",
            ch["title"], pos, text[max(0, pos - 12):pos + len(word) + 12],
            "按本书规则替换或删除。",
        ))

    return issues
