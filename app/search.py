"""Global manuscript search, chapter-aware."""

from __future__ import annotations

from typing import Any

from .chapters import list_chapters


def search_files(files: list[tuple[str, str, str]], query: str,
                 limit: int = 50) -> list[dict[str, Any]]:
    """Search a list of (path, chapter_title, text) chapter files."""
    query = (query or "").strip()
    if not query:
        return []
    needle = query.lower()
    limit = max(1, min(200, int(limit or 50)))
    results: list[dict[str, Any]] = []
    for index, (path, title, text) in enumerate(files):
        hay = (text or "").lower()
        cursor = 0
        while len(results) < limit:
            idx = hay.find(needle, cursor)
            if idx == -1:
                break
            start = max(0, idx - 32)
            end = min(len(text), idx + len(query) + 32)
            results.append({
                "path": path,
                "chapter_index": index,
                "chapter_title": title,
                "position": idx,
                "snippet": text[start:end].replace("\n", " "),
            })
            cursor = idx + max(1, len(query))
        if len(results) >= limit:
            break
    return results


def search_text(text: str, query: str, limit: int = 50) -> list[dict[str, Any]]:
    text = text or ""
    query = (query or "").strip()
    if not text or not query:
        return []

    chapters = list_chapters(text)
    hay = text.lower()
    needle = query.lower()
    limit = max(1, min(200, int(limit or 50)))

    results: list[dict[str, Any]] = []
    cursor = 0
    chapter_ptr = 0
    while len(results) < limit:
        idx = hay.find(needle, cursor)
        if idx == -1:
            break
        while chapter_ptr + 1 < len(chapters) and idx >= chapters[chapter_ptr]["end"]:
            chapter_ptr += 1
        ch = chapters[chapter_ptr] if chapters else {"index": 0, "title": "全文"}
        start = max(0, idx - 32)
        end = min(len(text), idx + len(query) + 32)
        snippet = text[start:end].replace("\n", " ")
        results.append({
            "chapter_index": ch["index"],
            "chapter_title": ch["title"],
            "position": idx,
            "snippet": snippet,
        })
        cursor = idx + max(1, len(query))
    return results
