"""多精度召回。

精度 1（快召）：结构化过滤 + 关键词 LIKE，毫秒级，适合"给我所有打脸类"。
精度 2（精召）：FTS5/BM25 全文检索，叠加类型/强度/作品过滤。
精度 3（深召）：向量语义召回 + BM25，RRF 融合，再做强度与来源多样性重排。
"""

from __future__ import annotations

from typing import Any

from . import db, embedding
from .taxonomy import (
    BEAT_TYPES,
    BY_KEY,
    CARD_KINDS,
    card_kind_color,
    card_kind_name,
    resolve_kind,
    resolve_type,
    type_name,
)
from .textproc import EMBED_DIM, cosine, fts_query, local_embedding, tokenize, truncate

PRECISION_LABEL = {
    1: "快召·标签过滤",
    2: "精召·全文检索",
    3: "深召·语义融合",
}


def _expand_query(query: str) -> str:
    """Add domain synonyms so 快召/深召 recognise web-novel phrasing.

    e.g. "退婚打脸" also searches 羞辱/轻视/震惊/跪下, which is how the
    corpus actually expresses the beat.
    """
    query = query.strip()
    if not query:
        return ""
    extra: list[str] = []
    meta = resolve_type(query)
    if meta:
        extra.append(meta["name"])
        extra.extend(meta["cues"][:8])
        extra.extend(meta["template"].replace("→", " ").split()[:6])
    else:
        for t in BEAT_TYPES:
            if t["name"] in query or any(c in query for c in t["cues"]):
                extra.extend([t["name"], *t["cues"][:4]])
                break
    seen: set[str] = set()
    words = []
    for w in [query, *extra]:
        if w and w not in seen:
            seen.add(w)
            words.append(w)
    return " ".join(words)


def _base_filters(
    kind: str | None,
    beat_type: str | None,
    min_intensity: int,
    min_quality: float,
    novel_id: str | None,
    novel_ids: list[str] | None = None,
) -> tuple[str, list[Any]]:
    conds: list[str] = []
    params: list[Any] = []
    if kind:
        conds.append("b.kind = ?")
        params.append(kind)
    if int(min_intensity or 0) > 0:
        conds.append("b.intensity >= ?")
        params.append(int(min_intensity))
    if float(min_quality or 0) > 0:
        conds.append("b.quality >= ?")
        params.append(float(min_quality))
    meta = resolve_type(beat_type)
    if meta:
        conds.append("b.type = ?")
        params.append(meta["key"])
    if novel_id:
        conds.append("b.novel_id = ?")
        params.append(novel_id)
    if novel_ids:
        ids = [str(i) for i in novel_ids if i]
        if ids:
            conds.append(f"b.novel_id IN ({','.join('?' for _ in ids)})")
            params.extend(ids)
    return (" AND ".join(conds) or "1=1"), params


def _hydrate(conn, ids: list[str]) -> dict[str, dict[str, Any]]:
    if not ids:
        return {}
    placeholders = ",".join("?" for _ in ids)
    sql = f"""SELECT b.*, n.title AS novel_title, n.author AS novel_author
              FROM beats b JOIN novels n ON n.id = b.novel_id
              WHERE b.id IN ({placeholders})"""
    out = {}
    for r in conn.execute(sql, ids):
        d = db.row(r)
        if d:
            d["kind"] = d.get("kind") or "trope"
            d["kind_name"] = card_kind_name(d["kind"])
            d["kind_color"] = card_kind_color(d["kind"])
            d["type_name"] = type_name(d["type"]) if d["kind"] == "trope" else d["kind_name"]
            d["type_color"] = BY_KEY.get(d["type"], {}).get("color", d["kind_color"])
            out[d["id"]] = d
    return out


def _tier1(conn, query: str, conds: str, params: list[Any], limit: int) -> list[str]:
    where = conds
    qparams = list(params)
    if query:
        tokens = tokenize(query)[:8] or [query.strip()]
        clauses = []
        for tok in tokens:
            like = f"%{tok}%"
            clauses.append("(b.title LIKE ? OR b.summary LIKE ? OR b.tags LIKE ? OR b.excerpt LIKE ?)")
            qparams += [like, like, like, like]
        where += " AND (" + " OR ".join(clauses) + ")"
    sql = f"""SELECT b.id FROM beats b WHERE {where}
              ORDER BY b.intensity DESC, b.position ASC LIMIT ?"""
    return [r["id"] for r in conn.execute(sql, qparams + [limit])]


def _tier2(conn, query: str, conds: str, params: list[Any], limit: int) -> list[str]:
    q = fts_query(query)
    if not q:
        return []
    try:
        ranked = conn.execute(
            """SELECT f.beat_id AS id, bm25(beats_fts) AS rank
               FROM beats_fts f WHERE beats_fts MATCH ? ORDER BY rank LIMIT ?""",
            (q, limit * 4),
        ).fetchall()
    except Exception:
        return []
    ids = [r["id"] for r in ranked]
    if not ids:
        return []
    placeholders = ",".join("?" for _ in ids)
    allowed = {
        r["id"] for r in conn.execute(
            f"SELECT b.id FROM beats b WHERE b.id IN ({placeholders}) AND {conds}",
            ids + list(params),
        )
    }
    return [i for i in ids if i in allowed][:limit]


def _tier3(
    conn,
    query: str,
    conds: str,
    params: list[Any],
    limit: int,
) -> list[str]:
    candidate_ids = [
        r["id"] for r in conn.execute(
            f"SELECT b.id FROM beats b WHERE {conds}", params
        )
    ]
    if not candidate_ids:
        return []

    qvec, model = embedding.embed_query_sync(query)
    vectors = db.load_embeddings(conn, "beat", model, candidate_ids)
    scored = [(bid, cosine(qvec, vec)) for bid, vec in vectors.items()]
    if model != embedding.LOCAL_MODEL:
        # Old cards may only have the local fallback vector.
        missing = [bid for bid in candidate_ids if bid not in vectors]
        if missing:
            local_q = local_embedding(query, EMBED_DIM)
            for bid, vec in db.load_embeddings(
                conn, "beat", embedding.LOCAL_MODEL, missing
            ).items():
                scored.append((bid, cosine(local_q, vec) * 0.85))
    scored.sort(key=lambda kv: kv[1], reverse=True)
    return [bid for bid, score in scored[:limit] if score > 0.02]


def search(
    query: str = "",
    *,
    kind: str | None = "trope",
    beat_type: str | None = None,
    min_intensity: int = 0,
    min_quality: float = 0,
    precision: int = 2,
    limit: int = 8,
    novel_id: str | None = None,
    novel_ids: list[str] | None = None,
) -> dict[str, Any]:
    query = (query or "").strip()
    precision = max(1, min(3, int(precision or 2)))
    limit = max(1, min(30, int(limit or 8)))
    kind = resolve_kind(kind) if kind else None
    conds, params = _base_filters(
        kind, beat_type, min_intensity, min_quality, novel_id, novel_ids
    )
    label = PRECISION_LABEL[precision]

    with db.db() as conn:
        lists: dict[str, list[str]] = {}
        if precision == 1:
            lists["filters"] = _tier1(conn, query, conds, params, limit)
        elif precision == 2:
            lists["bm25"] = _tier2(conn, _expand_query(query), conds, params, limit)
            if not lists["bm25"] and query:
                lists["filters"] = _tier1(conn, query, conds, params, limit)
            elif not query:
                lists["filters"] = _tier1(conn, query, conds, params, limit)
        else:
            expanded = _expand_query(query)
            lists["bm25"] = _tier2(conn, expanded, conds, params, max(limit * 3, 12))
            lists["vector"] = _tier3(conn, expanded, conds, params, max(limit * 4, 16))
            if not lists["bm25"] and not lists["vector"]:
                lists["filters"] = _tier1(conn, query, conds, params, limit)

        all_ids = list(dict.fromkeys(i for ids in lists.values() for i in ids))
        beats = _hydrate(conn, all_ids)

    if not beats:
        return {"query": query, "precision": precision, "label": label, "results": []}

    meta = resolve_type(beat_type)
    if meta is None and query and (kind in (None, "trope")):
        meta = next(
            (t for t in BEAT_TYPES
             if t["name"] in query or any(c in query for c in t["cues"])),
            None,
        )
    scores: dict[str, float] = {}
    matched: dict[str, list[str]] = {}
    for source, ids in lists.items():
        for rank, bid in enumerate(ids):
            if bid not in beats:
                continue
            scores[bid] = scores.get(bid, 0.0) + 1.0 / (60 + rank)
            matched.setdefault(bid, []).append(source)

    for bid, beat in beats.items():
        s = scores.get(bid, 0.0)
        s += float(beat.get("quality") or 0) * 0.002
        s += beat["intensity"] * 0.012
        if meta and beat["type"] == meta["key"]:
            s += 0.25
        if query:
            if query in beat["title"]:
                s += 0.15
            if query in (beat.get("tags") or []):
                s += 0.05
        scores[bid] = s

    ordered = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)

    # Diversity: avoid one source novel monopolising the result set.
    results: list[dict[str, Any]] = []
    per_novel: dict[str, int] = {}
    for bid, score in ordered:
        beat = beats[bid]
        nid = beat["novel_id"]
        if per_novel.get(nid, 0) >= 2 and len(per_novel) > 1 and len(results) >= 3:
            continue
        per_novel[nid] = per_novel.get(nid, 0) + 1
        beat["score"] = round(score, 4)
        beat["matched_by"] = matched.get(bid, [])
        results.append(beat)
        if len(results) >= limit:
            break

    return {"query": query, "precision": precision, "label": label, "results": results}


def get_beat(beat_id: str) -> dict[str, Any] | None:
    with db.db() as conn:
        r = conn.execute(
            """SELECT b.*, n.title AS novel_title, n.author AS novel_author
               FROM beats b JOIN novels n ON n.id=b.novel_id WHERE b.id=?""",
            (beat_id,),
        ).fetchone()
        d = db.row(r)
        if not d:
            return None
        d["kind"] = d.get("kind") or "trope"
        d["kind_name"] = card_kind_name(d["kind"])
        d["kind_color"] = card_kind_color(d["kind"])
        d["type_name"] = type_name(d["type"]) if d["kind"] == "trope" else d["kind_name"]
        d["type_color"] = BY_KEY.get(d["type"], {}).get("color", d["kind_color"])
        scene = conn.execute("SELECT text FROM scenes WHERE id=?", (d.get("scene_id") or "",)).fetchone()
        d["scene_text"] = scene["text"] if scene else ""
        chapter = conn.execute("SELECT chapter_title FROM beats WHERE id=?", (beat_id,)).fetchone()
        d["chapter_title"] = chapter["chapter_title"] if chapter else ""
        return d


def stats() -> dict[str, Any]:
    with db.db() as conn:
        novels = conn.execute(
            "SELECT COUNT(*) AS c FROM novels WHERE kind='kb'"
        ).fetchone()["c"]
        scenes = conn.execute("SELECT COUNT(*) AS c FROM scenes").fetchone()["c"]
        kind_rows = conn.execute(
            "SELECT COALESCE(kind,'trope') AS kind, COUNT(*) AS c FROM beats GROUP BY kind"
        ).fetchall()
        type_rows = conn.execute(
            "SELECT type, COUNT(*) AS c FROM beats WHERE COALESCE(kind,'trope')='trope'"
            " GROUP BY type ORDER BY c DESC"
        ).fetchall()
        avg_quality = conn.execute(
            "SELECT AVG(quality) AS q FROM beats WHERE quality > 0"
        ).fetchone()["q"]
    kind_counts = {r["kind"]: r["c"] for r in kind_rows}
    total = sum(kind_counts.values())
    return {
        "novels": novels,
        "beats": kind_counts.get("trope", 0),
        "stories": kind_counts.get("story", 0),
        "characters": kind_counts.get("character", 0),
        "cards": total,
        "scenes": scenes,
        "avg_quality": round(float(avg_quality or 0), 1),
        "kinds": [
            {"key": k["key"], "name": k["name"], "color": k["color"],
             "count": kind_counts.get(k["key"], 0)}
            for k in CARD_KINDS
        ],
        "types": [
            {"key": r["type"], "name": type_name(r["type"]), "count": r["c"]}
            for r in type_rows
        ],
    }


def _format_card(b: dict[str, Any], index: int, *, with_excerpt: bool = True) -> list[str]:
    kind = b.get("kind") or "trope"
    payload = b.get("payload") or {}
    quality = b.get("quality") or 0
    head = (
        f"{index}. 【{b.get('kind_name') or card_kind_name(kind)}"
        f"{'｜' + b['type_name'] if kind == 'trope' else ''}"
        f"｜质量 {quality:g}｜《{b.get('novel_title','')}》{b.get('chapter_title','')}】{b['title']}"
    )
    lines = [head]
    if kind == "story":
        lines.append(f"   故事梗概：{b['summary']}")
        if payload.get("goal"):
            lines.append(f"   主角目标：{payload['goal']}")
        steps = payload.get("steps") or []
        lines.append(f"   剧情点（{len(steps)} 点）：")
        for si, step in enumerate(steps, 1):
            phase = f"[{step.get('phase')}]" if step.get("phase") else ""
            lines.append(f"     {si}. {phase}{step.get('title','')}：{step.get('description','')}")
            for sub in step.get("substeps") or []:
                lines.append(f"        - {sub}")
        if payload.get("outcome"):
            lines.append(f"   最终结局：{payload['outcome']}")
        lines_obj = payload.get("lines") or {}
        if lines_obj.get("bright") or lines_obj.get("dark"):
            lines.append(f"   明线：{lines_obj.get('bright','')}")
            lines.append(f"   暗线：{lines_obj.get('dark','')}")
        impact = payload.get("impact") or {}
        for label, key in (("角色影响", "characters"), ("剧情影响", "plot"), ("格局影响", "world")):
            if impact.get(key):
                lines.append(f"   {label}：{impact[key]}")
        quotes = payload.get("quotes") or []
        if with_excerpt and quotes:
            lines.append("   原文引用：")
            for q in quotes[:4]:
                if isinstance(q, dict):
                    ch = f"（{q.get('chapter')}）" if q.get("chapter") else ""
                    lines.append(f"     「{truncate(str(q.get('text') or ''), 100)}」{ch}")
                elif q:
                    lines.append(f"     「{truncate(str(q), 100)}」")
    elif kind == "character":
        lines.append(f"   一句话：{b['summary']}")
        if payload.get("contrast"):
            lines.append(f"   反差：{payload['contrast']}")
        for label, key in (("图什么", "wants"), ("不干啥", "avoids"), ("有啥毛病", "flaws"),
                           ("说话", "speech"), ("办事", "action"), ("在书里干啥用", "usage")):
            if payload.get(key):
                lines.append(f"   {label}：{payload[key]}")
        traits = payload.get("traits") or []
        if traits:
            lines.append(f"   性格：{'、'.join(traits)}")
        if with_excerpt and payload.get("evidence"):
            lines.append(f"   原文佐证：「{truncate(payload['evidence'][0], 100)}」")
    else:
        lines.append(f"   桥段梗概：{b['summary']}")
        if payload.get("hook"):
            lines.append(f"   情绪钩子：{payload['hook']}")
        if payload.get("conflict"):
            lines.append(f"   核心冲突：{payload['conflict']}")
        if payload.get("release"):
            lines.append(f"   爽点释放：{payload['release']}")
        if payload.get("loop"):
            lines.append(f"   局部闭环：{payload['loop']}")
        lines.append(f"   爽感机制：{b['mechanism']}")
        lines.append(f"   可迁移模板：{b['template']}")
        if with_excerpt and b.get("excerpt"):
            lines.append(f"   原文：「{truncate(b['excerpt'], 120)}」")
    lines.append(f"   [beat_id: {b['id']}]")
    return lines


def format_cards(results: list[dict[str, Any]], *, with_excerpt: bool = True) -> str:
    if not results:
        return "知识库中没有命中的卡片。可以换个说法，或先用「导入拆书」添加参考作品。"
    lines: list[str] = []
    for i, b in enumerate(results, 1):
        lines.extend(_format_card(b, i, with_excerpt=with_excerpt))
    return "\n".join(lines)
