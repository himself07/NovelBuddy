#!/usr/bin/env python3
"""Prepare rights-cleared local txt/md files for NovelBuddy batch import.

This tool only reads files you already have and are authorised to use. It
normalises them into ``data/books/`` and records them in the same manifest as
the public-domain downloader. It does not fetch anything from the network.

Usage:
    mkdir -p data/incoming
    # put your authorised .txt / .md files into data/incoming
    .venv/bin/python tools/import_local_books.py --dry-run
    .venv/bin/python tools/import_local_books.py
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

from fetch_books import CHAPTER_LINE, chapter_count, read_manifest, write_manifest  # noqa: E402

DEFAULT_SRC = ROOT / "data" / "incoming"
DEFAULT_OUT = ROOT / "data" / "books"
CATALOG = ROOT / "tools" / "hot_webnovels.json"


def decode(raw: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def clean_title(filename: str) -> str:
    stem = Path(filename).stem
    stem = re.sub(r"^[\s\d._\-、]+", "", stem)
    stem = stem.strip("《》【】[]()（） ")
    stem = re.sub(r"\s+", " ", stem)
    return (stem or "未命名参考作品")[:60]


def normalise(text: str) -> str:
    text = unicodedata.normalize("NFC", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("\u00a0", " ")
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    lines = [line.rstrip() for line in text.split("\n")]
    result: list[str] = []
    for line in lines:
        if CHAPTER_LINE.match(line.strip()) and result and result[-1].strip():
            result.append("")
        result.append(line)
    return "\n".join(result).strip("\n") + "\n"


def load_catalog() -> list[dict[str, Any]]:
    if not CATALOG.exists():
        return []
    data = json.loads(CATALOG.read_text(encoding="utf-8"))
    return data.get("books", []) if isinstance(data, dict) else []


def match_catalog(title: str, catalog: list[dict[str, Any]]) -> dict[str, Any]:
    for book in catalog:
        if book.get("title") == title:
            return {
                "platform": book.get("platform", ""),
                "genre": book.get("genre", ""),
                "status": book.get("status", ""),
                "tags": book.get("tags", []),
                "hot_list_signal": book.get("signal", ""),
            }
    return {}


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="把已获授权的本地书稿规范化到 data/books")
    parser.add_argument("--src", type=Path, default=DEFAULT_SRC, help="本地书稿目录")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="输出目录")
    parser.add_argument("--dry-run", action="store_true", help="只预览，不写文件")
    parser.add_argument("--force", action="store_true", help="覆盖已存在的同名文件")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if not args.src.exists():
        print(f"未找到书稿目录 {args.src}；请把已获授权的 txt/md 放进去后重试。")
        return 0

    files = sorted(
        p for p in args.src.rglob("*")
        if p.is_file() and p.suffix.lower() in (".txt", ".md", ".text")
    )
    if not files:
        print(f"{args.src} 中没有 txt/md 文件。")
        return 0

    catalog = load_catalog()
    rows = read_manifest(args.out)
    changed = False
    prepared = 0

    for path in files:
        title = clean_title(path.name)
        text = normalise(decode(path.read_bytes()))
        target = args.out / f"{title}.txt"
        if target.exists() and not args.force:
            print(f"[跳过] {title}：{target} 已存在")
            continue

        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        row: dict[str, Any] = {
            "id": f"local-{digest[:10]}",
            "title": title,
            "source_file": str(path),
            "source": "user-provided",
            "license": "user-provided — verify rights before redistribution",
            "simplified": False,
            "file": target.name,
            "chars": len(text),
            "chapters": chapter_count(text),
            "sha256": digest,
            "downloaded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        row.update(match_catalog(title, catalog))

        if args.dry_run:
            print(f"[预览] {title} → {target}（{row['chars']} 字 / {row['chapters']} 章）")
            continue

        target.write_text(text, encoding="utf-8")
        rows[str(row["id"])] = row
        changed = True
        prepared += 1
        print(f"[就绪] {title} → {target}（{row['chars']} 字 / {row['chapters']} 章）")

    if changed:
        write_manifest(args.out, rows)
    print(f"完成：{prepared} 本可用『导入文件夹』选中 {args.out} 批量拆书。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
