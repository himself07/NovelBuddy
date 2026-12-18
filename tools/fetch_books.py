#!/usr/bin/env python3
"""Download public-domain Chinese novels from Project Gutenberg for NovelBuddy.

Only public-domain sources are used. See ``tools/book_sources.json`` for the
curated list and ``README.md`` for the source/licence notes.

Usage:
    .venv/bin/python tools/fetch_books.py --list
    .venv/bin/python tools/fetch_books.py --all
    .venv/bin/python tools/fetch_books.py --id 23962 --id 24264
    .venv/bin/python tools/fetch_books.py --all --keep-traditional
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SOURCES_FILE = ROOT / "tools" / "book_sources.json"
DEFAULT_OUT = ROOT / "data" / "books"

USER_AGENT = "NovelBuddy-book-fetch/1.0 (public-domain Chinese novels)"
TIMEOUT = 45
RETRIES = 3
MIN_BYTES = 20_000

START_MARK = re.compile(
    r"\*\*\*\s*START OF (?:THE|THIS) PROJECT GUTENBERG EBOOK.*?\*\*\*",
    re.IGNORECASE | re.DOTALL,
)
END_MARK = re.compile(
    r"\*\*\*\s*END OF (?:THE|THIS) PROJECT GUTENBERG EBOOK.*?\*\*\*",
    re.IGNORECASE | re.DOTALL,
)
# Some editions put a plain-language end notice before the *** END *** marker.
END_NOTICE = re.compile(r"^End of Project Gutenberg[’']?s .*$", re.IGNORECASE | re.MULTILINE)
CHAPTER_LINE = re.compile(
    r"^[ \t　]*(第[零〇一二三四五六七八九十百千万两0-9]{1,8}[回章节卷][^\n]{0,60})$"
)

try:
    import zhconv  # type: ignore
except ImportError:  # pragma: no cover - optional dev dependency
    zhconv = None  # type: ignore


def load_sources() -> list[dict[str, Any]]:
    data = json.loads(SOURCES_FILE.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError("book_sources.json 应为数组")
    return data


def urls_for(gutenberg_id: int) -> list[str]:
    return [
        f"https://www.gutenberg.org/ebooks/{gutenberg_id}.txt.utf-8",
        f"https://www.gutenberg.org/cache/epub/{gutenberg_id}/pg{gutenberg_id}.txt",
        f"https://www.gutenberg.org/files/{gutenberg_id}/{gutenberg_id}-8.txt",
    ]


def fetch_one(url: str) -> bytes:
    request = urllib.request.Request(
        url,
        headers={"User-Agent": USER_AGENT, "Accept": "text/plain, text/plain;charset=utf-8, */*"},
    )
    with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
        return response.read()


def download(gutenberg_id: int) -> tuple[str, str]:
    """Return (decoded text, source URL)."""
    errors: list[str] = []
    for url in urls_for(gutenberg_id):
        for attempt in range(1, RETRIES + 1):
            try:
                raw = fetch_one(url)
                if len(raw) < MIN_BYTES:
                    raise ValueError(f"文件过小: {len(raw)} bytes")
                return decode(raw), url
            except (urllib.error.URLError, OSError, ValueError) as exc:
                errors.append(f"{url} 第{attempt}次: {exc}")
                if attempt < RETRIES:
                    time.sleep(1.5 * attempt)
    raise RuntimeError("下载失败: " + " | ".join(errors[-3:]))


def decode(raw: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def clean(text: str, simplify: bool) -> str:
    start = START_MARK.search(text)
    if start:
        text = text[start.end():]
    end = END_MARK.search(text)
    if end:
        text = text[:end.start()]
    notice = END_NOTICE.search(text)
    if notice:
        text = text[:notice.start()]

    text = unicodedata.normalize("NFC", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("\u00a0", " ")
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    if simplify and zhconv is not None:
        text = zhconv.convert(text, "zh-cn")

    lines = [line.rstrip() for line in text.split("\n")]
    result: list[str] = []
    for line in lines:
        stripped = line.strip()
        if CHAPTER_LINE.match(stripped) and result and result[-1].strip():
            result.append("")
        result.append(line)
    return "\n".join(result).strip("\n") + "\n"


def chapter_count(text: str) -> int:
    try:
        sys.path.insert(0, str(ROOT))
        from app.textproc import split_chapters  # noqa: WPS433

        return len(split_chapters(text))
    except Exception:  # pragma: no cover - tool must work without app deps
        return len(CHAPTER_LINE.findall(text))


def manifest_path(out_dir: Path) -> Path:
    return out_dir / "manifest.jsonl"


def read_manifest(out_dir: Path) -> dict[str, dict[str, Any]]:
    path = manifest_path(out_dir)
    if not path.exists():
        return {}
    rows: dict[str, dict[str, Any]] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
            rows[str(row["id"])] = row
        except (json.JSONDecodeError, KeyError):
            continue
    return rows


def write_manifest(out_dir: Path, rows: dict[str, dict[str, Any]]) -> None:
    path = manifest_path(out_dir)
    with path.open("w", encoding="utf-8") as handle:
        for key in sorted(rows, key=str):
            handle.write(json.dumps(rows[key], ensure_ascii=False) + "\n")


def book_filename(book: dict[str, Any]) -> str:
    safe_title = re.sub(r'[\\/:*?"<>|\r\n]', "", str(book["title"]))
    return f"{book['id']}-{safe_title}.txt"


def process(book: dict[str, Any], out_dir: Path, simplify: bool, force: bool) -> dict[str, Any]:
    target = out_dir / book_filename(book)
    if target.exists() and not force:
        return {"id": book["id"], "title": book["title"], "status": "skipped", "file": str(target)}

    raw_text, source_url = download(int(book["id"]))
    text = clean(raw_text, simplify)
    if len(text) < 10_000:
        raise RuntimeError(f"清洗后正文过短: {len(text)} 字")
    target.write_text(text, encoding="utf-8")

    payload = text.encode("utf-8")
    row = {
        "id": book["id"],
        "title": book["title"],
        "author": book.get("author", ""),
        "genre": book.get("genre", ""),
        "tags": book.get("tags", []),
        "source": source_url,
        "page": f"https://www.gutenberg.org/ebooks/{book['id']}",
        "license": "public-domain (Project Gutenberg License)",
        "simplified": bool(simplify and zhconv is not None),
        "file": target.name,
        "chars": len(text),
        "chapters": chapter_count(text),
        "sha256": hashlib.sha256(payload).hexdigest(),
        "downloaded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    return {"id": book["id"], "title": book["title"], "status": "downloaded", "row": row}


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="下载公版中文小说到 data/books")
    parser.add_argument("--list", action="store_true", help="列出候选书目")
    parser.add_argument("--all", action="store_true", help="下载清单中的全部书籍")
    parser.add_argument("--id", type=int, action="append", default=[], help="按古登堡编号下载，可重复")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="输出目录")
    parser.add_argument("--force", action="store_true", help="覆盖已存在的文件")
    parser.add_argument(
        "--keep-traditional",
        action="store_true",
        help="保留原文繁体（默认在 zhconv 可用时转简体）",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    books = load_sources()

    if args.list:
        for book in books:
            mark = "*" if book.get("id") in args.id else " "
            print(f"{mark} {book['id']:>6}  {book['title']:<8} {book.get('author', ''):<10} {book.get('genre', '')}")
        return 0

    wanted = {book_id for book_id in args.id}
    if args.all:
        wanted = {int(book["id"]) for book in books}
    if not wanted:
        print("请指定 --all 或 --id <编号>；先运行 --list 查看书目。", file=sys.stderr)
        return 2

    selected = [book for book in books if int(book["id"]) in wanted]
    missing = wanted - {int(book["id"]) for book in selected}
    if missing:
        print(f"清单中没有这些编号: {sorted(missing)}", file=sys.stderr)
        return 2

    simplify = not args.keep_traditional
    if simplify and zhconv is None:
        print("提示: 未安装 zhconv，保留原文繁体。可用 uv pip install --python .venv/bin/python zhconv", file=sys.stderr)
        simplify = False

    args.out.mkdir(parents=True, exist_ok=True)
    rows = read_manifest(args.out)
    failed = 0
    for book in selected:
        try:
            result = process(book, args.out, simplify, args.force)
            if result["status"] == "downloaded":
                row = result["row"]
                rows[str(row["id"])] = row
                print(
                    f"[OK] {row['title']}  {row['chars']} 字 / {row['chapters']} 章 "
                    f"-> {args.out / row['file']}"
                )
            else:
                print(f"[跳过] {book['title']} 已存在（加 --force 覆盖）")
        except Exception as exc:
            failed += 1
            print(f"[失败] {book['title']}: {exc}", file=sys.stderr)

    write_manifest(args.out, rows)
    print(f"完成: {len(selected) - failed}/{len(selected)}，清单 {manifest_path(args.out)}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
