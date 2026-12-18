"""Skills directory storage for the admin console and agent tools."""

from __future__ import annotations

import re
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import SKILLS_DIR


def _root(root: Path | None = None) -> Path:
    return Path(root) if root is not None else SKILLS_DIR


def validate_name(name: str) -> str:
    name = (name or "").strip()
    if (
        not name
        or len(name) > 60
        or any(ch in name for ch in ("/", "\\", "."))
        or name in (".trash",)
    ):
        raise ValueError("技能名只能是 skills/ 下的目录名，例如「技能优化」")
    return name


def _skill_dir(name: str, root: Path | None = None) -> Path:
    name = validate_name(name)
    base = _root(root) / name
    if not base.is_dir():
        raise FileNotFoundError(f"没有这个技能：{name}")
    return base


def _parse_frontmatter(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in text.splitlines()[:20]:
        m = re.match(r"^(name|description)\s*:\s*(.+)$", line.strip())
        if m:
            out[m.group(1)] = m.group(2).strip().strip('"').strip("'")
    return out


def _split_frontmatter(text: str) -> tuple[list[str], str] | None:
    lines = (text or "").splitlines()
    if not lines or lines[0].strip() != "---":
        return None
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            return lines[1:i], "\n".join(lines[i + 1:]).strip()
    raise ValueError("SKILL.md 的 frontmatter 没有闭合（缺少结尾 ---）。")


def _set_field(fm_lines: list[str], key: str, value: str) -> None:
    for i, line in enumerate(fm_lines):
        if re.match(rf"^{key}\s*:", line.strip()):
            fm_lines[i] = f"{key}: {value}"
            return
    fm_lines.append(f"{key}: {value}")


def _title_from_body(text: str) -> str:
    for line in (text or "").splitlines():
        s = line.strip()
        if not s or s == "---":
            continue
        if s.startswith("#"):
            title = s.lstrip("#").strip()
            if title:
                return title[:40]
        else:
            return re.sub(r"\s+", " ", s)[:24]
    return ""


def _description_from_body(body: str) -> str:
    for line in (body or "").splitlines():
        s = line.strip()
        if not s or s.startswith("#") or s.startswith(">") or s == "---":
            continue
        return re.sub(r"\s+", " ", s)[:120]
    return ""


def normalize_content(
    content: str,
    name: str | None = None,
    *,
    allow_add_frontmatter: bool = False,
) -> tuple[str, str]:
    """Return (final_name, normalized SKILL.md text)."""
    text = (content or "").strip()
    if not text:
        raise ValueError("content 为空，未写入。")
    split = _split_frontmatter(text)
    if split is None:
        if not allow_add_frontmatter:
            raise ValueError(
                "SKILL.md 必须以 frontmatter（---）开头，包含 name 和 description。"
            )
        final_name = validate_name(name or _title_from_body(text))
        body = text
        fm_lines: list[str] = []
    else:
        fm_lines, body = split
        meta = _parse_frontmatter("\n".join(fm_lines))
        if name:
            final_name = validate_name(name)
        else:
            raw_name = meta.get("name") or _title_from_body(body)
            final_name = validate_name(raw_name)
    desc = _parse_frontmatter("\n".join(fm_lines)).get("description") or \
        _description_from_body(body) or f"{final_name} 技能"
    _set_field(fm_lines, "name", final_name)
    _set_field(fm_lines, "description", desc)
    normalized = "---\n" + "\n".join(fm_lines) + "\n---\n\n" + body.strip() + "\n"
    return final_name, normalized


def _relative(path: Path, root: Path) -> str:
    try:
        rel = path.relative_to(root)
    except ValueError:
        return str(path)
    return "skills/" + rel.as_posix()


def _summary(name: str, path: Path, root: Path) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8")
    meta = _parse_frontmatter(text)
    stat = path.stat()
    return {
        "name": name,
        "title": meta.get("name") or name,
        "description": meta.get("description") or "",
        "path": _relative(path, root),
        "bytes": stat.st_size,
        "updated_at": datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat(
            timespec="seconds"
        ),
        "has_backup": (path.parent / "SKILL.md.bak").is_file(),
    }


def list_skills(root: Path | None = None) -> list[dict[str, Any]]:
    base = _root(root)
    if not base.exists():
        return []
    rows: list[dict[str, Any]] = []
    for folder in sorted(base.iterdir(), key=lambda p: p.name):
        if not folder.is_dir() or folder.name.startswith("."):
            continue
        path = folder / "SKILL.md"
        if not path.is_file():
            continue
        try:
            rows.append(_summary(folder.name, path, base))
        except OSError:
            continue
    return rows


def get_skill(name: str, root: Path | None = None) -> dict[str, Any]:
    base = _root(root)
    folder = _skill_dir(name, root)
    path = folder / "SKILL.md"
    if not path.is_file():
        raise FileNotFoundError(f"skills/{name}/SKILL.md 不存在。")
    row = _summary(folder.name, path, base)
    row["content"] = path.read_text(encoding="utf-8")
    return row


def update_skill(name: str, content: str, root: Path | None = None) -> dict[str, Any]:
    folder = _skill_dir(name, root)
    _final_name, normalized = normalize_content(
        content, name, allow_add_frontmatter=False
    )
    path = folder / "SKILL.md"
    if path.exists():
        (folder / "SKILL.md.bak").write_text(
            path.read_text(encoding="utf-8"), encoding="utf-8"
        )
    path.write_text(normalized, encoding="utf-8")
    return get_skill(name, root)


def create_skill(
    name: str,
    content: str,
    root: Path | None = None,
    *,
    overwrite: bool = False,
) -> dict[str, Any]:
    base = _root(root)
    raw = (content or "").strip()
    if not name:
        split = _split_frontmatter(raw)
        if split is None:
            name = _title_from_body(raw)
        else:
            meta = _parse_frontmatter("\n".join(split[0]))
            name = meta.get("name") or _title_from_body(split[1])
    final_name, normalized = normalize_content(
        content, name, allow_add_frontmatter=True
    )
    folder = base / final_name
    if folder.exists():
        if overwrite:
            return update_skill(final_name, content, root)
        raise FileExistsError(f"技能已存在：{final_name}")
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "SKILL.md").write_text(normalized, encoding="utf-8")
    return get_skill(final_name, root)


def import_skill(
    content: str,
    name: str = "",
    root: Path | None = None,
    *,
    overwrite: bool = False,
) -> dict[str, Any]:
    return create_skill(name, content, root, overwrite=overwrite)


def delete_skill(name: str, root: Path | None = None) -> dict[str, Any]:
    base = _root(root)
    folder = _skill_dir(name, root)
    trash = base / ".trash"
    trash.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    target = trash / f"{folder.name}-{stamp}"
    seq = 1
    while target.exists():
        target = trash / f"{folder.name}-{stamp}-{seq}"
        seq += 1
    shutil.move(str(folder), str(target))
    return {
        "ok": True,
        "name": folder.name,
        "archived": _relative(target, base),
    }


RESOURCE_SUFFIXES = (".md", ".json", ".txt", ".yaml", ".yml")


def _resource_path(name: str, rel_path: str, root: Path | None = None) -> Path:
    folder = _skill_dir(name, root)
    raw = (rel_path or "").replace("\\", "/").strip().strip("/")
    if not raw:
        raise ValueError("资源路径不能为空，例如 references/题材包索引.md")
    rel = Path(raw)
    if rel.is_absolute() or ".." in rel.parts:
        raise ValueError("技能资源路径不合法")
    base = folder.resolve()
    target = (folder / rel).resolve()
    if target != base and base not in target.parents:
        raise ValueError("技能资源路径不合法")
    if not target.is_file():
        raise FileNotFoundError(f"技能资源不存在：{name}/{raw}")
    if target.name.endswith(".bak") or target.suffix.lower() not in RESOURCE_SUFFIXES:
        raise ValueError("只能读取技能目录下的 md/json/txt/yaml 资源文件")
    return target


def list_skill_resources(name: str, root: Path | None = None) -> list[str]:
    folder = _skill_dir(name, root)
    base = folder.resolve()
    out: list[str] = []
    for p in sorted(folder.rglob("*")):
        if not p.is_file() or p.name.endswith(".bak"):
            continue
        if p.name == "SKILL.md":
            continue
        if p.suffix.lower() not in RESOURCE_SUFFIXES:
            continue
        try:
            rel = p.resolve().relative_to(base).as_posix()
        except ValueError:
            continue
        out.append(rel)
    return out


def read_skill_resource(name: str, rel_path: str, root: Path | None = None) -> str:
    target = _resource_path(name, rel_path, root)
    text = target.read_text(encoding="utf-8")
    return text if len(text) <= 60000 else text[:60000].rstrip() + "\n…（已截断）"
