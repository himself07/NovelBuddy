"""Deterministic manuscript operations: batch replace over chapter ranges."""

from __future__ import annotations

from .chapters import list_chapters


def batch_replace(text: str, find: str, replace: str = "",
                  chapter_indices: list[int] | None = None) -> tuple[str, int]:
    """Replace ``find`` inside the given chapters (all chapters when empty).

    Returns the new text and how many occurrences were replaced.
    """
    find = find or ""
    if not find:
        return text, 0

    chapters = list_chapters(text)
    selected = []
    for raw in chapter_indices or []:
        try:
            idx = int(raw)
        except (TypeError, ValueError):
            continue
        if 0 <= idx < len(chapters):
            selected.append(idx)

    if selected:
        ranges = sorted((chapters[i]["start"], chapters[i]["end"]) for i in set(selected))
    else:
        ranges = [(0, len(text))]

    out: list[str] = []
    last = 0
    count = 0
    for start, end in ranges:
        if start < last:
            continue
        out.append(text[last:start])
        segment = text[start:end]
        count += segment.count(find)
        out.append(segment.replace(find, replace or ""))
        last = end
    out.append(text[last:])
    return "".join(out), count
