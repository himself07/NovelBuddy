"""爽点抽取引擎。

两层设计：
1. 规则层：爽点词库 + 结构信号（旁观者反应、压制信号、章末位置、对话密度）。
   永远可用，毫秒级，保证离线也能拆书。
2. 模型层：把场景批量交给 LLM，产出标题、概要、爽感机制、可迁移模板。
   有 API Key 时自动启用，失败则逐批回退到规则结果。
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import warnings
from typing import Any, Callable

try:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", SyntaxWarning)
        import jieba.posseg as pseg
    _HAS_POSSEG = True
except Exception:  # pragma: no cover - optional dependency
    pseg = None
    _HAS_POSSEG = False

from . import cards as cards_module
from . import db, embedding, extract_state, llm, usage
from .taxonomy import (
    BEAT_TYPES,
    BY_KEY,
    REACTION_CUES,
    ROLE_GUIDE,
    SUPPRESS_CUES,
    card_kind_name,
    prompt_catalog,
    resolve_role,
    resolve_type,
    type_name,
)
from .textproc import (
    cosine,
    extract_entities,
    fts_text,
    local_embedding,
    split_chapters,
    split_scenes,
    split_sentences,
    truncate,
    unpack_vector,
    word_count,
)

EMBED_MODEL = "local-hash-384"

# Quality-first: a knowledge base is a curated library, not a dump of every
# scene that contained a keyword. These numbers are deliberately strict.
TROPE_MIN_QUALITY = 52.0
STORY_MIN_QUALITY = 52.0
CHARACTER_MIN_QUALITY = 48.0
MIN_TROPE_CARDS = 8
MAX_TROPE_CARDS = 40
ARC_CHAR_TARGET = 18000
MAX_STORY_CARDS = 12
MAX_CHARACTER_CARDS = 4

Progress = Callable[[float, str], None] | None


def log_extract(
    novel_id: str,
    stage: str,
    status: str,
    message: str,
    detail: dict[str, Any] | None = None,
    job_id: str = "",
) -> None:
    """Persist a human-readable extraction log line; logging must never break a job."""
    if not novel_id:
        return
    try:
        with db.db() as conn:
            conn.execute(
                "INSERT INTO extract_logs(novel_id, job_id, stage, status, message, detail, created_at)"
                " VALUES (?,?,?,?,?,?,?)",
                (
                    novel_id,
                    job_id or "",
                    stage or "",
                    status or "",
                    truncate(message or "", 500),
                    json.dumps(detail or {}, ensure_ascii=False, default=str),
                    db.now(),
                ),
            )
    except Exception:  # noqa: BLE001 - diagnostics must not fail extraction
        pass


def list_extract_logs(novel_id: str, limit: int = 200) -> list[dict[str, Any]]:
    limit = max(1, min(1000, int(limit or 200)))
    with db.db() as conn:
        rows = conn.execute(
            "SELECT id, novel_id, job_id, stage, status, message, detail, created_at"
            " FROM extract_logs WHERE novel_id=? ORDER BY id DESC LIMIT ?",
            (novel_id, limit),
        ).fetchall()
    out: list[dict[str, Any]] = []
    for r in rows:
        d = dict(r)
        try:
            d["detail"] = json.loads(d.get("detail") or "{}")
        except (TypeError, ValueError):
            d["detail"] = {}
        out.append(d)
    return out


class ExtractionCancelled(Exception):
    """The user asked to stop; completed chapters stay in the checkpoint."""


class ExtractionPaused(Exception):
    """A model call failed after retries; the checkpoint can be resumed."""


def _env_int(name: str, default: int, minimum: int = 1) -> int:
    try:
        return max(minimum, int(os.environ.get(name, "") or default))
    except ValueError:
        return default


def _count_cues(text: str, cues: list[str]) -> tuple[int, list[str]]:
    hits = [c for c in cues if c in text]
    count = sum(text.count(c) for c in hits)
    return count, hits


ACTION_VERBS = (
    "抬手", "抬起", "出手", "一剑", "一拳", "一掌", "拔剑", "亮出", "取出", "拿出",
    "递出", "递给", "一递", "反问", "开口", "冷笑", "沉声", "动手", "爆发", "爆射",
    "闪过", "剑鸣", "一震", "裂开", "跪地", "跪在", "求饶", "破境",
    "突破", "晋级", "收网", "掀桌", "一巴掌", "一挑", "滑开", "放在",
)


RESULT_CUES = (
    "突破", "晋级", "破境", "修为", "炼气", "筑基", "金丹", "元婴", "化神",
    "实力暴涨", "获得", "到手", "传承", "觉醒", "绑定", "认主", "心动",
    "告白", "喜欢", "停下", "睁开眼", "缓缓", "终于",
)


def _loop_index(sentences: list[str], key: str = "") -> int | None:
    """The visible aftermath that confirms a beat actually landed."""
    best_i, best_score = None, 0.0
    n = max(1, len(sentences))
    for i, raw in enumerate(sentences):
        clean = _clean_sentence(raw)
        if not (4 <= len(clean) <= 120):
            continue
        count, _ = _count_cues(clean, REACTION_CUES)
        if count == 0:
            continue
        # Prefer the reaction closest to the scene climax, not the first gasp.
        score = count + (0.5 if "！" in clean else 0) + (i / n) * 0.8
        if score > best_score:
            best_i, best_score = i, score
    if best_i is not None:
        return best_i

    # Growth / acquisition / romance beats close on the state change itself.
    if key in ("level_up", "treasure", "cheat", "romance"):
        for i in range(len(sentences) - 1, -1, -1):
            clean = _clean_sentence(sentences[i])
            if 4 <= len(clean) <= 120 and any(c in clean for c in RESULT_CUES):
                return i
    return None


def _release_index(
    sentences: list[str],
    loop_idx: int,
    key: str,
    type_cues: list[str],
) -> int | None:
    """The action that flips the situation, before the visible aftermath."""
    release_cues = tuple(dict.fromkeys([*type_cues, *STRONG_CUES.get(key, ())]))
    best_i, best_score = None, 0.0
    for i, raw in enumerate(sentences[:loop_idx]):
        clean = _clean_sentence(raw)
        if not (4 <= len(clean) <= 120):
            continue
        rel, _ = _count_cues(clean, release_cues)
        sup, _ = _count_cues(clean, SUPPRESS_CUES)
        act = sum(1 for v in ACTION_VERBS if v in clean)
        dialogue = -0.8 if ("你" in clean or "我" in clean) else 0.0
        score = rel * 2.0 + act * 1.2 - sup * 1.6 + dialogue
        if score > best_score:
            best_i, best_score = i, score
    if best_i is not None:
        return best_i
    # Growth / acquisition beats can close on the state change itself.
    if key in ("level_up", "treasure", "cheat", "romance"):
        return loop_idx
    # Otherwise fall back to the nearest concrete action before the reaction.
    for i in range(loop_idx - 1, -1, -1):
        clean = _clean_sentence(sentences[i])
        if any(v in clean for v in ACTION_VERBS):
            return i
    return loop_idx


def _hook_index(sentences: list[str], release_idx: int) -> int | None:
    """The setup that creates the emotional debt for this release."""
    for i in range(release_idx - 1, -1, -1):
        clean = _clean_sentence(sentences[i])
        if 4 <= len(clean) <= 120 and _count_cues(clean, SUPPRESS_CUES)[0] > 0:
            return i
    for i in range(0, release_idx):
        clean = _clean_sentence(sentences[i])
        if 6 <= len(clean) <= 100:
            return i
    return None


def _readable_summary(hook: str, release: str, loop: str) -> str:
    parts: list[str] = []
    for raw in (hook, release, loop):
        clean = _clean_sentence(raw)
        if clean and clean not in parts:
            parts.append(clean)
    if len(parts) < 2:
        return ""
    return truncate("；".join(parts), 200)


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


def _rule_trope_payload(hook: str, release: str, loop: str) -> dict[str, str]:
    """Fill the 桥段卡 skeleton as far as rules honestly can.

    hook / release / loop are observable in the text; conflict is left empty
    for the model layer because inferring it from cues alone would be guesswork.
    """
    return {
        "hook": truncate(hook, 120),
        "conflict": "",
        "release": truncate(release, 120),
        "loop": truncate(loop, 120),
    }


def _trope_quality(
    beat: dict[str, Any],
    *,
    score: float,
    suppress_count: int,
    reaction_count: int,
    source: str,
) -> float:
    """Deterministic 0-100 quality score for one 桥段卡.

    A card is valuable only if it has a real emotional setup, a release and a
    visible aftermath. Missing any leg costs it points; shared nouns don't save it.
    """
    payload = beat.get("payload") or {}
    q = min(max(score, 0.0), 8.0) / 8.0 * 32
    q += min(max(int(beat.get("intensity") or 1), 1), 5) / 5 * 16
    if suppress_count and reaction_count:
        q += 12
    elif suppress_count or reaction_count:
        q += 5
    q += sum(4 for field in ("hook", "conflict", "release", "loop") if payload.get(field))
    summary = beat.get("summary") or ""
    q += 8 if len(summary) >= 40 else (4 if summary else 0)
    title = beat.get("title") or ""
    if title and len(title) >= 6 and type_name(beat.get("type", "")) not in title[:4]:
        q += 8
    elif title:
        q += 3
    if len(beat.get("excerpt") or "") >= 60:
        q += 6
    if source == "llm":
        q += 8
    return round(min(100.0, q), 1)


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
            if _has(scene, ("少主", "拜见", "真实身份", "继承人", "传人", "本座", "马甲", "家主")):
                # Specific identity evidence beats a generic face-slap read of
                # the same scene (e.g. an ally kneeling in recognition).
                score += 2.4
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
        loop_i = _loop_index(sentences, key)
        if loop_i is None:
            continue
        release_i = _release_index(sentences, loop_i, key, type_cues)
        if release_i is None:
            continue
        release = _clean_sentence(sentences[release_i])
        loop = _clean_sentence(sentences[loop_i])
        if (
            release_i == loop_i
            and not any(v in loop for v in ACTION_VERBS)
            and key not in ("level_up", "treasure", "cheat", "romance")
        ):
            # A reaction without a visible action is an incomplete beat.
            continue
        hook_i = _hook_index(sentences, release_i)
        hook = _clean_sentence(sentences[hook_i]) if hook_i is not None else ""
        summary = _readable_summary(hook, release, loop)
        if not summary:
            continue

        entities = extract_entities(scene)
        phrase = _title_phrase(sentences, key, entities)
        title = f"{meta['name']}·{phrase}" if phrase else meta["name"]
        tags = list(dict.fromkeys([meta["name"]] + entities + cue_hits.get(key, [])[:3]))

        intensity = max(1, min(5, round(1 + score * 0.62)))
        position = (
            round((scene_idx + 1) / scene_count, 3)
            if scene_count else (1.0 if is_chapter_end else 0.5)
        )

        beat = {
            "type": key,
            "title": truncate(title, 30),
            "summary": summary,
            "mechanism": meta["mechanism"],
            "template": meta["template"],
            "excerpt": _excerpt_around(scene, sentences[release_i], 320),
            "tags": tags,
            "intensity": intensity,
            "position": position,
            "score": round(score, 2),
            "source": "rule",
            "payload": _rule_trope_payload(hook, release, loop),
        }
        beat["quality"] = _trope_quality(
            beat,
            score=score,
            suppress_count=suppress_count,
            reaction_count=reaction_count,
            source="rule",
        )
        beats.append(beat)
    return beats


# --------------------------------------------------------------------------
# LLM refinement
# --------------------------------------------------------------------------

SYSTEM_PROMPT = (
    "你是资深网文编辑，擅长把章节拆成可复用的桥段卡。"
    "你只输出严格合法的 JSON，不输出解释。"
)


def build_prompt(
    novel_title: str,
    chapter_title: str,
    scenes: list[dict[str, Any]],
    role_map: dict[str, str] | None = None,
) -> str:
    blocks = []
    for s in scenes:
        blocks.append(f"【场景 {s['index']}】\n{s['text'][:1400]}")
    mapping = "、".join(
        f"{name}→{role}" for name, role in (role_map or {}).items()
    ) or "（未识别，按人物功能自行代称）"
    return f"""从《{novel_title}》{chapter_title} 中挑选真正可复用的“桥段卡”。

桥段卡 = 网文叙事里最小的戏剧单元：1-3 章内完成一次「情绪蓄力—阈值突破—快感释放」。
它不负责完整生命周期，只负责让读者觉得“这一章爽”。

角色映射（正文一律用角色代称，不得出现真实人名）：
{mapping}

类型（type 只能取 key）：
{prompt_catalog()}

收录标准（必须同时满足，宁缺毋滥）：
1. 完整：有明确的情绪债（被轻视/压制/危机）、一次可见的反转/亮底牌、以及反转之后围观者或局势的变化。三者缺一不可。
2. 已兑现：如果场面停在“强光闪过”“就在这时”“忽然……”这种悬念处，还没有写出结果或反应，不要输出——那是钩子，不是完整桥段。
3. 可识别：能写成“压制 → 反转 → 反应”的可迁移公式。
4. 可脱离：换掉人物、世界观和具体冲突，结构依然成立。
5. 可读：summary 必须按“谁在什么处境下 → 做了什么 → 造成什么结果”写清楚，用男主/女主/男反/女反/配角1等角色代称，不得用指代不明的“他/她”。

以下一律不要输出：
- 纯铺垫、过场、日常闲聊、信息说明；
- 只有打脸前戏、没有反转结果或旁观反应的片段；
- 只有打斗过程、没有情绪反转的段落；
- 与本章其他候选结构重复的桥段（同类只留最强的一个）；
- 只有关键词、没有真正情绪兑现的段落。

输出 JSON 数组，每个场景最多 1 个，整章最多 2 个。字段：
- scene_index: 整数，对应场景序号
- type: 上面的 key，如 face_slap / level_up
- title: 6-16 字，具体、有画面感，不要写“某某场景”
- summary: 40-100 字，只写事件层：谁因为什么做了什么，导致什么结果。不要逐动作复述，禁止“镜头切到/镜头切回/画面/特写/拉远/△”等编剧或分镜术语
- hook: 20-50 字，情绪钩子：怎么把读者的愤怒/期待拉起来
- conflict: 15-40 字，核心冲突：表面什么与真实什么在碰撞
- release: 20-50 字，爽点释放：主角用什么动作/信息完成反转
- loop: 15-40 字，局部闭环：围观者态度或局势如何改变
- mechanism: 25-50 字，这段为什么爽
- template: 25-50 字，用箭头串联的可迁移模板
- intensity: 1-5 的整数
- tags: 3-5 个短标签
- quote: 最能代表该桥段的原文句子，不超过 80 字，必须逐字来自原文

如果整章没有达标桥段，输出 []。只输出 JSON 数组。

{chr(10).join(blocks)}"""


async def llm_extract_chapter(
    novel_title: str,
    chapter_title: str,
    scenes: list[dict[str, Any]],
    role_map: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    content = await llm.chat_role(
        "card",
        [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": build_prompt(novel_title, chapter_title, scenes, role_map)},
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
        summary = truncate(str(item.get("summary") or ""), 160)
        if len(summary) < 20:
            continue
        # 剧本/分镜风格由提示词约束与大模型自行判断，不再用关键词黑名单硬过滤。
        payload = {
            "hook": truncate(str(item.get("hook") or ""), 120),
            "conflict": truncate(str(item.get("conflict") or ""), 100),
            "release": truncate(str(item.get("release") or ""), 120),
            "loop": truncate(str(item.get("loop") or ""), 100),
        }
        # A model can still return an unfulfilled setup. Fill from the source
        # scene when possible; drop the card when there is no visible payoff.
        if not payload["release"] or not payload["loop"]:
            sentences = split_sentences(scene)
            loop_i = _loop_index(sentences, meta["key"])
            if loop_i is None:
                continue
            release_i = _release_index(sentences, loop_i, meta["key"], list(meta["cues"]))
            if release_i is None:
                continue
            if not payload["release"]:
                payload["release"] = truncate(_clean_sentence(sentences[release_i]), 120)
            if not payload["loop"]:
                payload["loop"] = truncate(_clean_sentence(sentences[loop_i]), 120)
            if not payload["hook"]:
                hook_i = _hook_index(sentences, release_i)
                if hook_i is not None:
                    payload["hook"] = truncate(_clean_sentence(sentences[hook_i]), 120)
        if not payload["release"] or not payload["loop"]:
            continue
        if payload["release"] == payload["loop"]:
            continue
        if len(summary) < 20:
            rebuilt = _readable_summary(
                payload["hook"], payload["release"], payload["loop"]
            )
            if rebuilt:
                summary = rebuilt
        if len(summary) < 20:
            continue
        beat = {
            "_scene_index": idx,
            "type": meta["key"],
            "title": title,
            "summary": summary,
            "mechanism": truncate(str(item.get("mechanism") or meta["mechanism"]), 120),
            "template": truncate(str(item.get("template") or meta["template"]), 120),
            "excerpt": _excerpt_around(scene, quote) if quote else truncate(scene, 240),
            "tags": [str(t)[:12] for t in tags][:5],
            "intensity": max(1, min(5, intensity)),
            "position": by_index[idx]["position"],
            "score": max(4.0, intensity * 1.2),
            "source": "llm",
            "payload": payload,
        }
        beat["quality"] = _trope_quality(
            beat,
            score=beat["score"],
            suppress_count=1 if any(c in scene for c in SUPPRESS_CUES) else 0,
            reaction_count=1 if any(c in scene for c in REACTION_CUES) else 0,
            source="llm",
        )
        _anonymize_beat(beat, role_map or {})
        out.append(beat)
    return out


# --------------------------------------------------------------------------
# Card assembly: trope / story / character
# --------------------------------------------------------------------------

def _card_search_text(beat: dict[str, Any], kind: str) -> str:
    payload = beat.get("payload") or {}
    parts = [
        beat.get("title", ""), beat.get("summary", ""), beat.get("mechanism", ""),
        beat.get("template", ""), " ".join(beat.get("tags") or []),
        card_kind_name(kind),
    ]
    if kind == "story":
        parts.append(str(payload.get("goal") or ""))
        parts.append(str(payload.get("outcome") or ""))
        for step in payload.get("steps") or []:
            parts.append(str(step.get("title") or ""))
            parts.append(str(step.get("description") or ""))
            parts.extend(str(x) for x in step.get("substeps") or [])
        lines = payload.get("lines") or {}
        parts.extend(str(v) for v in lines.values())
        impact = payload.get("impact") or {}
        parts.extend(str(v) for v in impact.values())
        for quote in cards_module.normalize_quotes(payload.get("quotes")):
            parts.append(quote["text"])
    elif kind == "character":
        parts.extend(str(t) for t in payload.get("traits") or [])
        for key in ("contrast", "wants", "avoids", "flaws", "speech", "action", "usage"):
            parts.append(str(payload.get(key) or ""))
        parts.extend(str(x) for x in payload.get("evidence") or [])
        parts.extend(str(x) for x in payload.get("source_names") or [])
    else:
        parts.append(str(payload.get("hook") or ""))
        parts.append(str(payload.get("conflict") or ""))
        parts.append(str(payload.get("release") or ""))
        parts.append(str(payload.get("loop") or ""))
        parts.append(beat.get("excerpt", ""))
    return " ".join(p for p in parts if p)


async def _vector_dedupe(
    cards: list[dict[str, Any]],
    kind: str,
    novel_id: str,
) -> tuple[list[tuple[dict[str, Any], list[float] | None]], str]:
    """Compare new cards with the existing KB using vectors, not keywords.

    Both the semantic model and the local fallback are checked so a new card
    cannot slip in twice just because the embedding backend changed.
    """
    if not cards:
        return [], embedding.LOCAL_MODEL
    texts = [_card_search_text(c, kind) for c in cards]
    vectors, model = await embedding.embed_texts(texts)
    local_vectors = [local_embedding(t) for t in texts]

    with db.db() as conn:
        def load(model_name: str) -> list[list[float]]:
            rows = conn.execute(
                """SELECT e.vector FROM embeddings e
                   JOIN beats b ON b.id=e.owner_id
                   WHERE b.kind=? AND b.novel_id<>? AND e.model=?""",
                (kind, novel_id, model_name),
            ).fetchall()
            return [unpack_vector(r["vector"]) for r in rows]

        local_existing = load(embedding.LOCAL_MODEL)
        remote_existing = load(model) if model != embedding.LOCAL_MODEL else []

    import numpy as np

    def matrix(rows: list[list[float]]):
        return np.array(rows, dtype="float32") if rows else None

    local_mat = matrix(local_existing)
    remote_mat = matrix(remote_existing)
    kept: list[tuple[dict[str, Any], list[float] | None]] = []
    for card, vec, local_vec in zip(cards, vectors, local_vectors):
        if local_mat is not None and float((local_mat @ np.asarray(local_vec, dtype="float32")).max()) >= 0.9:
            continue
        if remote_mat is not None and float((remote_mat @ np.asarray(vec, dtype="float32")).max()) >= 0.92:
            continue
        kept.append((card, vec))
    return kept, model


def _insert_card(
    conn,
    novel_id: str,
    chapter_id: str | None,
    chapter_title: str,
    scene_id: str | None,
    beat: dict[str, Any],
    *,
    kind: str = "trope",
    vector: list[float] | None = None,
    embed_model: str = "",
) -> str:
    beat_id = db.new_id("beat")
    conn.execute(
        """INSERT INTO beats(id, novel_id, chapter_id, scene_id, kind, type, title, summary,
             mechanism, template, excerpt, tags, intensity, quality, position, payload,
             source, chapter_title, created_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            beat_id, novel_id, chapter_id, scene_id, kind, beat["type"], beat["title"],
            beat.get("summary", ""), beat.get("mechanism", ""), beat.get("template", ""),
            beat.get("excerpt", ""), db.json_dumps(beat.get("tags") or []),
            int(beat.get("intensity") or 3), float(beat.get("quality") or 0),
            float(beat.get("position") or 0), db.json_dumps(beat.get("payload") or {}),
            beat.get("source", "rule"), chapter_title, db.now(),
        ),
    )
    text = _card_search_text(beat, kind)
    db.sync_beat_fts(conn, beat_id, fts_text(text))
    db.save_embedding(conn, "beat", beat_id, EMBED_MODEL, local_embedding(text))
    if vector and embed_model and embed_model != EMBED_MODEL:
        db.save_embedding(conn, "beat", beat_id, embed_model, vector)
    return beat_id


def _scene_for_excerpt(
    beat: dict[str, Any],
    start: int,
    end: int,
    scenes_text: list[str],
) -> int:
    """Attribute a beat detected on a merged window to the scene that holds its core."""
    excerpt = re.sub(r"…", "", beat.get("excerpt") or "").strip()
    core = excerpt[:16]
    if core:
        for idx in range(start, min(end, len(scenes_text) - 1) + 1):
            if core in scenes_text[idx]:
                return idx
    return start


def _normalize_title(text: str) -> str:
    return re.sub(r"[\s“”\"「」『』·—…，。；：！？,.、（）()]", "", text or "")


def select_trope_cards(
    candidates: list[dict[str, Any]],
    total_words: int,
) -> tuple[list[dict[str, Any]], int]:
    """Book-level curation: dedupe, score, cap.

    One book should yield a reusable shelf, not one card per chapter. The
    budget scales with length but stays hard-capped; near-duplicates and
    low-evidence candidates are dropped before anything reaches the DB.
    """
    budget = max(MIN_TROPE_CARDS, min(MAX_TROPE_CARDS, round(total_words / 6000)))
    per_type_cap = max(2, budget // 4)

    exact: dict[tuple[str, str], dict[str, Any]] = {}
    for c in candidates:
        key = (c["type"], _normalize_title(c["title"]))
        if key not in exact or c["quality"] > exact[key]["quality"]:
            exact[key] = c

    pool = sorted(
        exact.values(),
        key=lambda c: (c["quality"], float(c.get("score") or 0), c["intensity"]),
        reverse=True,
    )[: max(200, budget * 10)]

    kept: list[dict[str, Any]] = []
    vectors: list[list[float]] = []
    for c in pool:
        if c["quality"] < TROPE_MIN_QUALITY:
            continue
        vec = local_embedding(f"{c['title']} {c['summary']}")
        if any(cosine(vec, v) >= 0.9 for v in vectors):
            continue
        kept.append(c)
        vectors.append(vec)

    # One scene should not produce several type-flavoured cards from the same
    # dramatic moment. Keep the strongest interpretation and move on.
    scene_seen: set[str] = set()
    scene_unique: list[dict[str, Any]] = []
    for c in kept:
        key = c.get("scene_id") or (
            f"{c.get('chapter_id', '')}:{round(float(c.get('position') or 0), 3)}"
        )
        if key in scene_seen:
            continue
        scene_seen.add(key)
        scene_unique.append(c)
    kept = scene_unique

    curated: list[dict[str, Any]] = []
    by_type: dict[str, int] = {}
    for c in kept:
        if by_type.get(c["type"], 0) >= per_type_cap:
            continue
        by_type[c["type"]] = by_type.get(c["type"], 0) + 1
        curated.append(c)
        if len(curated) >= budget:
            break

    curated.sort(key=lambda c: (c["position"], c["type"]))
    return curated, budget


def _build_arcs(chapters: list[dict[str, Any]], total_chars: int) -> list[list[dict[str, Any]]]:
    if not chapters:
        return []
    n = min(MAX_STORY_CARDS, max(1, round(total_chars / ARC_CHAR_TARGET)))
    n = min(n, len(chapters))
    if n <= 1:
        return [chapters]

    target = total_chars / n
    arcs: list[list[dict[str, Any]]] = []
    start, acc = 0, 0
    for i, ch in enumerate(chapters):
        acc += len(ch["content"])
        remaining_arcs = n - len(arcs) - 1
        remaining_chapters = len(chapters) - i - 1
        if (
            i < len(chapters) - 1
            and len(arcs) < n - 1
            and acc >= target
            and remaining_chapters >= remaining_arcs
        ):
            arcs.append(chapters[start:i + 1])
            start, acc = i + 1, 0
    arcs.append(chapters[start:])
    return arcs


def _arc_cards(arc: list[dict[str, Any]], cards: list[dict[str, Any]]) -> list[dict[str, Any]]:
    ids = {ch["id"] for ch in arc}
    return [c for c in cards if c["chapter_id"] in ids]


# --------------------------------------------------------------------------
# 故事卡
# --------------------------------------------------------------------------

STORY_SYSTEM = (
    "你是资深网文结构编辑，擅长把多章剧情写成可复用、可读的故事卡。"
    "故事卡必须用网文作者一听就懂的大白话讲清剧情：谁想要什么、谁挡路、"
    "怎么冲突升级、怎么翻盘、最后得到/失去什么。必须给出至少 10 个按顺序排列的"
    "剧情点、2–4 句原文短摘录和完整结局。不要写提纲式名词堆砌，不要写镜头语言。"
    "你只输出严格合法的 JSON，不输出解释。"
)


def _story_sentence(text: str) -> str:
    """Normalize story-card text.  Subject/alias quality is judged by the LLM
    reviewer rather than a hard-coded pronoun/keyword filter."""
    return _clean_sentence(text)


def _default_phase(index: int, total: int) -> str:
    if index <= 0:
        return "起"
    if index >= total - 1:
        return "合"
    if index == total - 2:
        return "转"
    return "承"


def _chapter_digest(arc: list[dict[str, Any]], cards: list[dict[str, Any]], limit: int = 16000) -> str:
    by_ch: dict[str, list[dict[str, Any]]] = {}
    for c in cards:
        by_ch.setdefault(c["chapter_id"], []).append(c)
    blocks: list[str] = []
    used = 0
    for ch in arc:
        lines = [f"【{ch['title']}】"]
        heads = sorted(by_ch.get(ch["id"], []), key=lambda x: x["position"])[:4]
        for c in heads:
            lines.append(
                f"- {type_name(c['type'])}：{c['title']}｜{truncate(c['summary'], 110)}"
                f"｜原文：{truncate(c.get('excerpt') or '', 120)}"
            )
        lines.append("  原文：" + truncate(re.sub(r"\s+", " ", ch["content"]), 650))
        block = "\n".join(lines)
        if used + len(block) > limit:
            break
        blocks.append(block)
        used += len(block)
    return "\n\n".join(blocks)


_QUOTE_CUES = (
    "冷笑", "讥", "嘲", "羞辱", "退婚", "跪", "震惊", "死寂", "怒吼",
    "咬牙", "废物", "滚", "求饶", "脸色", "凭什么", "不敢", "怒极",
    "一巴掌", "耳光", "鲜血", "杀", "退下", "认输", "不可能", "住手",
)


def _auto_quotes(arc: list[dict[str, Any]], limit: int = 4) -> list[dict[str, str]]:
    """Pick short verbatim sentences from the arc when the model gives none."""
    candidates: list[tuple[int, int, str, str]] = []
    for order, ch in enumerate(arc):
        content = re.sub(r"\s+", " ", ch.get("content") or "")
        title = str(ch.get("title") or "")
        for sentence in split_sentences(content):
            s = sentence.strip().strip("“”\"「」『』 ")
            if not (12 <= len(s) <= 90):
                continue
            score = sum(1 for cue in _QUOTE_CUES if cue in s)
            score += 2 if ("“" in sentence or "「" in sentence) else 0
            if score <= 0:
                continue
            candidates.append((score, order, title, s))
    candidates.sort(key=lambda x: (-x[0], x[1]))
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for _score, _order, title, sentence in candidates:
        if sentence in seen:
            continue
        seen.add(sentence)
        entry = {"text": truncate(sentence, 160)}
        if title:
            entry["chapter"] = truncate(title, 60)
        out.append(entry)
        if len(out) >= limit:
            break
    return out


def _auto_quotes_from_digest(digest: str, limit: int = 4) -> list[dict[str, str]]:
    """Fallback quote picker for review when only the digest text is available."""
    candidates: list[tuple[int, int, str, str]] = []
    current_title = ""
    order = 0
    for raw_line in (digest or "").splitlines():
        line = raw_line.strip()
        m = re.match(r"^【(.+?)】$", line)
        if m:
            current_title = m.group(1)
            continue
        if "原文：" in line:
            line = line.split("原文：", 1)[1]
        for sentence in split_sentences(line):
            s = sentence.strip().strip("“”\"「」『』 ")
            if not (12 <= len(s) <= 90):
                continue
            score = sum(1 for cue in _QUOTE_CUES if cue in s)
            score += 2 if ("“" in sentence or "「" in sentence) else 0
            if score <= 0:
                continue
            order += 1
            candidates.append((score, order, current_title, s))
    candidates.sort(key=lambda x: (-x[0], x[1]))
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for _score, _order, title, sentence in candidates:
        if sentence in seen:
            continue
        seen.add(sentence)
        entry = {"text": truncate(sentence, 160)}
        if title:
            entry["chapter"] = truncate(title, 60)
        out.append(entry)
        if len(out) >= limit:
            break
    return out


def _validate_story_quotes(raw: Any, arc: list[dict[str, Any]]) -> list[dict[str, str]]:
    """Keep only quotes that really appear in the source chapters; fall back to auto picks."""
    quotes = cards_module.normalize_quotes(raw)
    source = "".join(str(ch.get("content") or "") for ch in arc)
    source_norm = re.sub(r"\s+", "", source)
    verified: list[dict[str, str]] = []
    for quote in quotes:
        norm = re.sub(r"\s+", "", quote["text"]).replace("…", "")
        if not source_norm or (norm and norm in source_norm):
            verified.append(quote)
        if len(verified) >= 4:
            break
    if verified:
        # Fill chapter names from the matching source chapter when missing.
        for quote in verified:
            if quote.get("chapter"):
                continue
            norm = re.sub(r"\s+", "", quote["text"])
            for ch in arc:
                if norm in re.sub(r"\s+", "", str(ch.get("content") or "")):
                    quote["chapter"] = truncate(str(ch.get("title") or ""), 60)
                    break
        return verified
    return _auto_quotes(arc)


async def llm_story_card(
    novel_title: str,
    arc: list[dict[str, Any]],
    cards: list[dict[str, Any]],
    main_name: str = "",
    role_map: dict[str, str] | None = None,
    log: Callable[[str, str, dict[str, Any] | None], None] | None = None,
) -> dict[str, Any] | None:
    def _log(status: str, message: str, detail: dict[str, Any] | None = None) -> None:
        if log:
            log(status, message, detail)

    arc_title = f"{arc[0]['title']} — {arc[-1]['title']}"
    digest = _chapter_digest(arc, cards)
    mapping = "、".join(
        f"{name}→{role}" for name, role in (role_map or {}).items()
    ) or "（未识别，按人物功能自行代称）"
    content = await llm.chat_role(
        "story",
        [
            {"role": "system", "content": STORY_SYSTEM},
            {"role": "user", "content": f"""把《{novel_title}》的这段剧情（{arc_title}）写成一张“故事卡”。

角色映射（故事卡正文一律用角色代称，不得出现真实人名）：
{mapping}

【最重要的要求】
这是一张给网文作者直接照着写的故事卡，不是提纲，也不是章节摘要。必须满足：
1. **至少 10 个剧情点（steps 必须 10–14 个，少于 10 个视为不合格）**。每个剧情点是一个能拍成戏的具体事件，按时间顺序把整段剧情讲透，不能合并成笼统的“局势升级”。
2. **用网文语言写清楚**：读故事卡的人不看原文也能复述这段剧情。每点写清“谁因为什么 → 做了什么/说了什么 → 对方怎么反应 → 导致什么后果”；要有冲突、有情绪、有反转、有具体动作或台词。不要写成“主角成长了”“矛盾激化”这种空话，不要堆名词，不要用“主角A/事件B”这种抽象代称。
3. **因果链完整**：每一步的结果要成为下一步的原因，直到最终结局；不能跳步，不能突然出现没有铺垫的设定或人物。
4. **起承转合分布**：前 1–3 点起（处境、目标、第一个麻烦），中间 4–5 点承（压力升级、对手出招、主角受阻/吃瘪），第 6–8 点转（误判、底牌、反击、局势翻转），最后 2–3 点合（最终结果、代价、关系与格局变化）。phase 只能填 起/承/转/合。
5. **合必须落地**：outcome 和最后阶段的剧情点写最终发生了什么、主角最后处于什么新状态、谁得到了什么/失去了什么。不能把“决心离开”“决定分手”“正面相遇”“攥紧裙摆强撑”“得知真相”当成结局。
6. **原文引用 quotes**：从剧情材料里摘 2–4 句最有画面感/最能代表转折的原文短句（每句 8–60 字，逐字摘自材料，不要改写、不要编造），并标明所在章节标题。
7. **指代明确**：用角色代称（男主/女主/男反/女反/配角1…）或明确称谓，不要连续用指代不明的“他/她/对方/那个人”。
8. **不写镜头术语**：不要写“镜头切到/镜头切回/画面/特写/拉远”，不要逐动作流水账；只写事件层的动作、台词、神态、反应和结果。
9. **明暗双线强挂钩**：明线写台前谁在硬撑/反击，暗线写幕后谁在提前布局；明暗线要在剧情点里落到实处。
10. **落地影响有闭环**：交代角色关系、主线悬念、外部格局的实质洗牌。

如果素材不足以支撑 10 个有区分度的剧情点，或看不出最终结局，输出 {{}}。

输出 JSON 对象：
{{
  "title": "6-14 字，像「背后高人」这样的故事名，不要写第几章",
  "goal": "30-80 字，主角在这段剧情里想要什么、为什么现在必须行动",
  "summary": "200-400 字，用网文语言按起因→目标→阻碍→连续转折→最终结局讲清整段故事；人物用角色代称，不写空泛套话",
  "steps": [
    {{"phase": "起|承|转|合", "title": "6-16 字剧情点名", "description": "80-180 字，像讲故事一样写清：谁因为什么做了什么/说了什么，对方什么反应，导致什么后果；要有冲突和情绪，不要写镜头语言", "substeps": ["可选：0-3 条关键细节/台词/伏笔，每条 10-40 字"]}}
  ],
  "outcome": "60-120 字，最终结果：得到/失去什么，关系、地位、事业或悬念发生了什么不可逆变化；禁止未完成状态",
  "lines": {{"bright": "明线：台前谁在硬撑/反击", "dark": "暗线：幕后谁在提前布局"}},
  "impact": {{"characters": "对角色关系的影响", "plot": "对主线悬念的影响", "world": "对外部格局的影响"}},
  "quotes": [
    {{"chapter": "第X章 章名", "text": "逐字摘自原文的短句，8-60 字，不要改写"}}
  ],
  "tags": ["3-5 个短标签"],
  "intensity": 1-5 的整数
}}

剧情材料（含原文；quotes 必须逐字来自这里）：
{digest}"""},
        ],
        temperature=0.25,
        max_tokens=5200,
    )
    data = llm.parse_json_object(content)
    if not data:
        _log("reject", "故事卡模型返回不是合法 JSON 对象", {"content_head": truncate(content, 200)})
        return None

    raw_steps = data.get("steps") or []
    steps: list[dict[str, Any]] = []
    phases = set(cards_module.PHASES)
    for step in raw_steps:
        if not isinstance(step, dict):
            continue
        desc = _story_sentence(str(step.get("description") or "").strip())
        if len(desc) < 20:
            continue
        phase = str(step.get("phase") or "").strip()
        if phase not in phases:
            phase = ""
        subs = step.get("substeps") or []
        if isinstance(subs, str):
            subs = [subs]
        steps.append({
            "phase": phase,
            "title": truncate(str(step.get("title") or "").strip(), 40),
            "description": truncate(desc, 360),
            "substeps": [truncate(str(x), 160) for x in subs if str(x).strip()][:4],
        })
    if len(steps) < cards_module.MIN_STORY_STEPS:
        _log(
            "reject",
            f"故事卡有效剧情点不足 {cards_module.MIN_STORY_STEPS} 个（{len(steps)}）",
            {"raw_steps": len(raw_steps)},
        )
        return None
    for i, step in enumerate(steps):
        if not step["phase"]:
            step["phase"] = _default_phase(i, len(steps))

    lines_raw = data.get("lines") if isinstance(data.get("lines"), dict) else {}
    bright = truncate(str(lines_raw.get("bright") or ""), 240)
    dark = truncate(str(lines_raw.get("dark") or ""), 240)
    if not bright or not dark:
        _log("reject", "故事卡缺少明线或暗线")
        return None
    goal = truncate(_story_sentence(str(data.get("goal") or "")), 200)
    outcome = truncate(_story_sentence(str(data.get("outcome") or "")), 320)
    if not goal or not outcome:
        _log("reject", "故事卡缺少目标或最终结果（goal/outcome）")
        return None
    quotes = _validate_story_quotes(data.get("quotes"), arc)
    impact_raw = data.get("impact") if isinstance(data.get("impact"), dict) else {}
    card = {
        "type": "story",
        "title": truncate(str(data.get("title") or arc_title).strip(), 60),
        "summary": truncate(_story_sentence(str(data.get("summary") or "")) or
                            f"从「{steps[0]['title']}」起势，经 {len(steps)} 个关键节点推进，最终以「{steps[-1]['title']}」收束。", 620),
        "mechanism": "",
        "template": "",
        "excerpt": quotes[0]["text"] if quotes else "",
        "tags": [truncate(str(t), 16) for t in (data.get("tags") or []) if str(t).strip()][:5],
        "intensity": max(1, min(5, int(data.get("intensity") or 4))),
        "position": arc[0]["position"],
        "source": "llm",
        "payload": {
            "goal": goal,
            "outcome": outcome,
            "steps": steps,
            "lines": {"bright": bright, "dark": dark},
            "impact": {k: truncate(str(impact_raw.get(k) or ""), 240) for k in ("characters", "plot", "world")},
            "quotes": quotes,
            "chapter_range": [arc[0]["title"], arc[-1]["title"]],
            "chapter_ids": [ch["id"] for ch in arc],
        },
        "chapter_title": f"{arc[0]['title']} — {arc[-1]['title']}",
    }
    card["quality"] = _story_quality(card)
    return card


def _story_quality(card: dict[str, Any]) -> float:
    return cards_module.story_quality(card)


async def llm_story_review(
    card: dict[str, Any],
    digest: str,
    main_name: str = "",
    log: Callable[[str, str, dict[str, Any] | None], None] | None = None,
) -> dict[str, Any] | None:
    """Second pass: the LLM judges completeness/quality and can rewrite the card.

    No keyword blacklists here: the reviewer model returns verdict, numeric
    quality and (when needed) a rewritten card.  Unwrapped card objects are
    also accepted so model formatting quirks cannot silently drop every card.
    """
    def _log(status: str, message: str, detail: dict[str, Any] | None = None) -> None:
        if log:
            log(status, message, detail)

    payload = card.get("payload") or {}
    current = {
        "title": card.get("title"),
        "goal": payload.get("goal"),
        "summary": card.get("summary"),
        "steps": payload.get("steps"),
        "outcome": payload.get("outcome"),
        "lines": payload.get("lines"),
        "impact": payload.get("impact"),
        "quotes": payload.get("quotes") or [],
    }
    content = await llm.chat_role(
        "review",
        [
            {"role": "system", "content": STORY_SYSTEM},
            {"role": "user", "content": f"""你是故事卡审稿编辑。检查下面这张故事卡是否完整、可读、可复用，并直接按标准修正。

合格标准（全部满足才算 pass）：
1. **至少 10 个剧情点（steps 必须 10–14 个）**，每个剧情点都是能拍成戏的具体事件；少于 10 个必须 rewrite 补足。
2. **summary 是完整故事**：200–400 字，用网文语言按起因→目标→阻碍→连续转折→最终结局讲清；不看正文也能明白发生了什么、为什么爽/为什么虐。
3. **每个剧情点写清因果与画面**：谁因为什么做了什么/说了什么，对方什么反应，导致什么后果；要有冲突、情绪与具体动作，不要写“主角成长了/矛盾激化”这种提纲空话，不要堆名词，不要写镜头语言（镜头切到/切回/画面/特写/拉远）或逐动作流水账。
4. **必须真的写到“合”**：outcome 和 phase=合 的步骤写最终结果（得到/失去什么，关系、地位、事业或悬念发生了什么不可逆变化）；不把“刚决定离开/刚决定分手/刚正面相遇/刚得知真相/强撑”当结局。
5. **原文引用 quotes**：2–4 句逐字来自剧情材料的短句（每句 8–60 字，不要改写、不要编造），并标章节标题。当前卡缺 quotes 或 quotes 不在材料中时必须补上；材料里确实找不到可摘句时可以为空。
6. **人物称呼清楚**：用角色代称（男主/女主/男反/女反/配角1…）或明确称谓，不要连续用指代不明的他/她。
7. **明暗双线强挂钩**，影响闭环到角色/剧情/格局。

如果当前卡已经合格，verdict 填 "pass"，并在 card 里原样带上当前故事卡（可同时补 quotes）。
如果不合格但剧情材料足以改写，verdict 填 "rewrite"，并在 card 里返回改写后的完整故事卡（同样 JSON 结构，steps 必须 10–14 个）。
如果剧情材料不足以支撑完整结局或不足以支撑 10 个剧情点，verdict 填 "reject"，card 填 {{}}。
quality 用 0-100 的整数评价这张卡作为“可复用剧情蓝图”的质量：剧情点数量与信息密度、因果清晰度、网文可读性、原文引用、可迁移性。

只输出 JSON 对象：
{{
  "verdict": "pass" | "rewrite" | "reject",
  "quality": 0-100,
  "issues": ["不合格的具体原因，合格则为空数组"],
  "card": {{
    "title": "6-14 字故事名",
    "goal": "30-80 字",
    "summary": "200-400 字，用网文语言写起因→目标→阻碍→转折→结局",
    "steps": [{{"phase": "起|承|转|合", "title": "6-16 字", "description": "80-180 字，写清谁做了什么、对方反应、导致什么", "substeps": []}}],
    "outcome": "60-120 字最终结果",
    "lines": {{"bright": "明线", "dark": "暗线"}},
    "impact": {{"characters": "", "plot": "", "world": ""}},
    "quotes": [{{"chapter": "第X章 章名", "text": "逐字原文短句"}}],
    "tags": ["3-5 个短标签"],
    "intensity": 1-5
  }}
}}

当前故事卡：
{json.dumps(current, ensure_ascii=False)}

剧情材料（quotes 必须逐字来自这里）：
{digest}"""},
        ],
        temperature=0.2,
        max_tokens=5200,
    )
    data = llm.parse_json_object(content)
    if not isinstance(data, dict) or not data:
        _log("reject", "审稿模型返回不是合法 JSON 对象", {"content_head": truncate(content, 200)})
        return None

    verdict = str(data.get("verdict") or "").strip().lower()
    revised = data.get("card") if isinstance(data.get("card"), dict) else None
    if not revised and isinstance(data.get("steps"), list):
        # Some models return the rewritten card directly instead of wrapping it.
        revised = data
    if revised is not None and not revised:
        revised = None

    if verdict in ("reject", "rejected", "fail", "failed", "invalid", "不合格"):
        _log(
            "reject",
            "审稿判定材料不足以补全真正的结局",
            {"issues": data.get("issues") or []},
        )
        return None

    def _parse_steps(raw_steps: Any) -> list[dict[str, Any]]:
        steps: list[dict[str, Any]] = []
        phases = set(cards_module.PHASES)
        for step in raw_steps or []:
            if not isinstance(step, dict):
                continue
            desc = _story_sentence(str(step.get("description") or "").strip())
            if len(desc) < 20:
                continue
            phase = str(step.get("phase") or "").strip()
            if phase not in phases:
                phase = ""
            subs_raw = step.get("substeps") or []
            if isinstance(subs_raw, str):
                subs_raw = [subs_raw]
            steps.append({
                "phase": phase,
                "title": truncate(str(step.get("title") or "").strip(), 40),
                "description": truncate(desc, 360),
                "substeps": [
                    truncate(str(x), 160)
                    for x in subs_raw
                    if str(x).strip()
                ][:4],
            })
        for i, step in enumerate(steps):
            if not step["phase"]:
                step["phase"] = _default_phase(i, len(steps))
        return steps

    original_steps = payload.get("steps") or []
    revised_steps = _parse_steps(revised.get("steps")) if revised else []
    steps = revised_steps if len(revised_steps) >= cards_module.MIN_STORY_STEPS else original_steps
    if len(steps) < cards_module.MIN_STORY_STEPS:
        _log(
            "reject",
            f"审稿后有效剧情点不足 {cards_module.MIN_STORY_STEPS} 个（{len(steps)}）",
        )
        return None

    summary = _story_sentence(str((revised or {}).get("summary") or card.get("summary") or ""))
    goal = _story_sentence(str((revised or {}).get("goal") or payload.get("goal") or ""))
    outcome = _story_sentence(str((revised or {}).get("outcome") or payload.get("outcome") or ""))
    if not summary or not goal or not outcome:
        _log("reject", "审稿后故事卡仍缺少 summary/goal/outcome")
        return None

    card["title"] = truncate(
        str((revised or {}).get("title") or card.get("title") or "").strip(), 60
    )
    card["summary"] = truncate(summary, 620)
    payload["goal"] = truncate(goal, 200)
    payload["outcome"] = truncate(outcome, 320)
    payload["steps"] = steps
    lines = (revised or {}).get("lines") if isinstance((revised or {}).get("lines"), dict) else {}
    if lines.get("bright") and lines.get("dark"):
        payload["lines"] = {
            "bright": truncate(str(lines["bright"]), 240),
            "dark": truncate(str(lines["dark"]), 240),
        }
    impact = (revised or {}).get("impact") if isinstance((revised or {}).get("impact"), dict) else {}
    payload.setdefault("impact", {})
    for key in ("characters", "plot", "world"):
        if impact.get(key):
            payload["impact"][key] = truncate(str(impact[key]), 240)
    quotes_raw = (revised or {}).get("quotes")
    existing_quotes = cards_module.normalize_quotes(payload.get("quotes"))
    revised_quotes = cards_module.normalize_quotes(quotes_raw) if quotes_raw is not None else []
    if revised_quotes:
        # validate against digest as well
        verified = []
        digest_norm = re.sub(r"\s+", "", digest or "")
        for q in revised_quotes:
            norm = re.sub(r"\s+", "", q["text"]).replace("…", "")
            if not digest_norm or (norm and norm in digest_norm) or q in existing_quotes:
                verified.append(q)
            if len(verified) >= 4:
                break
        payload["quotes"] = verified or revised_quotes[:4]
    elif existing_quotes:
        payload["quotes"] = existing_quotes
    if not payload.get("quotes"):
        auto = _auto_quotes_from_digest(digest)
        if auto:
            payload["quotes"] = auto
    if payload.get("quotes"):
        card["excerpt"] = payload["quotes"][0]["text"]
    tags = (revised or {}).get("tags")
    if isinstance(tags, list) and tags:
        card["tags"] = [truncate(str(t), 12) for t in tags if str(t).strip()][:5]
    try:
        if (revised or {}).get("intensity") is not None:
            card["intensity"] = max(1, min(5, int((revised or {}).get("intensity"))))
    except (TypeError, ValueError):
        pass

    issues = data.get("issues")
    if isinstance(issues, list) and issues:
        payload["review_issues"] = [truncate(str(x), 120) for x in issues if str(x).strip()][:5]

    raw_quality = data.get("quality")
    try:
        q = float(raw_quality)
        if 0 <= q <= 100:
            card["quality"] = round(q, 1)
        else:
            card["quality"] = _story_quality(card)
    except (TypeError, ValueError):
        card["quality"] = _story_quality(card)

    _log(
        "ok" if verdict in ("pass", "rewrite", "keep", "ok") else "info",
        f"审稿完成（{verdict or 'pass'}）：{card['title']}",
        {"quality": card["quality"], "verdict": verdict or "pass", "issues": issues or []},
    )
    return card


def _strip_type_prefix(title: str) -> str:
    names = "|".join(re.escape(t["name"]) for t in BEAT_TYPES)
    return re.sub(rf"^(?:{names})·", "", title or "")


def _rule_story_card(
    arc: list[dict[str, Any]],
    cards: list[dict[str, Any]],
    main_name: str = "",
) -> dict[str, Any] | None:
    def short_title(ch: dict[str, Any]) -> str:
        return re.sub(r"^第[零〇一二三四五六七八九十百千万两0-9]+[章回节卷]\s*", "", ch["title"]).strip()

    by_chapter: dict[str, list[dict[str, Any]]] = {}
    for c in cards:
        by_chapter.setdefault(c["chapter_id"], []).append(c)

    # One step per chapter: a story card is a multi-chapter blueprint, so the
    # spine should follow the arc, not every isolated trope inside it.
    steps = []
    for ch in arc:
        ch_cards = sorted(
            by_chapter.get(ch["id"]) or [],
            key=lambda c: (float(c.get("position") or 0), float(c.get("quality") or 0)),
        )
        for card in ch_cards:
            payload = card.get("payload") or {}
            parts: list[str] = []
            for key in ("conflict", "release", "loop", "hook"):
                sentence = _story_sentence(payload.get(key) or "")
                if sentence and sentence not in parts:
                    parts.append(sentence)
            if not parts:
                summary = _story_sentence(card.get("summary") or "")
                if summary:
                    parts.append(summary)
            description = "；".join(parts[:3])
            if not description:
                continue
            steps.append({
                "phase": "",
                "title": truncate(
                    f"{short_title(ch)}·{card.get('title') or type_name(card.get('type') or '')}",
                    40,
                ),
                "description": truncate(description, 300),
                "substeps": [],
            })
    if len(steps) < cards_module.MIN_STORY_STEPS:
        return None
    for i, step in enumerate(steps):
        step["phase"] = _default_phase(i, len(steps))

    arc_title = f"{short_title(arc[0])}→{short_title(arc[-1])}"
    turn = next((s for s in steps if s["phase"] == "转"), steps[-2])
    impact = {
        "characters": f"主角与对手的关系在「{steps[-1]['title']}」完成一次明确反转。",
        "plot": f"推进 {len(steps)} 个关键节点，从「{steps[0]['title']}」走到「{steps[-1]['title']}」。",
        "world": "",
    }
    turn_desc = turn["description"].split("；")[0]
    summary = (
        f"从「{steps[0]['title']}」起势，中段局势持续升级；"
        f"转折在「{turn['title']}」：{turn_desc}；"
        f"最终以「{steps[-1]['title']}」收束。"
    )
    card = {
        "type": "story",
        "title": truncate(arc_title, 24),
        "summary": truncate(summary, 240),
        "mechanism": "",
        "template": " → ".join(f"{s['phase']}·{s['title']}" for s in steps[:6]),
        "excerpt": "",
        "tags": list(dict.fromkeys(type_name(c["type"]) for c in cards))[:5],
        "intensity": max(3, min(5, round(sum(c["intensity"] for c in cards) / len(cards)))),
        "position": arc[0]["position"],
        "source": "rule",
        "payload": {
            "steps": steps,
            "lines": {"bright": "", "dark": ""},
            "impact": impact,
            "chapter_range": [arc[0]["title"], arc[-1]["title"]],
            "chapter_ids": [ch["id"] for ch in arc],
        },
        "chapter_title": f"{arc[0]['title']} — {arc[-1]['title']}",
    }
    card["quality"] = _story_quality(card)
    return card


# --------------------------------------------------------------------------
# 人设卡
# --------------------------------------------------------------------------

SURNAMES = (
    "赵钱孙李周吴郑王冯陈褚卫蒋沈韩杨朱秦尤许何吕施张孔曹严华金魏陶姜戚谢邹喻"
    "柏水窦章云苏潘葛奚范彭郎鲁韦昌马苗凤花方俞任袁柳鲍史唐费廉岑薛雷贺倪汤"
    "滕殷罗毕郝邬安常乐于时傅皮卞齐康伍余元卜顾孟平黄和穆萧尹姚邵汪祁毛禹狄"
    "米贝明臧计伏成戴谈宋茅庞熊纪舒屈项祝董梁杜阮蓝闵席季麻强贾路娄危江童颜"
    "郭梅盛林刁钟徐邱骆高夏蔡田樊胡凌霍虞万支柯管卢莫房裘解应宗丁宣邓郁单杭"
    "洪包诸左石崔吉龚程邢裴陆荣翁荀羊惠甄曲封芮储靳松井段富巫乌焦巴弓牧山谷"
    "车侯全班仰秋仲伊宫宁仇栾暴甘历戎祖武符刘景詹束龙叶幸司韶黎薄印宿白怀蒲"
    "邰鄂索咸赖卓蔺屠蒙池乔阴胥能苍双闻莘党翟谭贡劳逄姬申扶堵冉宰郦雍桑桂濮"
    "牛寿通边扈燕冀浦尚农温别庄晏柴瞿阎充慕连茹习宦艾鱼容向古易慎戈廖庾终暨"
    "居衡步都耿满弘匡国文寇广禄东欧沃利蔚越师巩聂晁融冷辛简饶空曾沙养鞠丰巢"
    "关蒯相查后荆红游竺权盖益桓"
)
NAME_RE = re.compile(rf"([{SURNAMES}][一-鿿]{{1,2}})")
NAME_SPEECH_RE = re.compile(
    rf"([{SURNAMES}][一-鿿]{{1,2}}?)"
    r"(?:说道|说|道|问|笑|答|开口|冷笑|沉声|低声|哼|喝道|叹道|摇头|点头|皱眉|挑眉|沉默)"
)
NAME_STOP = {
    "于是", "然后", "现在", "已经", "如果", "因为", "所以", "起来", "出来",
    "一个", "自己", "他们", "我们", "你们", "这个", "那个", "知道", "看着",
    "心中", "只是", "还是", "这样", "那样", "时候", "这里", "那里", "什么",
    "怎么", "为什么", "林间", "高处", "石头", "西门", "东方", "南方", "北方",
    "白天", "黄金", "平衡", "安全", "成功", "成全", "万元", "万一", "马上",
}

TRAIT_CUES: dict[str, tuple[str, ...]] = {
    "冷静自持": ("平静", "冷静", "淡然", "淡淡", "不动声色", "沉稳", "从容"),
    "深藏不露": ("其实", "早已", "早就", "料定", "布局", "看似", "实则", "隐藏", "深不可测"),
    "果决狠辣": ("杀意", "冷声", "狠", "不容", "抬手", "一剑", "斩", "杀"),
    "护短": ("护住", "挡在", "谁敢", "动她", "动他", "救下", "护短"),
    "隐忍": ("隐忍", "咬牙", "沉默", "没说话", "垂下", "一声不吭"),
    "狂妄跋扈": ("狂妄", "嚣张", "跋扈", "看不起", "不屑", "嘲讽", "讥讽", "冷笑"),
    "怯懦": ("慌了", "发抖", "颤抖", "害怕", "胆怯", "怯懦", "脸色惨白", "六神无主"),
    "温柔": ("轻声", "温柔", "扶", "柔声", "笑意"),
    "骄傲自信": ("天才", "骄傲", "自信", "胜券在握", "高高在上"),
    "城府深沉": ("算计", "棋子", "圈套", "收网", "将计就计", "料"),
}

ARCHETYPE = {
    "深藏不露": "幕后操盘型",
    "果决狠辣": "杀伐果断型",
    "护短": "护短靠山型",
    "隐忍": "隐忍翻盘型",
    "狂妄跋扈": "嚣张反派型",
    "冷静自持": "冷静谋士型",
    "温柔": "温柔治愈型",
    "骄傲自信": "天才骄子型",
    "城府深沉": "智谋布局型",
    "怯懦": "怯懦配角型",
}

CHARACTER_SYSTEM = (
    "你是资深网文人物编辑，擅长从正文里提炼不绑定剧情的抽象人设卡。"
    "你只输出严格合法的 JSON，不输出解释。"
)


SURNAME_SET = set(SURNAMES)

NAME_NOISE = {
    "丹田", "灵石", "白光", "佩剑", "满堂", "苏家", "赵家", "林家", "木剑",
    "车驾", "巴掌", "冷笑", "小姐", "少爷", "大少爷", "老夫", "公子", "宗主",
    "长老", "城主", "家主", "师父", "前辈", "弟子", "姑娘", "掌柜", "老板",
}


def _name_counts(text: str) -> dict[str, int]:
    """Count plausible person names, preferring jieba's nr tags.

    The regex fallback is greedy, so 赵坤慢 also surfaces as a 3-char match;
    the jieba path avoids that class of noise in normal Chinese prose.
    """
    counts: dict[str, int] = {}
    if _HAS_POSSEG:
        for word, flag in pseg.cut(text):
            if not flag.startswith("nr"):
                continue
            if not (2 <= len(word) <= 3) or word[0] not in SURNAME_SET:
                continue
            if word in NAME_STOP or word in NAME_NOISE:
                continue
            counts[word] = counts.get(word, 0) + 1
    if counts:
        return counts

    for m in NAME_RE.finditer(text):
        full = m.group(1)
        for cand in {full, full[:2]}:
            if len(cand) < 2 or cand in NAME_STOP or cand in NAME_NOISE:
                continue
            if cand[-1] in "的了在是和与等中上下里后前来去着":
                continue
            counts[cand] = counts.get(cand, 0) + 1
    return counts


def _detect_names(text: str, limit: int = 6) -> list[str]:
    counts = _name_counts(text)

    attrib: dict[str, int] = {}
    for m in NAME_SPEECH_RE.finditer(text):
        name = m.group(1)
        if name in counts:
            attrib[name] = attrib.get(name, 0) + 1

    scored = []
    for name, count in counts.items():
        if count < 4:
            continue
        if attrib.get(name, 0) < 1 and count < 8:
            continue
        score = count + attrib.get(name, 0) * 5
        scored.append((score, count, attrib.get(name, 0), name))
    scored.sort(reverse=True)

    names: list[str] = []
    for score, count, attrib_count, name in scored:
        # Drop truncations like 林砚袖 when the shorter 林砚 is already kept.
        if any(name != kept and name.startswith(kept) for kept in names):
            continue
        names.append(name)
        if len(names) >= limit:
            break
    return names


def _name_pool(text: str) -> set[str]:
    """Broader candidate set than the curated cards, used only for attribution.

    If a sentence contains two plausible names, a trait cue from the other
    character's clause must not be credited to ours.
    """
    return {name for name, count in _name_counts(text).items() if count >= 2}


def _relevant_sentences(
    name: str,
    sentences: list[str],
    known_names: set[str],
) -> list[str]:
    """Sentences that describe this character, including one pronoun continuation."""
    out: list[str] = []
    for i, s in enumerate(sentences):
        if name in s:
            out.append(s)
            if i + 1 < len(sentences):
                nxt = sentences[i + 1]
                if nxt.lstrip().startswith(("他", "她")) and not any(
                    other in nxt for other in known_names if other != name
                ):
                    out.append(nxt)
    return out


def _traits_for(
    name: str,
    sentences: list[str],
    known_names: set[str],
) -> tuple[list[str], list[str]]:
    counts: dict[str, int] = {}
    evidence: list[str] = []
    for s in sentences:
        has_name = name in s
        others = [n for n in known_names if n != name and n in s]
        if has_name and others:
            # Two named characters in one sentence: only trust clauses that
            # actually belong to this name, so 赵坤's 跋扈 doesn't become 林砚's.
            units = [c for c in re.split(r"[，,。；;：:！？!?…—]+", s) if name in c]
        elif has_name:
            units = [s]
        else:
            # Pronoun continuation, pre-filtered by _relevant_sentences.
            if others:
                continue
            units = [s]
        hits = [
            t for t, cues in TRAIT_CUES.items()
            if any(cue in unit for unit in units for cue in cues)
        ]
        if not hits:
            continue
        for t in hits:
            counts[t] = counts.get(t, 0) + 1
        evidence.append(_clean_sentence(s))
    ranked = sorted(counts.items(), key=lambda kv: kv[1], reverse=True)
    return [t for t, _ in ranked[:3]], evidence[:4]


def _character_quality(
    card: dict[str, Any],
    mentions: int,
    *,
    source: str,
) -> float:
    payload = card.get("payload") or {}
    q = min(mentions, 40) / 40 * 25
    q += min(len(payload.get("traits") or []), 3) / 3 * 18
    q += 8 if payload.get("contrast") else 0
    q += min(len(payload.get("evidence") or []), 3) / 3 * 8
    q += 8 if source == "llm" else 0
    q += 12 if all(payload.get(k) for k in ("wants", "avoids", "flaws")) else 0
    q += 8 if len(card.get("summary") or "") >= 30 else 0
    title = card.get("title") or ""
    q += 10 if "·" in title else 4
    return round(min(100.0, q), 1)


def _rule_character_cards(
    text: str,
    chapters: list[dict[str, Any]],
    names: list[str] | None = None,
) -> list[dict[str, Any]]:
    sentences = split_sentences(text)
    names = names if names is not None else _detect_names(text)
    known = _name_pool(text) | set(names)
    cards: list[dict[str, Any]] = []
    for name in names:
        mentions = text.count(name)
        name_sents = _relevant_sentences(name, sentences, known)
        if len(name_sents) < 3:
            continue
        traits, evidence = _traits_for(name, name_sents, known)
        if not traits:
            continue
        archetype = ARCHETYPE.get(traits[0], "性格鲜明型")
        contrast = next(
            (_clean_sentence(s) for s in evidence
             if any(k in s for k in ("看似", "表面", "实则", "其实", "装作", "不显", "淡淡", "平静"))),
            "",
        )
        clean_evidence = next(
            (e for e in evidence if '"' not in e and "“" not in e and len(e) >= 10),
            evidence[0] if evidence else "",
        )
        summary_bits = [f"{name}：" + "、".join(traits)]
        if clean_evidence:
            summary_bits.append(clean_evidence)
        card = {
            "type": "character",
            "title": truncate(f"{archetype}·{name}", 24),
            "summary": truncate("。".join(summary_bits), 180),
            "mechanism": "",
            "template": "",
            "excerpt": truncate(evidence[0], 200) if evidence else "",
            "tags": list(dict.fromkeys([archetype, *traits]))[:5],
            "intensity": 3,
            "position": 0.0,
            "source": "rule",
            "payload": {
                "traits": traits,
                "contrast": truncate(contrast, 140),
                "wants": "",
                "avoids": "",
                "flaws": "",
                "speech": "",
                "action": "",
                "usage": "",
                "evidence": [truncate(e, 160) for e in evidence],
                "source_names": [name],
                "mentions": mentions,
            },
            "chapter_title": "",
        }
        card["quality"] = _character_quality(card, mentions, source="rule")
        cards.append(card)
    cards.sort(key=lambda c: c["quality"], reverse=True)
    return cards


def _sample_text(text: str, chapters: list[dict[str, Any]], limit: int = 12000) -> str:
    if len(text) <= limit:
        return text
    n = min(len(chapters), 10)
    step = max(1, len(chapters) // max(1, n))
    picks: list[str] = []
    used = 0
    for ch in chapters[::step][:n]:
        chunk = ch["content"][:1400]
        picks.append(chunk)
        used += len(chunk)
        if used >= limit:
            break
    return "\n\n".join(picks)[:limit]


def _anonymize(text: str, role_map: dict[str, str]) -> str:
    """Guarantee standardized role tokens even if the model slips a real name."""
    if not text or not role_map:
        return text
    for name, role in sorted(role_map.items(), key=lambda kv: -len(kv[0])):
        if name and role:
            text = text.replace(name, role)
    return text


def _anonymize_beat(beat: dict[str, Any], role_map: dict[str, str]) -> None:
    if not role_map:
        return
    for key in ("title", "summary", "mechanism", "template"):
        beat[key] = _anonymize(str(beat.get(key) or ""), role_map)
    payload = beat.setdefault("payload", {})
    for key in ("hook", "conflict", "release", "loop"):
        payload[key] = _anonymize(str(payload.get(key) or ""), role_map)
    beat["tags"] = [_anonymize(str(t), role_map) for t in (beat.get("tags") or [])]


def _anonymize_story(card: dict[str, Any], role_map: dict[str, str]) -> None:
    if not role_map:
        return
    card["title"] = _anonymize(str(card.get("title") or ""), role_map)
    card["summary"] = _anonymize(str(card.get("summary") or ""), role_map)
    payload = card.setdefault("payload", {})
    for key in ("goal", "outcome"):
        payload[key] = _anonymize(str(payload.get(key) or ""), role_map)
    for step in payload.get("steps") or []:
        step["title"] = _anonymize(str(step.get("title") or ""), role_map)
        step["description"] = _anonymize(str(step.get("description") or ""), role_map)
        step["substeps"] = [
            _anonymize(str(x), role_map) for x in step.get("substeps") or []
        ]
    for key, value in (payload.get("lines") or {}).items():
        payload["lines"][key] = _anonymize(str(value), role_map)
    for key, value in (payload.get("impact") or {}).items():
        payload["impact"][key] = _anonymize(str(value), role_map)
    for quote in payload.get("quotes") or []:
        if isinstance(quote, dict):
            quote["text"] = _anonymize(str(quote.get("text") or ""), role_map)
            if quote.get("chapter"):
                quote["chapter"] = _anonymize(str(quote["chapter"]), role_map)
    card["excerpt"] = _anonymize(str(card.get("excerpt") or ""), role_map)
    card["tags"] = [_anonymize(str(t), role_map) for t in (card.get("tags") or [])]


async def llm_character_cards(
    novel_title: str,
    text: str,
    chapters: list[dict[str, Any]],
) -> dict[str, Any]:
    sample = _sample_text(text, chapters)
    content = await llm.chat_role(
        "character",
        [
            {"role": "system", "content": CHARACTER_SYSTEM},
            {"role": "user", "content": f"""从《{novel_title}》正文里提炼 1-3 张“人设卡”。

人设卡是给人物立的抽象性格说明书：不绑定具体剧情，只提炼他骨子里是什么人、遇到事会怎么干，以后写任何新故事都能直接套进去。
合并同一原型的角色，抓主要人物即可；出场太少、看不出性格的不要输出。
所有人设卡必须标准化：正文用角色代称，不写真实人名。角色代称只能取：
{ROLE_GUIDE}

每张卡输出字段：
- name: 6-12 字人设名，例如「幕后操盘型靠山」，不要写真实人名
- role: 角色代称，只能取上面的词
- summary: 一句话概述，30-60 字，用角色代称
- contrast: 20-50 字，表面怎样、实际怎样
- wants: 15-40 字，图什么
- avoids: 15-40 字，不干啥
- flaws: 15-40 字，有啥毛病
- speech: 15-40 字，说话习惯
- action: 15-40 字，办事习惯
- usage: 15-40 字，在书里干啥用
- traits: 3-5 个性格关键词
- source_names: 对应原文人物名，0-3 个（仅用于建立映射，不写进正文）
- tags: 3-5 个短标签
- intensity: 1-5 的整数

只输出 JSON 数组。如果素材不足，输出 []。

正文采样：
{sample}"""},
        ],
        temperature=0.3,
        max_tokens=2200,
    )
    items = llm.parse_json_array(content)

    roles: dict[str, str] = {}
    for item in items:
        role = resolve_role(str(item.get("role") or ""))
        if not role:
            continue
        for source in item.get("source_names") or []:
            source = str(source).strip()
            if source:
                roles[source] = role

    cards: list[dict[str, Any]] = []
    for item in items:
        name = truncate(_anonymize(str(item.get("name") or "").strip(), roles), 24)
        summary = truncate(_anonymize(str(item.get("summary") or "").strip(), roles), 160)
        if not name or len(summary) < 15:
            continue
        role = resolve_role(str(item.get("role") or ""))
        source_names = [
            str(x).strip() for x in (item.get("source_names") or []) if str(x).strip()
        ][:3]
        mentions = max(10, sum(text.count(n) for n in source_names))
        payload = {
            "role": role,
            "traits": [truncate(str(t), 12) for t in (item.get("traits") or []) if str(t).strip()][:5],
            "contrast": truncate(_anonymize(str(item.get("contrast") or ""), roles), 160),
            "wants": truncate(_anonymize(str(item.get("wants") or ""), roles), 120),
            "avoids": truncate(_anonymize(str(item.get("avoids") or ""), roles), 120),
            "flaws": truncate(_anonymize(str(item.get("flaws") or ""), roles), 120),
            "speech": truncate(_anonymize(str(item.get("speech") or ""), roles), 120),
            "action": truncate(_anonymize(str(item.get("action") or ""), roles), 120),
            "usage": truncate(_anonymize(str(item.get("usage") or ""), roles), 120),
            "evidence": [],
            "source_names": source_names,
            "mentions": mentions,
        }
        card = {
            "type": "character",
            "title": name,
            "summary": summary,
            "mechanism": "",
            "template": "",
            "excerpt": "",
            "tags": [truncate(str(t), 12) for t in (item.get("tags") or []) if str(t).strip()][:5],
            "intensity": max(1, min(5, int(item.get("intensity") or 3))),
            "position": 0.0,
            "source": "llm",
            "payload": payload,
            "chapter_title": "",
        }
        card["quality"] = _character_quality(card, mentions, source="llm")
        cards.append(card)
    cards.sort(key=lambda c: c["quality"], reverse=True)
    return {"cards": cards[:MAX_CHARACTER_CARDS], "roles": roles}


def _dedupe_story_cards(cards: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Two story cards covering the same arc are one card, not two."""
    kept: list[dict[str, Any]] = []
    for card in sorted(cards, key=lambda c: float(c.get("quality") or 0), reverse=True):
        payload = card.get("payload") or {}
        ids = set(payload.get("chapter_ids") or [])
        vec = local_embedding(_card_search_text(card, "story"))
        duplicate = False
        for other in kept:
            opayload = other.get("payload") or {}
            oids = set(opayload.get("chapter_ids") or [])
            overlap = len(ids & oids) / max(1, len(ids | oids))
            same_title = _normalize_title(card["title"]) == _normalize_title(other["title"])
            same_arc = bool(ids and oids and overlap >= 0.5)
            same_text = cosine(vec, local_embedding(_card_search_text(other, "story"))) >= 0.9
            if same_title or same_arc or same_text:
                duplicate = True
                break
        if not duplicate:
            kept.append(card)
    return kept


def _merge_character_card(keep: dict[str, Any], dup: dict[str, Any]) -> None:
    """Keep the stronger card but recover fields/aliases from the duplicate."""
    kp = keep.setdefault("payload", {})
    dp = dup.get("payload") or {}
    for key in ("contrast", "wants", "avoids", "flaws", "speech", "action", "usage"):
        if not kp.get(key) and dp.get(key):
            kp[key] = dp[key]
    kp["traits"] = list(dict.fromkeys([*(kp.get("traits") or []), *(dp.get("traits") or [])]))[:5]
    kp["evidence"] = list(dict.fromkeys([*(kp.get("evidence") or []), *(dp.get("evidence") or [])]))[:4]
    kp["source_names"] = list(dict.fromkeys([
        *(kp.get("source_names") or []), *(dp.get("source_names") or []),
    ]))
    kp["mentions"] = int(kp.get("mentions") or 0) + int(dp.get("mentions") or 0)
    keep["quality"] = _character_quality(
        keep, int(kp.get("mentions") or 0), source=keep.get("source", "rule")
    )


def _dedupe_character_cards(cards: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Same character / same archetype should produce one card, not a pile."""
    kept: list[dict[str, Any]] = []
    for card in sorted(cards, key=lambda c: float(c.get("quality") or 0), reverse=True):
        payload = card.get("payload") or {}
        names = set(payload.get("source_names") or [])
        traits = set(payload.get("traits") or [])
        archetype = card.get("title", "").split("·")[0]
        vec = local_embedding(_card_search_text(card, "character"))
        match: dict[str, Any] | None = None
        for other in kept:
            opayload = other.get("payload") or {}
            onames = set(opayload.get("source_names") or [])
            otraits = set(opayload.get("traits") or [])
            oarch = other.get("title", "").split("·")[0]
            same_name = bool(names and onames and names & onames)
            same_title = _normalize_title(card["title"]) == _normalize_title(other["title"])
            same_arch = bool(
                archetype and archetype == oarch
                and traits and otraits
                and len(traits & otraits) / max(1, len(traits | otraits)) >= 0.5
            )
            same_text = cosine(vec, local_embedding(_card_search_text(other, "character"))) >= 0.92
            if same_name or same_title or same_arch or same_text:
                match = other
                break
        if match:
            _merge_character_card(match, card)
        else:
            kept.append(card)
    return kept


# --------------------------------------------------------------------------
# Pipeline
# --------------------------------------------------------------------------

def _book_sample(text: str, limit: int = 1500) -> str:
    """Three slices from beginning/middle/end: enough for a duplicate fingerprint."""
    if len(text) <= limit * 3:
        return text
    third = len(text) // 3
    return "\n\n".join([
        text[:limit],
        text[third:third + limit],
        text[-limit:],
    ])


async def _book_fingerprint(
    text: str,
    novel_id: str,
) -> tuple[dict[str, Any] | None, list[float], str]:
    """Return (duplicate_info, vector, model). Empty vector if unavailable."""
    sample = _book_sample(text)
    vectors, model = await embedding.embed_texts([sample])
    vector = vectors[0] if vectors else []
    if not vector:
        return None, [], model

    with db.db() as conn:
        rows = conn.execute(
            """SELECT e.owner_id, e.vector FROM embeddings e
               WHERE e.owner_type='novel' AND e.model=? AND e.owner_id<>?""",
            (model, novel_id),
        ).fetchall()
        db.save_embedding(conn, "novel", novel_id, model, vector)

    if not rows:
        return None, vector, model

    import numpy as np

    matrix = np.array([unpack_vector(r["vector"]) for r in rows], dtype="float32")
    sims = matrix @ np.asarray(vector, dtype="float32")
    best = int(sims.argmax())
    similarity = float(sims[best])
    try:
        threshold = float(os.environ.get("NOVELBUDDY_DUPLICATE_THRESHOLD", "0.97"))
    except ValueError:
        threshold = 0.97
    if similarity >= threshold:
        return {
            "duplicate_of": rows[best]["owner_id"],
            "similarity": round(similarity, 4),
        }, vector, model
    return None, vector, model


def _plot_sample(text: str, limit: int = 4000) -> str:
    if len(text) <= limit * 3:
        return text
    third = len(text) // 3
    return "\n\n".join([text[:limit], text[third:third + limit], text[-limit:]])


async def llm_plot_synopsis(novel_title: str, text: str) -> str:
    content = await llm.chat_role(
        "summary",
        [
            {"role": "system", "content": "你是网文编辑，只输出一段话，不输出分析。"},
            {"role": "user", "content": f"""用 80-120 字概括《{novel_title}》的核心故事：
主角是谁、目标是什么、主要阻碍是什么、关键转折是什么、最终结局是什么。
只输出概括，不要分点，不要解释。

正文采样：
{_plot_sample(text)}"""},
        ],
        temperature=0.1,
        max_tokens=300,
    )
    return truncate(content.strip(), 240)


async def _plot_fingerprint(
    novel_title: str,
    text: str,
    novel_id: str,
    synopsis: str | None = None,
) -> tuple[dict[str, Any] | None, str]:
    """Plot-level clone detection: cheap synopsis -> embedding -> compare."""
    if not synopsis:
        synopsis = await llm_plot_synopsis(novel_title, text)
    if len(synopsis) < 20:
        return None, synopsis
    vectors, model = await embedding.embed_texts([synopsis])
    vector = vectors[0] if vectors else []
    if not vector:
        return None, synopsis
    with db.db() as conn:
        rows = conn.execute(
            """SELECT e.owner_id, e.vector FROM embeddings e
               WHERE e.owner_type='plot' AND e.model=? AND e.owner_id<>?""",
            (model, novel_id),
        ).fetchall()
        db.save_embedding(conn, "plot", novel_id, model, vector)
    if not rows:
        return None, synopsis

    import numpy as np

    matrix = np.array([unpack_vector(r["vector"]) for r in rows], dtype="float32")
    sims = matrix @ np.asarray(vector, dtype="float32")
    best = int(sims.argmax())
    similarity = float(sims[best])
    try:
        threshold = float(os.environ.get("NOVELBUDDY_PLOT_THRESHOLD", "0.93"))
    except ValueError:
        threshold = 0.93
    if similarity >= threshold:
        return {
            "duplicate_of": rows[best]["owner_id"],
            "similarity": round(similarity, 4),
            "engine": "duplicate-plot",
            "plot_synopsis": synopsis,
        }, synopsis
    return None, synopsis


async def llm_triage_chapters(
    novel_title: str,
    chapters: list[dict[str, Any]],
) -> set[int]:
    """Recall-oriented pre-filter: drop only clearly low-signal chapters."""
    total = len(chapters)
    if total <= 4:
        return set(range(total))
    keep: set[int] = set()
    batch_size = 10
    for start in range(0, total, batch_size):
        batch = chapters[start:start + batch_size]
        blocks = []
        for i, ch in enumerate(batch):
            content = ch["content"]
            probe = content[:300]
            if len(content) > 600:
                probe += "\n……\n" + content[-300:]
            blocks.append(f"【{start + i}】标题：{ch['title']}\n{probe}")
        try:
            raw = await llm.chat_role(
                "triage",
                [
                    {"role": "system", "content": "你是网文编辑，只输出 JSON 数组。"},
                    {"role": "user", "content": f"""判断下面每一章是否可能包含完整“桥段”：
有压制/危机、有一次反转或亮底牌、有旁观反应或结果。
这是召回式预筛：不确定就 keep=true，不要漏掉。
只输出 JSON 数组，每章一项：{{"index": 章号, "keep": true/false}}。

{chr(10).join(blocks)}"""},
                ],
                temperature=0,
                max_tokens=500,
            )
            items = llm.parse_json_array(raw)
        except Exception:
            items = []
        decisions: dict[int, bool] = {}
        for item in items:
            try:
                idx = int(item.get("index"))
            except (TypeError, ValueError):
                continue
            decisions[idx] = bool(item.get("keep"))
        for idx in range(start, start + len(batch)):
            if decisions.get(idx, True):
                keep.add(idx)
    # Guard against an over-aggressive model call: keep everything if it drops
    # more than 80% of the book.
    if len(keep) < total * 0.2:
        return set(range(total))
    return keep


def _duplicate_result(novel_id: str, info: dict[str, Any]) -> dict[str, Any]:
    return {
        "novel_id": novel_id,
        "chapters": 0,
        "beats": 0,
        "stories": 0,
        "characters": 0,
        "cards": 0,
        "kinds": {"trope": 0, "story": 0, "character": 0},
        "types": {},
        "candidates": 0,
        "selected": 0,
        "deduped": 0,
        "trope_budget": 0,
        "avg_quality": 0,
        "role_map": {},
        "llm_used": False,
        "llm_failed": False,
        "engine": "duplicate",
        "skipped": True,
        **info,
    }


async def extract_novel(
    novel_id: str,
    *,
    use_llm: bool = True,
    progress: Progress = None,
    should_cancel: Callable[[], bool] | None = None,
    job_id: str = "",
) -> dict[str, Any]:
    """Public entry: resumable pipeline with per-model token accounting."""
    with usage.track() as tracker:
        try:
            result = await _extract_novel(
                novel_id,
                use_llm=use_llm,
                progress=progress,
                should_cancel=should_cancel,
                tracker=tracker,
                job_id=job_id,
            )
        except BaseException as exc:
            snapshot = usage.snapshot(tracker)
            try:
                extract_state.set_usage(novel_id, snapshot)
            except Exception:
                pass
            try:
                setattr(exc, "usage_snapshot", snapshot)
            except Exception:
                pass
            raise
    result["usage"] = usage.snapshot(tracker)
    return result


def _records_from_state(
    chapters: list[dict[str, Any]],
    chapter_state: dict[str, Any],
) -> list[dict[str, Any]]:
    total = max(1, len(chapters))
    records: list[dict[str, Any]] = []
    for ci, chapter in enumerate(chapters):
        entry = chapter_state.get(str(ci))
        if not entry:
            continue
        scenes_text = split_scenes(chapter["content"])
        scenes = [
            {"id": s["id"], "index": int(s.get("index", 0))}
            for s in (entry.get("scenes") or [])
            if 0 <= int(s.get("index", -1)) < len(scenes_text)
        ]
        records.append({
            "id": entry["chapter_id"],
            "title": chapter["title"],
            "idx": ci,
            "content": chapter["content"],
            "scenes": scenes,
            "position": round((ci + 1) / total, 3),
        })
    return records


async def _extract_novel(
    novel_id: str,
    *,
    use_llm: bool = True,
    progress: Progress = None,
    should_cancel: Callable[[], bool] | None = None,
    tracker: dict[str, Any] | None = None,
    job_id: str = "",
) -> dict[str, Any]:
    settings = llm.resolve_llm()
    llm_ready = use_llm and settings.enabled

    def report(p: float, msg: str) -> None:
        if progress:
            progress(p, msg)

    def elog(stage: str, status: str, message: str, detail: dict[str, Any] | None = None) -> None:
        log_extract(novel_id, stage, status, message, detail, job_id=job_id)

    def check_cancel() -> None:
        if should_cancel and should_cancel():
            raise ExtractionCancelled("已取消拆解")

    async def cancellable(coro):
        """Let cancellation interrupt an in-flight model call promptly."""
        if not should_cancel:
            return await coro
        task = asyncio.ensure_future(coro)
        finished = False
        try:
            while True:
                done, _ = await asyncio.wait({task}, timeout=1.5)
                if task in done:
                    finished = True
                    return task.result()
                if should_cancel():
                    raise ExtractionCancelled("已取消拆解")
        finally:
            if not finished and not task.done():
                task.cancel()
                try:
                    await task
                except BaseException:
                    pass

    report(0.02, "读取全文")
    with db.db() as conn:
        novel = db.row(conn.execute("SELECT * FROM novels WHERE id=?", (novel_id,)).fetchone())
    if not novel:
        raise ValueError("novel not found")

    text = novel["content"] or ""
    report(0.03, "检测重复书目")
    duplicate, _, _ = await _book_fingerprint(text, novel_id)
    if duplicate:
        with db.db() as conn:
            conn.execute(
                "UPDATE novels SET status='ready', updated_at=? WHERE id=?",
                (db.now(), novel_id),
            )
        extract_state.clear(novel_id)
        report(1.0, "重复书目，已跳过")
        return _duplicate_result(novel_id, duplicate)

    chapters = split_chapters(text)
    if not chapters:
        raise ValueError("正文为空，无法拆解")

    total_chapters = len(chapters)
    elog(
        "extract", "start",
        f"开始拆解《{novel['title']}》：{total_chapters} 章，{len(text)} 字符，"
        f"模型{'启用' if llm_ready else '未启用'}",
        {"use_llm": bool(use_llm), "llm_ready": llm_ready, "chapters": total_chapters},
    )
    total_chars = max(1, len(text))
    signature = extract_state.signature_for(text, use_llm)
    state = extract_state.load(novel_id, signature)
    resumed = state is not None
    if state is None:
        state = {
            "v": 1,
            "use_llm": bool(use_llm),
            "plot_checked": False,
            "plot_synopsis": "",
            "triage_kept": None,
            "characters": None,
            "role_map": {},
            "chapters": {},
            "stories": {},
            "base_published": False,
            "stories_published": False,
            "characters_published": False,
            "deduped": 0,
            "llm_used": False,
            "llm_failed": False,
        }
    for key, default in (
        ("plot_checked", False),
        ("plot_synopsis", ""),
        ("triage_kept", None),
        ("characters", None),
        ("role_map", {}),
        ("chapters", {}),
        ("stories", {}),
        ("base_published", False),
        ("stories_published", False),
        ("characters_published", False),
        ("deduped", 0),
        ("llm_used", False),
        ("llm_failed", False),
    ):
        state.setdefault(key, default)
    state["v"] = 1
    state["use_llm"] = bool(use_llm)
    state["total_chapters"] = total_chapters

    def save_state() -> None:
        if tracker is not None:
            state["usage"] = usage.snapshot(tracker)
        extract_state.save(novel_id, signature, state)

    save_state()

    plot_synopsis = state.get("plot_synopsis") or ""
    if llm_ready and os.environ.get("NOVELBUDDY_PLOT_FINGERPRINT", "1") != "0":
        if not state.get("plot_checked"):
            report(0.04, "生成剧情指纹")
            check_cancel()
            plot_duplicate = None
            try:
                plot_duplicate, plot_synopsis = await cancellable(
                    _plot_fingerprint(
                        novel["title"], text, novel_id, synopsis=plot_synopsis or None
                    )
                )
            except ExtractionCancelled:
                raise
            except Exception:
                plot_duplicate = None
            state["plot_checked"] = True
            state["plot_synopsis"] = plot_synopsis or ""
            save_state()
            if plot_duplicate:
                with db.db() as conn:
                    conn.execute(
                        "UPDATE novels SET status='ready', synopsis=?, updated_at=? WHERE id=?",
                        (plot_synopsis, db.now(), novel_id),
                    )
                extract_state.clear(novel_id)
                report(1.0, "疑似同构书目，已跳过")
                return _duplicate_result(novel_id, plot_duplicate)

    if state.get("triage_kept") is None:
        triage_kept = set(range(total_chapters))
        if llm_ready and os.environ.get("NOVELBUDDY_TRIAGE", "1") != "0":
            report(0.05, "章节预筛")
            check_cancel()
            try:
                triage_kept = await cancellable(
                    llm_triage_chapters(novel["title"], chapters)
                )
            except ExtractionCancelled:
                raise
            except Exception:
                triage_kept = set(range(total_chapters))
        state["triage_kept"] = sorted(int(x) for x in triage_kept)
        save_state()
    else:
        triage_kept = {int(x) for x in (state.get("triage_kept") or [])}
    triage_skipped = total_chapters - len(triage_kept)

    if state.get("characters") is None:
        role_map: dict[str, str] = {}
        character_cards: list[dict[str, Any]] = []
        if llm_ready:
            report(0.07, "识别角色与角色映射")
            check_cancel()
            try:
                char_result = await cancellable(
                    llm_character_cards(novel["title"], text, chapters)
                )
                character_cards = char_result.get("cards") or []
                role_map = char_result.get("roles") or {}
            except ExtractionCancelled:
                raise
            except Exception as exc:
                state["llm_failed"] = True
                save_state()
                raise ExtractionPaused(
                    f"识别角色失败：{str(exc)[:160]}；进度已保存，可稍后继续拆解"
                ) from exc
            if character_cards:
                state["llm_used"] = True
        state["characters"] = character_cards
        state["role_map"] = role_map
        save_state()
    else:
        character_cards = state.get("characters") or []
        role_map = state.get("role_map") or {}

    chapter_state: dict[str, Any] = state["chapters"]
    if not state.get("base_published"):
        failed_chapters: list[int] = []
        consecutive_failures = 0
        max_failures = _env_int("NOVELBUDDY_MAX_CHAPTER_FAILURES", 3)
        for ci, chapter in enumerate(chapters):
            key = str(ci)
            if key in chapter_state:
                continue
            check_cancel()
            chapter_title = chapter["title"]
            report(
                0.08 + 0.50 * (ci / max(1, total_chapters)),
                f"拆解 {chapter_title}（{ci + 1}/{total_chapters}）",
            )
            scenes_text = split_scenes(chapter["content"])
            if not scenes_text:
                continue

            chapter_id = db.new_id("chap")
            scene_rows = [
                {"id": db.new_id("scene"), "index": si}
                for si in range(len(scenes_text))
            ]

            if llm_ready and ci not in triage_kept:
                chapter_state[key] = {
                    "chapter_id": chapter_id,
                    "title": chapter_title,
                    "scenes": scene_rows,
                    "beats": [],
                    "skipped": True,
                }
                save_state()
                continue

            rule_cands: list[dict[str, Any]] = []
            if not llm_ready:
                for si, stext in enumerate(scenes_text):
                    spans = [(si, stext)]
                    if si + 1 < len(scenes_text):
                        spans.append((si, stext + "\n\n" + scenes_text[si + 1]))
                    for start, window_text in spans:
                        end = start + (1 if window_text != stext else 0)
                        cands = detect_rule_beats(
                            window_text,
                            chapter_idx=ci,
                            scene_idx=start,
                            scene_count=len(scenes_text),
                            is_chapter_end=(end == len(scenes_text) - 1),
                            chapter_title=chapter_title,
                        )
                        for b in cands:
                            b["_scene_idx"] = _scene_for_excerpt(b, start, end, scenes_text)
                            rule_cands.append(b)

            llm_beats: dict[int, list[dict[str, Any]]] = {}
            if llm_ready:
                check_cancel()
                try:
                    payload = [
                        {
                            "index": si,
                            "text": stext,
                            "position": round((si + 1) / len(scenes_text), 3),
                        }
                        for si, stext in enumerate(scenes_text)
                    ]
                    extracted = await cancellable(
                        llm_extract_chapter(
                            novel["title"], chapter_title, payload, role_map
                        )
                    )
                    llm_beats = _group_by_scene(extracted, scenes_text)
                    if extracted:
                        state["llm_used"] = True
                    consecutive_failures = 0
                except ExtractionCancelled:
                    raise
                except Exception as exc:
                    state["llm_failed"] = True
                    failed_chapters.append(ci)
                    consecutive_failures += 1
                    save_state()
                    if consecutive_failures >= max_failures:
                        raise ExtractionPaused(
                            f"连续 {consecutive_failures} 章模型调用失败："
                            f"{str(exc)[:140]}；已保存进度，可继续拆解"
                        ) from exc
                    continue

            chapter_candidates: list[dict[str, Any]] = list(rule_cands)
            for si, items in llm_beats.items():
                for beat in items:
                    beat["_scene_idx"] = si
                    chapter_candidates.append(beat)

            best: dict[str, dict[str, Any]] = {}
            for beat in chapter_candidates:
                si = max(0, min(len(scene_rows) - 1, int(beat.get("_scene_idx") or 0)))
                srow = scene_rows[si]
                beat["chapter_id"] = chapter_id
                beat["chapter_title"] = chapter_title
                beat["scene_id"] = srow["id"]
                beat["position"] = round(
                    (ci + (si + 1) / max(1, len(scene_rows))) / max(1, total_chapters),
                    3,
                )
                rank = (
                    float(beat.get("quality") or 0),
                    int(beat["intensity"]),
                    float(beat.get("score") or 0),
                )
                prev = best.get(beat["type"])
                if prev is None or rank > (
                    float(prev.get("quality") or 0),
                    int(prev["intensity"]),
                    float(prev.get("score") or 0),
                ):
                    best[beat["type"]] = beat
            chapter_state[key] = {
                "chapter_id": chapter_id,
                "title": chapter_title,
                "scenes": scene_rows,
                "beats": list(best.values()),
            }
            save_state()

        if failed_chapters:
            save_state()
            raise ExtractionPaused(
                f"有 {len(failed_chapters)} 章拆解失败（如第 {failed_chapters[0] + 1} 章），"
                "其余进度已保存，可继续拆解"
            )

    candidates: list[dict[str, Any]] = []
    for ci in range(total_chapters):
        entry = chapter_state.get(str(ci)) or {}
        candidates.extend(entry.get("beats") or [])

    selected, budget = select_trope_cards(candidates, word_count(text))
    if not state.get("base_published"):
        report(0.58, f"精选桥段卡：{len(candidates)} 个候选中去重、评级")
        report(0.6, "与存量知识做向量去重")
        trope_pairs, trope_model = await _vector_dedupe(selected, "trope", novel_id)
        deduped = int(state.get("deduped") or 0) + (len(selected) - len(trope_pairs))
        with db.db() as conn:
            old_rows = conn.execute(
                "SELECT id FROM beats WHERE novel_id=?", (novel_id,)
            ).fetchall()
            for r in old_rows:
                conn.execute("DELETE FROM beats_fts WHERE beat_id=?", (r["id"],))
                conn.execute(
                    "DELETE FROM embeddings WHERE owner_type='beat' AND owner_id=?",
                    (r["id"],),
                )
            conn.execute("DELETE FROM beats WHERE novel_id=?", (novel_id,))
            conn.execute("DELETE FROM scenes WHERE novel_id=?", (novel_id,))
            conn.execute("DELETE FROM chapters WHERE novel_id=?", (novel_id,))
            for ci, chapter in enumerate(chapters):
                entry = chapter_state.get(str(ci))
                if not entry:
                    continue
                scenes_text = split_scenes(chapter["content"])
                conn.execute(
                    "INSERT INTO chapters(id, novel_id, idx, title, content, word_count)"
                    " VALUES (?,?,?,?,?,?)",
                    (entry["chapter_id"], novel_id, ci, chapter["title"],
                     chapter["content"], word_count(chapter["content"])),
                )
                for s in entry.get("scenes") or []:
                    si = int(s.get("index", 0))
                    stext = scenes_text[si] if 0 <= si < len(scenes_text) else ""
                    conn.execute(
                        "INSERT INTO scenes(id, chapter_id, novel_id, idx, text, word_count)"
                        " VALUES (?,?,?,?,?,?)",
                        (s["id"], entry["chapter_id"], novel_id, si, stext, word_count(stext)),
                    )
            for card, vec in trope_pairs:
                _insert_card(
                    conn, novel_id, card.get("chapter_id"), card.get("chapter_title", ""),
                    card.get("scene_id"), card, kind="trope",
                    vector=vec, embed_model=trope_model,
                )
            conn.execute(
                "DELETE FROM embeddings WHERE owner_type='beat'"
                " AND owner_id NOT IN (SELECT id FROM beats)"
            )
        state["base_published"] = True
        state["deduped"] = deduped
        save_state()

    report(0.66, "生成故事卡")
    chapter_records = _records_from_state(chapters, chapter_state)
    detected_names = _detect_names(text)
    main_name = detected_names[0] if detected_names else ""
    arcs = _build_arcs(chapter_records, total_chars)
    elog(
        "story", "start",
        f"生成故事卡：{len(arcs)} 个剧情弧，可用桥段卡 {len(selected)} 张",
        {"arcs": [f"{a[0]['title']} — {a[-1]['title']}" for a in arcs if a]},
    )
    story_state: dict[str, Any] = state["stories"]
    consecutive_story_failures = 0
    max_story_failures = _env_int("NOVELBUDDY_MAX_STORY_FAILURES", 3)
    failed_arcs: list[int] = []
    for ai, arc in enumerate(arcs):
        if not arc:
            continue
        key = str(ai)
        if key in story_state:
            continue
        check_cancel()
        arc_label = f"{arc[0]['title']} — {arc[-1]['title']}"
        report(0.66 + 0.16 * (ai / max(1, len(arcs))), f"生成故事卡：{arc[0]['title']}")
        arc_cards = _arc_cards(arc, selected)
        if not (llm_ready and arc_cards):
            reason = "未启用大模型" if not llm_ready else "该剧情弧没有可用的桥段卡"
            story_state[key] = None
            elog("story", "skip", f"跳过故事卡 {arc_label}：{reason}",
                 {"arc": ai, "cards": len(arc_cards)})
            save_state()
            continue
        card: dict[str, Any] | None = None
        digest = _chapter_digest(arc, arc_cards)

        def arc_log(status: str, message: str, detail: dict[str, Any] | None = None,
                    _ai: int = ai, _label: str = arc_label) -> None:
            elog("story", status, f"故事卡 {_label}：{message}",
                 {"arc": _ai, **(detail or {})})

        try:
            card = await cancellable(
                llm_story_card(
                    novel["title"], arc, arc_cards, main_name, role_map, log=arc_log
                )
            )
            if card:
                card = await cancellable(
                    llm_story_review(card, digest, main_name, log=arc_log)
                )
                if card:
                    _anonymize_story(card, role_map)
                    state["llm_used"] = True
            else:
                arc_log("reject", "生成阶段未通过校验")
            consecutive_story_failures = 0
        except ExtractionCancelled:
            raise
        except Exception as exc:
            state["llm_failed"] = True
            consecutive_story_failures += 1
            failed_arcs.append(ai)
            arc_log("error", f"模型调用异常：{str(exc)[:160]}")
            save_state()
            if consecutive_story_failures >= max_story_failures:
                raise ExtractionPaused("生成故事卡连续失败；进度已保存，可稍后继续拆解")
            continue
        story_state[key] = card
        save_state()
    for ai in failed_arcs:
        story_state[str(ai)] = None
    if failed_arcs:
        save_state()

    if not state.get("stories_published"):
        story_cards = [
            story_state[str(i)]
            for i in range(len(arcs))
            if story_state.get(str(i))
        ]
        low_quality = [c for c in story_cards if c["quality"] < STORY_MIN_QUALITY]
        for c in low_quality:
            elog("story", "drop", f"质量分低于 {STORY_MIN_QUALITY:g}：{c.get('title','')}",
                 {"quality": c.get("quality")})
        story_cards = [c for c in story_cards if c["quality"] >= STORY_MIN_QUALITY]
        before_dedupe = len(story_cards)
        story_cards = _dedupe_story_cards(story_cards)[:MAX_STORY_CARDS]
        if before_dedupe != len(story_cards):
            elog("story", "drop", f"去重移除 {before_dedupe - len(story_cards)} 张重复/超限故事卡",
                 {"before": before_dedupe, "after": len(story_cards)})
        story_pairs, story_model = await _vector_dedupe(story_cards, "story", novel_id)
        if len(story_pairs) != len(story_cards):
            elog("story", "drop", f"与知识库重复移除 {len(story_cards) - len(story_pairs)} 张故事卡",
                 {"before": len(story_cards), "after": len(story_pairs)})
        deduped = int(state.get("deduped") or 0) + (len(story_cards) - len(story_pairs))
        with db.db() as conn:
            old_rows = conn.execute(
                "SELECT id FROM beats WHERE novel_id=? AND kind='story'", (novel_id,)
            ).fetchall()
            for r in old_rows:
                conn.execute("DELETE FROM beats_fts WHERE beat_id=?", (r["id"],))
                conn.execute(
                    "DELETE FROM embeddings WHERE owner_type='beat' AND owner_id=?",
                    (r["id"],),
                )
                conn.execute("DELETE FROM beats WHERE id=?", (r["id"],))
            for card, vec in story_pairs:
                _insert_card(
                    conn, novel_id, None, card.get("chapter_title", ""), None, card,
                    kind="story", vector=vec, embed_model=story_model,
                )
        state["stories_published"] = True
        state["deduped"] = deduped
        save_state()
        elog("story", "done", f"故事卡发布完成：{len(story_pairs)} 张",
             {"published": len(story_pairs), "deduped": deduped})

    report(0.84, "整理人设卡")
    if not state.get("characters_published"):
        character_cards = _dedupe_character_cards(character_cards)
        character_cards = [
            c for c in character_cards if c["quality"] >= CHARACTER_MIN_QUALITY
        ][:MAX_CHARACTER_CARDS]
        character_pairs, character_model = await _vector_dedupe(
            character_cards, "character", novel_id
        )
        deduped = int(state.get("deduped") or 0) + (
            len(character_cards) - len(character_pairs)
        )
        with db.db() as conn:
            old_rows = conn.execute(
                "SELECT id FROM beats WHERE novel_id=? AND kind='character'", (novel_id,)
            ).fetchall()
            for r in old_rows:
                conn.execute("DELETE FROM beats_fts WHERE beat_id=?", (r["id"],))
                conn.execute(
                    "DELETE FROM embeddings WHERE owner_type='beat' AND owner_id=?",
                    (r["id"],),
                )
                conn.execute("DELETE FROM beats WHERE id=?", (r["id"],))
            for card, vec in character_pairs:
                _insert_card(
                    conn, novel_id, None, "", None, card, kind="character",
                    vector=vec, embed_model=character_model,
                )
        state["characters_published"] = True
        state["deduped"] = deduped
        save_state()

    synopsis = plot_synopsis or novel.get("synopsis") or ""
    if not synopsis and chapters:
        first = re.sub(r"\s+", " ", chapters[0]["content"])
        synopsis = truncate(first, 140)

    with db.db() as conn:
        conn.execute(
            "UPDATE novels SET word_count=?, synopsis=?, role_map=?, status='ready', updated_at=? WHERE id=?",
            (word_count(text), synopsis, db.json_dumps(role_map), db.now(), novel_id),
        )
        kind_rows = conn.execute(
            "SELECT kind, COUNT(*) c FROM beats WHERE novel_id=? GROUP BY kind", (novel_id,)
        ).fetchall()
        kind_counts = {"trope": 0, "story": 0, "character": 0}
        for r in kind_rows:
            if r["kind"] in kind_counts:
                kind_counts[r["kind"]] = int(r["c"])
        avg_row = conn.execute(
            "SELECT AVG(quality) AS q FROM beats WHERE novel_id=?", (novel_id,)
        ).fetchone()
        type_rows = conn.execute(
            "SELECT type, COUNT(*) c FROM beats WHERE novel_id=? AND kind='trope' GROUP BY type",
            (novel_id,),
        ).fetchall()

    avg_quality = round(float(avg_row["q"] or 0), 1) if avg_row else 0.0
    type_counts = {type_name(r["type"]): int(r["c"]) for r in type_rows}
    all_cards = sum(kind_counts.values())
    llm_used = bool(state.get("llm_used")) or any(
        c.get("source") == "llm" for c in candidates
    )
    deduped = int(state.get("deduped") or 0)

    report(1.0, "拆解完成")
    result = {
        "novel_id": novel_id,
        "chapters": total_chapters,
        "beats": kind_counts["trope"],
        "stories": kind_counts["story"],
        "characters": kind_counts["character"],
        "cards": all_cards,
        "kinds": kind_counts,
        "types": type_counts,
        "candidates": len(candidates),
        "selected": len(selected),
        "deduped": deduped,
        "triage_skipped": triage_skipped,
        "trope_budget": budget,
        "avg_quality": avg_quality,
        "role_map": role_map,
        "llm_used": llm_used,
        "llm_failed": bool(state.get("llm_failed")),
        "engine": "llm+role" if llm_used else "rule",
        "resumed": resumed,
    }
    elog(
        "extract", "done",
        f"拆解完成：桥段卡 {kind_counts['trope']}、故事卡 {kind_counts['story']}、"
        f"人设卡 {kind_counts['character']}",
        {"result": result},
    )
    extract_state.clear(novel_id)
    return result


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


def _role_map_for_novel(novel: dict[str, Any]) -> dict[str, str]:
    raw = novel.get("role_map")
    if isinstance(raw, str) and raw.strip():
        try:
            data = json.loads(raw)
            if isinstance(data, dict) and data:
                return {str(k): str(v) for k, v in data.items()}
        except (TypeError, ValueError):
            pass
    with db.db() as conn:
        rows = conn.execute(
            "SELECT result FROM jobs WHERE novel_id=? AND kind='extract'"
            " ORDER BY created_at DESC LIMIT 20",
            (novel["id"],),
        ).fetchall()
    for row in rows:
        try:
            result = json.loads(row["result"] or "{}")
        except (TypeError, ValueError):
            continue
        role_map = result.get("role_map") if isinstance(result, dict) else None
        if isinstance(role_map, dict) and role_map:
            return {str(k): str(v) for k, v in role_map.items()}
    return {}


async def rebuild_story_cards(
    novel_id: str,
    *,
    use_llm: bool = True,
    progress: Progress = None,
    should_cancel: Callable[[], bool] | None = None,
    job_id: str = "",
) -> dict[str, Any]:
    """Regenerate only story cards from already-extracted chapters + trope cards.

    This avoids paying for a full re-extraction when a book already has its
    chapter/trope data (e.g. an older run produced 0 story cards).
    """
    settings = llm.resolve_llm()
    llm_ready = use_llm and settings.enabled

    def report(p: float, msg: str) -> None:
        if progress:
            progress(p, msg)

    def elog(stage: str, status: str, message: str,
             detail: dict[str, Any] | None = None) -> None:
        log_extract(novel_id, stage, status, message, detail, job_id=job_id)

    def check_cancel() -> None:
        if should_cancel and should_cancel():
            raise ExtractionCancelled("已取消生成故事卡")

    async def cancellable(coro):
        if not should_cancel:
            return await coro
        task = asyncio.ensure_future(coro)
        finished = False
        try:
            while True:
                done, _ = await asyncio.wait({task}, timeout=1.5)
                if task in done:
                    finished = True
                    return task.result()
                if should_cancel():
                    raise ExtractionCancelled("已取消生成故事卡")
        finally:
            if not finished and not task.done():
                task.cancel()
                try:
                    await task
                except BaseException:
                    pass

    with db.db() as conn:
        novel = db.row(conn.execute("SELECT * FROM novels WHERE id=?", (novel_id,)).fetchone())
        if not novel:
            raise ValueError("novel not found")
        chapter_rows = conn.execute(
            "SELECT id, idx, title, content FROM chapters WHERE novel_id=? ORDER BY idx",
            (novel_id,),
        ).fetchall()
        beat_rows = conn.execute(
            "SELECT * FROM beats WHERE novel_id=? AND COALESCE(kind,'trope')='trope'"
            " ORDER BY position ASC",
            (novel_id,),
        ).fetchall()

    chapters = [dict(r) for r in chapter_rows]
    if not chapters:
        raise ValueError("这本书还没有章节数据，请先完成一次拆书")
    total_ch = max(1, len(chapters))
    for i, ch in enumerate(chapters):
        ch["position"] = round((i + 1) / total_ch, 3)
    trope_cards: list[dict[str, Any]] = []
    for r in beat_rows:
        d = dict(r)
        for key in ("tags",):
            if isinstance(d.get(key), str):
                try:
                    d[key] = json.loads(d[key])
                except (TypeError, ValueError):
                    d[key] = []
        if isinstance(d.get("payload"), str):
            try:
                d["payload"] = json.loads(d["payload"])
            except (TypeError, ValueError):
                d["payload"] = {}
        trope_cards.append(d)
    if not trope_cards:
        raise ValueError("这本书还没有桥段卡，无法生成故事卡")

    role_map = _role_map_for_novel(novel)
    detected_names = _detect_names(novel.get("content") or "")
    main_name = detected_names[0] if detected_names else ""
    total_chars = max(1, len(novel.get("content") or ""))
    arcs = _build_arcs(chapters, total_chars)
    elog(
        "story", "start",
        f"重新生成故事卡：{len(arcs)} 个剧情弧，{len(chapters)} 章，"
        f"可用桥段卡 {len(trope_cards)} 张，模型{'启用' if llm_ready else '未启用'}",
        {"arcs": [f"{a[0]['title']} — {a[-1]['title']}" for a in arcs if a]},
    )
    if not llm_ready:
        elog("story", "skip", "未启用大模型，无法生成故事卡")
        return {
            "novel_id": novel_id, "chapters": len(chapters), "arcs": len(arcs),
            "candidates": 0, "stories": 0, "deduped": 0, "llm_used": False,
            "engine": "rule", "skipped": True,
        }

    cards: list[dict[str, Any]] = []
    llm_used = False
    for ai, arc in enumerate(arcs):
        if not arc:
            continue
        check_cancel()
        arc_label = f"{arc[0]['title']} — {arc[-1]['title']}"
        report(0.1 + 0.7 * (ai / max(1, len(arcs))), f"生成故事卡：{arc[0]['title']}")
        arc_cards = _arc_cards(arc, trope_cards)
        if not arc_cards:
            elog("story", "skip", f"跳过故事卡 {arc_label}：该剧情弧没有可用的桥段卡",
                 {"arc": ai})
            continue
        digest = _chapter_digest(arc, arc_cards)

        def arc_log(status: str, message: str, detail: dict[str, Any] | None = None,
                    _ai: int = ai, _label: str = arc_label) -> None:
            elog("story", status, f"故事卡 {_label}：{message}",
                 {"arc": _ai, **(detail or {})})

        try:
            card = await cancellable(
                llm_story_card(
                    novel["title"], arc, arc_cards, main_name, role_map, log=arc_log
                )
            )
            if not card:
                arc_log("reject", "生成阶段未通过校验")
                continue
            card = await cancellable(
                llm_story_review(card, digest, main_name, log=arc_log)
            )
            if not card:
                arc_log("reject", "审稿阶段未通过")
                continue
            _anonymize_story(card, role_map)
            cards.append(card)
            llm_used = True
        except ExtractionCancelled:
            raise
        except Exception as exc:
            arc_log("error", f"模型调用异常：{str(exc)[:160]}")
            continue

    low_quality = [c for c in cards if c["quality"] < STORY_MIN_QUALITY]
    for c in low_quality:
        elog("story", "drop", f"质量分低于 {STORY_MIN_QUALITY:g}：{c.get('title','')}",
             {"quality": c.get("quality")})
    kept = [c for c in cards if c["quality"] >= STORY_MIN_QUALITY]
    before_dedupe = len(kept)
    kept = _dedupe_story_cards(kept)[:MAX_STORY_CARDS]
    if before_dedupe != len(kept):
        elog("story", "drop", f"去重移除 {before_dedupe - len(kept)} 张重复/超限故事卡",
             {"before": before_dedupe, "after": len(kept)})
    report(0.85, "故事卡去重与发布")
    story_pairs, story_model = await _vector_dedupe(kept, "story", novel_id)
    if len(story_pairs) != len(kept):
        elog("story", "drop", f"与知识库重复移除 {len(kept) - len(story_pairs)} 张故事卡",
             {"before": len(kept), "after": len(story_pairs)})
    deduped = len(kept) - len(story_pairs)
    with db.db() as conn:
        old_rows = conn.execute(
            "SELECT id FROM beats WHERE novel_id=? AND kind='story'", (novel_id,)
        ).fetchall()
        for r in old_rows:
            conn.execute("DELETE FROM beats_fts WHERE beat_id=?", (r["id"],))
            conn.execute(
                "DELETE FROM embeddings WHERE owner_type='beat' AND owner_id=?",
                (r["id"],),
            )
            conn.execute("DELETE FROM beats WHERE id=?", (r["id"],))
        for card, vec in story_pairs:
            _insert_card(
                conn, novel_id, None, card.get("chapter_title", ""), None, card,
                kind="story", vector=vec, embed_model=story_model,
            )
        conn.execute(
            "UPDATE novels SET status='ready', updated_at=? WHERE id=?",
            (db.now(), novel_id),
        )
    result = {
        "novel_id": novel_id,
        "chapters": len(chapters),
        "arcs": len(arcs),
        "candidates": len(cards),
        "stories": len(story_pairs),
        "deduped": deduped,
        "llm_used": llm_used,
        "engine": "llm+role" if llm_used else "rule",
    }
    elog("story", "done", f"故事卡生成完成：发布 {len(story_pairs)} 张",
         {"result": result})
    report(1.0, "故事卡生成完成")
    return result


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
