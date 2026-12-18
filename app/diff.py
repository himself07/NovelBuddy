"""Paragraph-level diff for the editor-proposal flow.

The agent never edits the manuscript directly. It submits a complete new text;
we diff it against the current target (selection or whole draft) paragraph by
paragraph and hand the author one accept/reject decision per paragraph.
"""

from __future__ import annotations

import difflib
import uuid
from typing import Any


def _hunk(op: str, old_start: int, old_count: int,
          old: list[str], new: list[str]) -> dict[str, Any]:
    return {
        "op": op,
        "old_start": old_start,
        "old_count": old_count,
        "old": old,
        "new": new,
    }


def paragraph_diff(old: str, new: str) -> list[dict[str, Any]]:
    """Diff two texts as paragraph sequences.

    Each returned hunk is independent: accepting a subset of hunks means
    replacing exactly those paragraph ranges and keeping the rest of the old
    text. Replace blocks with equal line counts are split into one hunk per
    paragraph so the author gets a button per changed paragraph.
    """
    old_lines = old.split("\n")
    new_lines = new.split("\n")
    matcher = difflib.SequenceMatcher(a=old_lines, b=new_lines, autojunk=False)
    hunks: list[dict[str, Any]] = []

    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        if tag == "delete":
            hunks.append(_hunk("delete", i1, i2 - i1, old_lines[i1:i2], []))
        elif tag == "insert":
            hunks.append(_hunk("insert", i1, 0, [], new_lines[j1:j2]))
        else:  # replace
            pairs = min(i2 - i1, j2 - j1)
            for k in range(pairs):
                hunks.append(_hunk(
                    "replace", i1 + k, 1,
                    old_lines[i1 + k:i1 + k + 1],
                    new_lines[j1 + k:j1 + k + 1],
                ))
            if i2 - i1 > pairs:
                hunks.append(_hunk(
                    "delete", i1 + pairs, i2 - i1 - pairs,
                    old_lines[i1 + pairs:i2], [],
                ))
            if j2 - j1 > pairs:
                hunks.append(_hunk(
                    "insert", i1 + pairs, 0, [],
                    new_lines[j1 + pairs:j2],
                ))

    for idx, hunk in enumerate(hunks):
        hunk["id"] = f"h{idx}"
    return hunks


def build_edit(old: str, new: str, target: str, note: str = "",
               range_start: int | None = None,
               range_end: int | None = None,
               chapter_index: int | None = None,
               chapter_title: str | None = None,
               path: str = "",
               op: str = "edit",
               file_text: str | None = None) -> dict[str, Any] | None:
    """Build a proposal payload, or None when the text did not change."""
    old = (old or "").replace("\r\n", "\n").replace("\r", "\n")
    new = (new or "").replace("\r\n", "\n").replace("\r", "\n")
    hunks = paragraph_diff(old, new)
    if not hunks:
        return None
    counts = {"replace": 0, "insert": 0, "delete": 0}
    for hunk in hunks:
        counts[hunk["op"]] += 1
    edit: dict[str, Any] = {
        "id": "edit_" + uuid.uuid4().hex[:10],
        "op": op,
        "path": path or "",
        "target": target,
        "note": note or "",
        "old_text": old,
        "new_text": new,
        "hunks": hunks,
        "counts": counts,
    }
    if file_text is not None:
        edit["file_text"] = file_text
    if (isinstance(range_start, int) and isinstance(range_end, int)
            and 0 <= range_start <= range_end):
        edit["range_start"] = range_start
        edit["range_end"] = range_end
    if target == "chapter":
        if isinstance(chapter_index, int):
            edit["chapter_index"] = chapter_index
        edit["chapter_title"] = chapter_title or ""
    return edit
