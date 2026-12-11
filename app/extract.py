"""爽点抽取引擎。

两层设计：
1. 规则层：爽点词库 + 结构信号（旁观者反应、压制信号、章末位置、对话密度）。
   永远可用，毫秒级，保证离线也能拆书。
2. 模型层：把场景批量交给 LLM，产出标题、概要、爽感机制、可迁移模板。
   有 API Key 时自动启用，失败则逐批回退到规则结果。
"""

from __future__ import annotations

import json
import re
from typing import Any, Callable

from . import db, llm
from .taxonomy import (
    BEAT_TYPES,
    BY_KEY,
    REACTION_CUES,
    SUPPRESS_CUES,
    prompt_catalog,
    resolve_type,
    type_name,
)
from .textproc import (
    extract_entities,
    fts_text,
    local_embedding,
    split_chapters,
    split_scenes,
    split_sentences,
    truncate,
    word_count,
)

EMBED_MODEL = "local-hash-384"

Progress = Callable[[float, str], None] | None


def _count_cues(text: str, cues: list[str]) -> tuple[int, list[str]]:
    hits = [c for c in cues if c in text]
    count = sum(text.count(c) for c in hits)
    return count, hits


def _golden_sentence(sentences: list[str], type_cues: list[str]) -> str:
    best, best_score = "", -1.0
    for s in sentences:
        if not (6 <= len(s.strip()) <= 120):
            continue
        score = 0.0
        for cues, weight in (
            (type_cues, 1.2),
            (REACTION_CUES, 0.8),
            (SUPPRESS_CUES, 0.7),
        ):
            count, _ = _count_cues(s, cues)
            score += count * weight
        if "！" in s or "!" in s:
            score += 0.6
        if "？" in s or "?" in s:
            score += 0.3
        # Mild preference for sentences that sit in the middle of a scene.
        score += min(len(s), 60) / 200
        if score > best_score:
            best, best_score = s.strip(), score
    if not best and sentences:
        best = max(sentences, key=len).strip()
    return best


def _excerpt_around(scene: str, sentence: str, limit: int = 260) -> str:
    idx = scene.find(sentence)
    if idx < 0:
        return truncate(scene, limit)
    half = max(0, (limit - len(sentence)) // 2)
    start = max(0, idx - half)
    end = min(len(scene), idx + len(sentence) + half)
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(scene) else ""
    return f"{prefix}{scene[start:end].strip()}{suffix}"


STRONG_CUES: dict[str, tuple[str, ...]] = {
    "face_slap": ("打脸", "跪下", "跪地", "求饶", "悔恨", "也配", "怎么可能", "废物", "眼瞎"),
    "flex": ("淡淡", "随手", "一招", "秒杀", "碾压", "不值一提", "何足挂齿", "不过如此", "轻描淡写"),
    "level_up": ("突破", "晋级", "破境", "顿悟", "晋升", "踏入", "修为大进", "实力暴涨", "筑基", "结丹"),
    "treasure": ("获得", "得到", "到手", "拿下", "夺得", "抢到", "收下", "换取", "传承", "宝箱",
                 "灵药", "丹方", "洗髓丹", "至宝", "秘境"),
    "comeback": ("绝境", "必死", "反杀", "翻盘", "逆转", "底牌", "退无可退", "最后一击", "死局",
                 "围杀", "截杀", "杀意"),
    "reveal": ("真实身份", "少主", "传人", "继承人", "原来是", "竟是", "揭开", "真面目", "拜见"),
    "recruit": ("收服", "归顺", "臣服", "效忠", "拜师", "追随", "愿为", "誓死"),
    "revenge": ("报仇", "血债", "仇人", "偿命", "雪耻", "血海深仇"),
    "romance": ("心跳", "脸红", "告白", "亲吻", "拥抱", "喜欢", "心动"),
    "rescue": ("赶来", "救下", "护住", "挡在", "谁敢", "动她", "动他", "护短"),
    "cheat": ("系统", "签到", "面板", "叮", "绑定", "觉醒", "认主", "老爷爷", "戒指", "剑匣", "传承"),
    "scheme": ("布局", "算计", "将计就计", "圈套", "收网", "请君入瓮", "料定", "早就"),
    "awe": ("鸦雀无声", "死寂", "无人敢", "噤声", "敬畏", "全场"),
    "hook": ("就在这时", "忽然", "与此同时", "不知道的是", "远处", "门外", "脚步声", "冷笑声", "缓缓响起"),
    "slice": ("吃饭", "聊天", "逛街", "玩笑", "喝茶"),
}


def _has(text: str, words: tuple[str, ...]) -> bool:
    return any(w in text for w in words)


CN_NUM = {"零": 0, "〇": 0, "一": 1, "二": 2, "三": 3, "四": 4,
          "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}


def _ascending_tiers(scene: str) -> bool:
    vals: list[int] = []
    for m in re.finditer(r"炼气([零〇一二三四五六七八九十0-9]+)层", scene):
        raw = m.group(1)
        if raw.isdigit():
            vals.append(int(raw))
        elif raw in CN_NUM:
            vals.append(CN_NUM[raw])
    run = 1
    for a, b in zip(vals, vals[1:]):
        run = run + 1 if b == a + 1 else 1
        if run >= 3:
            return True
    return False


def _gate(key: str, scene: str, reaction_count: int, suppress_count: int,
          is_chapter_end: bool) -> bool:
    """Each type must show its characteristic signal, not just a shared noun."""
    if key == "face_slap":
        return (
            (suppress_count >= 2 and reaction_count >= 1)
            or (suppress_count >= 1 and reaction_count >= 2)
            or _has(scene, ("打脸", "跪下", "跪地", "求饶"))
        )
    if key == "flex":
        return _has(scene, STRONG_CUES["flex"]) and (reaction_count >= 1 or "！" in scene)
    if key == "level_up":
        if _has(scene, ("碎裂", "被废", "动手脚", "丹田尽毁")) and not _has(
                scene, ("突破成功", "破境", "实力暴涨", "终于突破")):
            return False
        if _ascending_tiers(scene):
            return True
        return _has(scene, STRONG_CUES[key])
    if key in ("treasure", "comeback", "recruit", "revenge", "romance", "rescue", "scheme"):
        return _has(scene, STRONG_CUES[key])
    if key == "reveal":
        return _has(scene, STRONG_CUES["reveal"]) and reaction_count >= 1
    if key == "cheat":
        return _has(scene, STRONG_CUES["cheat"]) and _has(
            scene, ("获得", "开启", "觉醒", "绑定", "认主", "出现", "声音",
                    "奖励", "滑开", "打开", "苏醒", "响起", "剑灵"))
    if key == "awe":
        return reaction_count >= 3
    if key == "hook":
        return is_chapter_end
    if key == "slice":
        return _has(scene, STRONG_CUES["slice"])
    return False


def _clean_sentence(text: str) -> str:
    text = text.strip()
    text = re.sub(r'^[\s“”"「」『』：:，,。；;！!？?—…　]+', "", text)
    text = re.sub(r'[\s“”"「」『』]+$', "", text)
    return text.replace("\n", "")


def _title_phrase(sentences: list[str], key: str, entities: list[str]) -> str:
    strong = STRONG_CUES.get(key, ())
    best, best_score = "", -1.0
    for s in sentences:
        clean = _clean_sentence(s)
        if not (4 <= len(clean) <= 80):
            continue
        clauses = re.split(r"[，,。；;：:！!？?]", clean)
        for clause in clauses:
            clause = clause.strip().strip("“”\"「」『』 ")
            clause = re.sub(r"^[：:，,。；;！!？?—…　]+", "", clause)
            if not (4 <= len(clause) <= 16):
                continue
            score = sum(1.6 for w in strong if w in clause)
            if any(e in clause for e in entities):
                score += 0.6
            score += 0.4 if "！" in clause else 0.0
            score += min(len(clause), 16) / 60
            if score > best_score:
                best, best_score = clause, score
    if not best:
        for s in sentences:
            clean = _clean_sentence(s)
            if 6 <= len(clean) <= 20:
                return clean
        return ""
    return best


def _summary_for(sentences: list[str], golden: str) -> str:
    try:
        idx = sentences.index(golden)
    except ValueError:
        idx = 0
    parts: list[str] = []
    if idx > 0:
        prev = _clean_sentence(sentences[idx - 1])
        if 6 <= len(prev) <= 60:
            parts.append(prev)
    parts.append(golden)
    if idx + 1 < len(sentences):
        nxt = _clean_sentence(sentences[idx + 1])
        if 6 <= len(nxt) <= 50 and _count_cues(nxt, REACTION_CUES)[0] > 0:
            parts.append(nxt)
    return truncate("".join(parts), 150)


def detect_rule_beats(
    scene: str,
    *,
    chapter_idx: int = 0,
    scene_idx: int = 0,
    scene_count: int = 0,
    is_chapter_end: bool = False,
    chapter_title: str = "",
) -> list[dict[str, Any]]:
    """Return 0-2 beat candidates for one scene."""
    scene = scene.strip()
    if len(scene) < 40:
        return []

    sentences = split_sentences(scene)
    reaction_count, _ = _count_cues(scene, REACTION_CUES)
    suppress_count, _ = _count_cues(scene, SUPPRESS_CUES)
    exclam = scene.count("！") + scene.count("!")
    dialogue = scene.count("“") + scene.count("「") + scene.count('"')

    scores: dict[str, float] = {}
    cue_hits: dict[str, list[str]] = {}
    gates: dict[str, bool] = {}

    for t in BEAT_TYPES:
        key = t["key"]
        cue_set = tuple(dict.fromkeys(list(t["cues"]) + list(STRONG_CUES.get(key, ()))))
        count, hits = _count_cues(scene, cue_set)
        cue_hits[key] = hits
        gate = _gate(key, scene, reaction_count, suppress_count, is_chapter_end)
        gates[key] = gate
        score = 0.0

        if key == "face_slap":
            score = suppress_count * 0.9 + reaction_count * 0.8 + count * 0.5
            if suppress_count and reaction_count:
                score += 0.9
        elif key == "flex":
            score = count * 1.1 + reaction_count * 0.45
        elif key == "level_up":
            score = count * 1.0 + (0.8 if _has(scene, STRONG_CUES["level_up"]) else 0.0)
            if _ascending_tiers(scene):
                score += 1.6
        elif key == "treasure":
            score = count * 1.0 + (0.7 if _has(scene, ("获得", "到手", "夺得", "抢到", "换取", "收下")) else 0.0)
        elif key == "comeback":
            score = count * 2.0 + (1.2 if _has(
                scene, ("退无可退", "绝境", "必死", "底牌", "围杀")) else 0.0)
            score += 0.4 if _has(scene, ("血", "死", "杀")) else 0.0
        elif key == "reveal":
            score = count * 1.1 + reaction_count * 0.35 + suppress_count * 0.3
        elif key == "recruit":
            score = count * 1.2
        elif key == "revenge":
            score = count * 1.2
        elif key == "romance":
            score = count * 0.9
        elif key == "rescue":
            score = count * 1.1 + (0.5 if _has(scene, ("怒", "杀意", "冷声")) else 0.0)
        elif key == "cheat":
            score = count * 1.5 + (1.0 if _has(
                scene, ("叮", "认主", "绑定", "觉醒", "开启", "剑灵")) else 0.0)
        elif key == "scheme":
            score = count * 1.2
        elif key == "awe":
            score = reaction_count * 0.7 + count * 0.6
        elif key == "hook":
            score = count * 0.6 + (2.2 if is_chapter_end else 0.0)
        elif key == "slice":
            score = count * 0.6

        if key not in ("slice", "hook"):
            if exclam >= 2:
                score += 0.3
            if dialogue >= 4:
                score += 0.15
            if len(scene) < 150:
                score *= 0.75
        if not gate:
            score *= 0.25
        scores[key] = score

    ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
    chosen: list[tuple[str, float]] = []
    for key, score in ranked:
        if score < 2.1:
            break
        if chosen:
            if key in ("awe", "slice") and chosen[0][0] in ("face_slap", "flex", "comeback", "reveal"):
                break
            if score < 3.6 or scores[chosen[0][0]] - score < 1.0:
                continue
        chosen.append((key, score))
        if len(chosen) >= 2:
            break

    if (is_chapter_end and "hook" not in [c[0] for c in chosen]
            and scores.get("hook", 0) >= 2.1 and chosen
            and chosen[0][0] != "awe"):
        chosen.append(("hook", scores["hook"]))

    beats: list[dict[str, Any]] = []
    for key, score in chosen:
        meta = BY_KEY[key]
        type_cues = list(meta["cues"]) + (
            REACTION_CUES if key in ("face_slap", "awe", "flex") else []
        )
        golden = _golden_sentence(sentences, type_cues)
        entities = extract_entities(scene)
        phrase = _title_phrase(sentences, key, entities)
        title = f"{meta['name']}·{phrase}" if phrase else meta["name"]
        tags = list(dict.fromkeys([meta["name"]] + entities + cue_hits.get(key, [])[:3]))

        intensity = max(1, min(5, round(1 + score * 0.62)))
        position = (
            round((scene_idx + 1) / scene_count, 3)
            if scene_count else (1.0 if is_chapter_end else 0.5)
        )

        beats.append({
            "type": key,
            "title": truncate(title, 30),
            "summary": _summary_for(sentences, golden),
            "mechanism": meta["mechanism"],
            "template": meta["template"],
            "excerpt": _excerpt_around(scene, golden),
            "tags": tags,
            "intensity": intensity,
            "position": position,
            "score": round(score, 2),
            "source": "rule",
        })
    return beats


# --------------------------------------------------------------------------
# LLM refinement
# --------------------------------------------------------------------------

SYSTEM_PROMPT = (
    "你是资深网文编辑，擅长把情节拆成可复用的爽点结构。"
    "你只输出严格合法的 JSON，不输出解释。"
)


def build_prompt(novel_title: str, chapter_title: str, scenes: list[dict[str, Any]]) -> str:
    blocks = []
    for s in scenes:
        blocks.append(f"【场景 {s['index']}】\n{s['text'][:1400]}")
    return f"""拆解小说《{novel_title}》{chapter_title} 中的爽点。

爽点类型（type 只能取 key）：
{prompt_catalog()}

对每个场景识别 0-2 个最突出的爽点，输出 JSON 数组，元素字段：
- scene_index: 整数，对应上面的场景序号
- type: 上面的 key，如 face_slap / level_up
- title: 12-20 字，具体、有画面感，不要用"某某场景"这种空话
- summary: 60-120 字，写清：谁在什么处境下做了什么，造成了什么反应
- mechanism: 30-60 字，说明这段为什么爽
- template: 30-60 字，用箭头串联的可迁移剧情模板
- intensity: 1-5 的整数
- tags: 3-5 个短标签
- quote: 最能代表该爽点的原文句子，不超过 80 字，必须来自原文

要求：
1. 只标真正有情绪兑现的段落，铺垫、过场、纯说明不给爽点。
2. 同一场景最多 2 个，宁缺毋滥。
3. 如果整章没有明显爽点，输出 []。
4. 只输出 JSON 数组。

{chr(10).join(blocks)}"""


async def llm_extract_chapter(
    novel_title: str,
    chapter_title: str,
    scenes: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    content = await llm.chat(
        [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": build_prompt(novel_title, chapter_title, scenes)},
        ],
        temperature=0.2,
        max_tokens=2600,
    )
    items = llm.parse_json_array(content)
    out: list[dict[str, Any]] = []
    valid_indexes = {s["index"] for s in scenes}
    by_index = {s["index"]: s for s in scenes}
    for item in items:
        meta = resolve_type(str(item.get("type") or ""))
        if meta is None:
            continue
        idx = item.get("scene_index")
        try:
            idx = int(idx)
        except (TypeError, ValueError):
            continue
        if idx not in valid_indexes:
            continue
        scene = by_index[idx]["text"]
        quote = str(item.get("quote") or "").strip()
        if quote and quote not in scene:
            # keep only quotes that actually come from the source
            quote = ""
        title = truncate(str(item.get("title") or "").strip(), 24) or truncate(
            quote or scene, 18
        )
        tags = item.get("tags") or []
        if not isinstance(tags, list):
            tags = [str(tags)]
        try:
            intensity = int(item.get("intensity") or meta["default_intensity"])
        except (TypeError, ValueError):
            intensity = meta["default_intensity"]
        out.append({
            "_scene_index": idx,
            "type": meta["key"],
            "title": title,
            "summary": truncate(str(item.get("summary") or ""), 160),
            "mechanism": truncate(str(item.get("mechanism") or meta["mechanism"]), 120),
            "template": truncate(str(item.get("template") or meta["template"]), 120),
            "excerpt": _excerpt_around(scene, quote) if quote else truncate(scene, 240),
            "tags": [str(t)[:12] for t in tags][:5],
            "intensity": max(1, min(5, intensity)),
            "position": by_index[idx]["position"],
            "score": 0.0,
            "source": "llm",
        })
    return out


# --------------------------------------------------------------------------
# Pipeline
# --------------------------------------------------------------------------

def _insert_beat(
    conn,
    novel_id: str,
    chapter_id: str,
    chapter_title: str,
    scene_id: str,
    beat: dict[str, Any],
) -> str:
    beat_id = db.new_id("beat")
    conn.execute(
        """INSERT INTO beats(id, novel_id, chapter_id, scene_id, type, title, summary,
             mechanism, template, excerpt, tags, intensity, position, source,
             chapter_title, created_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            beat_id, novel_id, chapter_id, scene_id, beat["type"], beat["title"],
            beat["summary"], beat["mechanism"], beat["template"], beat["excerpt"],
            db.json_dumps(beat.get("tags") or []), int(beat["intensity"]),
            float(beat.get("position") or 0), beat.get("source", "rule"),
            chapter_title, db.now(),
        ),
    )
    token_source = " ".join([
        beat["title"], beat["summary"], beat["mechanism"], beat["template"],
        " ".join(beat.get("tags") or []), type_name(beat["type"]),
        beat.get("excerpt", ""),
    ])
    db.sync_beat_fts(conn, beat_id, fts_text(token_source))
    embedding_text = " ".join([
        type_name(beat["type"]), beat["title"], beat["summary"],
        beat["mechanism"], beat["template"], " ".join(beat.get("tags") or []),
    ])
    db.save_embedding(conn, "beat", beat_id, EMBED_MODEL, local_embedding(embedding_text))
    return beat_id


async def extract_novel(
    novel_id: str,
    *,
    use_llm: bool = True,
    progress: Progress = None,
) -> dict[str, Any]:
    settings = llm.resolve_llm()
    llm_ready = use_llm and settings.enabled

    def report(p: float, msg: str) -> None:
        if progress:
            progress(p, msg)

    report(0.02, "读取全文")
    with db.db() as conn:
        novel = db.row(conn.execute("SELECT * FROM novels WHERE id=?", (novel_id,)).fetchone())
        if not novel:
            raise ValueError("novel not found")
        conn.execute("DELETE FROM beats_fts WHERE beat_id IN (SELECT id FROM beats WHERE novel_id=?)", (novel_id,))
        conn.execute("DELETE FROM beats WHERE novel_id=?", (novel_id,))
        conn.execute("DELETE FROM scenes WHERE novel_id=?", (novel_id,))
        conn.execute("DELETE FROM chapters WHERE novel_id=?", (novel_id,))
        conn.execute("DELETE FROM embeddings WHERE owner_type='beat' AND owner_id NOT IN (SELECT id FROM beats)")

    text = novel["content"]
    chapters = split_chapters(text)
    if not chapters:
        raise ValueError("正文为空，无法拆解")

    total_chapters = len(chapters)
    beat_count = 0
    type_counts: dict[str, int] = {}
    llm_used = False
    llm_failed = False

    for ci, chapter in enumerate(chapters):
        chapter_title = chapter["title"]
        report(0.05 + 0.85 * (ci / max(1, total_chapters)), f"拆解 {chapter_title}")
        scenes_text = split_scenes(chapter["content"])
        if not scenes_text:
            continue

        chapter_id = db.new_id("chap")
        with db.db() as conn:
            conn.execute(
                "INSERT INTO chapters(id, novel_id, idx, title, content, word_count) VALUES (?,?,?,?,?,?)",
                (chapter_id, novel_id, ci, chapter_title, chapter["content"], word_count(chapter["content"])),
            )
            scene_rows = []
            for si, stext in enumerate(scenes_text):
                sid = db.new_id("scene")
                conn.execute(
                    "INSERT INTO scenes(id, chapter_id, novel_id, idx, text, word_count) VALUES (?,?,?,?,?,?)",
                    (sid, chapter_id, novel_id, si, stext, word_count(stext)),
                )
                scene_rows.append({"id": sid, "index": si, "text": stext})

        rule_beats: dict[int, list[dict[str, Any]]] = {}
        for si, stext in enumerate(scenes_text):
            cands = detect_rule_beats(
                stext,
                chapter_idx=ci,
                scene_idx=si,
                scene_count=len(scenes_text),
                is_chapter_end=(si == len(scenes_text) - 1),
                chapter_title=chapter_title,
            )
            if cands:
                rule_beats[si] = cands

        llm_beats: dict[int, list[dict[str, Any]]] = {}
        if llm_ready:
            try:
                payload = [
                    {
                        "index": si,
                        "text": stext,
                        "position": round((si + 1) / len(scenes_text), 3),
                    }
                    for si, stext in enumerate(scenes_text)
                ]
                extracted = await llm_extract_chapter(novel["title"], chapter_title, payload)
                llm_beats = _group_by_scene(extracted, scenes_text)
                llm_used = llm_used or bool(extracted)
            except Exception:
                llm_failed = True
                llm_beats = {}

        # One card per beat type per chapter: a card is a reusable structure,
        # not a sentence-level tag. Keep the strongest instance.
        candidates: list[tuple[int, dict, dict]] = []
        for si, srow in enumerate(scene_rows):
            chosen = llm_beats.get(si) or rule_beats.get(si) or []
            for beat in chosen[:2]:
                beat["position"] = round(
                    (ci + (si + 1) / max(1, len(scene_rows))) / max(1, total_chapters),
                    3,
                )
                candidates.append((si, srow, beat))

        best: dict[str, tuple[tuple, int, dict, dict]] = {}
        for si, srow, beat in candidates:
            rank = (int(beat["intensity"]), float(beat.get("score") or 0))
            key = beat["type"]
            if key not in best or rank > best[key][0]:
                best[key] = (rank, si, srow, beat)

        with db.db() as conn:
            for _, _si, srow, beat in sorted(best.values(), key=lambda x: x[1]):
                _insert_beat(conn, novel_id, chapter_id, chapter_title, srow["id"], beat)
                beat_count += 1
                type_counts[type_name(beat["type"])] = type_counts.get(type_name(beat["type"]), 0) + 1

    synopsis = novel.get("synopsis") or ""
    if not synopsis and chapters:
        first = re.sub(r"\s+", " ", chapters[0]["content"])
        synopsis = truncate(first, 140)

    with db.db() as conn:
        conn.execute(
            "UPDATE novels SET word_count=?, synopsis=?, status='ready', updated_at=? WHERE id=?",
            (word_count(text), synopsis, db.now(), novel_id),
        )

    report(1.0, "拆解完成")
    return {
        "novel_id": novel_id,
        "chapters": total_chapters,
        "beats": beat_count,
        "types": type_counts,
        "llm_used": llm_used,
        "llm_failed": llm_failed,
        "engine": "llm+rule" if llm_used else "rule",
    }


def _group_by_scene(
    extracted: list[dict[str, Any]],
    scenes_text: list[str],
) -> dict[int, list[dict[str, Any]]]:
    """The LLM result carries scene_index; map it back to local scene order."""
    grouped: dict[int, list[dict[str, Any]]] = {}
    for b in extracted:
        idx = b.pop("_scene_index", None)
        if idx is None or not (0 <= idx < len(scenes_text)):
            excerpt = re.sub(r"…", "", b.get("excerpt") or "")
            core = excerpt[: max(8, min(40, len(excerpt)))]
            idx = None
            for i, s in enumerate(scenes_text):
                if core and core in s:
                    idx = i
                    break
        if idx is None:
            continue
        b["position"] = round((idx + 1) / max(1, len(scenes_text)), 3)
        grouped.setdefault(idx, []).append(b)
    return grouped


def analyze_text(text: str) -> dict[str, Any]:
    """Rule-only analysis for draft diagnostics (used by tools and UI)."""
    scenes = split_scenes(text or "")
    beats: list[dict[str, Any]] = []
    for i, scene in enumerate(scenes):
        for b in detect_rule_beats(
            scene, scene_idx=i, scene_count=len(scenes),
            is_chapter_end=(i == len(scenes) - 1),
        ):
            beats.append({**b, "scene_index": i, "scene_text": scene})
    beats.sort(key=lambda b: b["score"], reverse=True)
    wc = word_count(text)
    density = round(len(beats) / (wc / 1000), 2) if wc else 0.0
    counts: dict[str, int] = {}
    for b in beats:
        name = type_name(b["type"])
        counts[name] = counts.get(name, 0) + 1
    return {
        "word_count": wc,
        "scenes": len(scenes),
        "beats": beats,
        "beat_count": len(beats),
        "density_per_1k": density,
        "type_counts": counts,
    }
