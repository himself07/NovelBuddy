import asyncio

from app import db
from app.extract import analyze_text, detect_rule_beats, extract_novel
from app.taxonomy import BEAT_TYPES


def test_extract_rule_mode_produces_tropes_only(kb_novel_id):
    result = asyncio.run(extract_novel(kb_novel_id, use_llm=False))
    assert result["chapters"] == 6
    assert result["engine"] == "rule"
    # Quality-first: a 6-chapter demo should yield a curated shelf, not a dump.
    assert 5 <= result["beats"] <= 12
    assert result["kinds"]["trope"] == result["beats"]
    # Story/character cards are model-only; rules cannot produce a trustworthy 合
    # or standardized role cards.
    assert result["stories"] == 0
    assert result["characters"] == 0
    assert result["cards"] == result["beats"]

    with db.db() as conn:
        rows = conn.execute("SELECT * FROM beats WHERE novel_id=?", (kb_novel_id,)).fetchall()
    assert rows
    assert {r["kind"] for r in rows} == {"trope"}

    trope_types = {r["type"] for r in rows}
    assert {"face_slap", "reveal", "comeback"} <= trope_types

    for r in rows:
        assert r["type"] in {t["key"] for t in BEAT_TYPES}
        assert 1 <= r["intensity"] <= 5
        assert 0 <= r["position"] <= 1
        assert r["title"] and not r["title"].startswith(("“", '"', "「"))
        assert r["summary"]
        assert r["quality"] >= 52


def test_quality_filter_keeps_only_strong_tropes(kb_novel_id):
    with db.db() as conn:
        low = conn.execute(
            "SELECT COUNT(*) c FROM beats WHERE novel_id=? AND kind='trope' AND quality < 52",
            (kb_novel_id,),
        ).fetchone()["c"]
        candidates = conn.execute(
            "SELECT COUNT(*) c FROM beats WHERE novel_id=? AND kind='trope'",
            (kb_novel_id,),
        ).fetchone()["c"]
    assert low == 0
    assert candidates <= 12


def test_story_quality_requires_goal_and_outcome():
    from app.extract import _story_quality

    steps = [
        {"phase": phase, "title": f"步骤{i}", "description": "谁做了什么导致什么" * 5}
        for i, phase in enumerate(("起", "承", "转", "合"))
    ]
    base = {
        "title": "测试故事",
        "summary": "起因目标阻碍转折结局" * 8,
        "source": "llm",
        "payload": {
            "goal": "",
            "outcome": "",
            "steps": steps,
            "lines": {"bright": "明线", "dark": "暗线"},
            "impact": {"characters": "x", "plot": "y", "world": "z"},
        },
    }
    full = {
        **base,
        "payload": {
            **base["payload"],
            "goal": "主角想拿回属于自己的东西",
            "outcome": "主角夺回家产并与旧关系彻底切割，对手失势",
        },
    }
    assert _story_quality(full) > _story_quality(base)


def test_rule_character_helper_extracts_traits():
    from app.extract import _dedupe_character_cards, _rule_character_cards
    from app.seed import DEMO_TEXT

    cards = _rule_character_cards(DEMO_TEXT, [])
    assert cards
    card = cards[0]
    assert card["payload"]["traits"]
    assert card["payload"]["evidence"]
    assert card["payload"]["source_names"]

    deduped = _dedupe_character_cards(cards * 2)
    names = [n for c in deduped for n in c["payload"]["source_names"]]
    assert len(names) == len(set(names))
    assert len(deduped) <= len(cards)


def test_one_card_per_type_per_chapter(kb_novel_id):
    with db.db() as conn:
        rows = conn.execute(
            "SELECT chapter_id, type, COUNT(*) c FROM beats WHERE novel_id=?"
            " GROUP BY chapter_id, type",
            (kb_novel_id,),
        ).fetchall()
    assert all(r["c"] == 1 for r in rows)


def test_cards_sorted_by_reading_progress(kb_novel_id):
    with db.db() as conn:
        positions = [
            r["position"] for r in conn.execute(
                "SELECT position FROM beats WHERE novel_id=? ORDER BY position",
                (kb_novel_id,),
            )
        ]
    assert positions == sorted(positions)


def test_anonymize_replaces_names_with_roles():
    from app.extract import _anonymize, _anonymize_story

    roles = {"林砚": "男主", "苏清鸢": "女主"}
    assert _anonymize("林砚看着苏清鸢，林砚笑了", roles) == "男主看着女主，男主笑了"

    card = {
        "title": "林砚退婚",
        "summary": "林砚被苏清鸢退婚",
        "tags": ["林砚"],
        "payload": {
            "goal": "林砚想查清真相",
            "outcome": "林砚离开",
            "steps": [{
                "title": "林砚登场",
                "description": "林砚被嘲笑",
                "substeps": ["林砚沉默"],
            }],
            "lines": {"bright": "林砚反击", "dark": "林砚布局"},
            "impact": {"characters": "林砚与苏清鸢决裂"},
        },
    }
    _anonymize_story(card, roles)
    assert "林砚" not in str(card)


def test_vector_dedupe_skips_existing_card(kb_novel_id):
    from app import retrieve
    from app.extract import _vector_dedupe

    existing = retrieve.search("", kind="trope", precision=1, limit=1)["results"][0]
    card = {
        key: existing.get(key)
        for key in ("type", "title", "summary", "mechanism", "template",
                    "excerpt", "tags", "intensity", "position", "payload", "source")
    }
    kept, _ = asyncio.run(_vector_dedupe([card], "trope", "novel_other"))
    assert kept == []
    scene = (
        "“一个连灵气都聚不起来的废物，也配站在这里？”林骁冷笑。\n\n"
        "林砚抬手，一道剑光掠过。林骁双膝跪地，脸色惨白，瞳孔骤缩。\n\n"
        "满场鸦雀无声，所有人倒吸一口凉气。"
    )
    beats = detect_rule_beats(scene, scene_count=1, is_chapter_end=True)
    keys = [b["type"] for b in beats]
    assert "face_slap" in keys
    assert 1 <= max(b["intensity"] for b in beats) <= 5


def test_llm_story_card_rejects_missing_outcome(monkeypatch):
    import json

    from app import extract, llm

    async def fake_chat(messages, **kwargs):
        return json.dumps({
            "title": "退婚翻盘",
            "goal": "男主想查清真相",
            "summary": "起因目标阻碍转折结局" * 10,
            "steps": [
                {"phase": p, "title": p, "description": "谁做了什么导致什么" * 5}
                for p in ("起", "承", "转", "合")
            ],
            "outcome": "",
            "lines": {"bright": "明线", "dark": "暗线"},
            "impact": {"characters": "x", "plot": "y", "world": "z"},
            "tags": [],
            "intensity": 4,
        }, ensure_ascii=False)

    monkeypatch.setattr(llm, "chat", fake_chat)
    arc = [{"id": "c1", "title": "第一章", "position": 0.1, "content": "正文"}]
    card = asyncio.run(extract.llm_story_card("书", arc, [], "男主"))
    assert card is None


def test_llm_trope_prompt_handles_camera_script_without_keyword_blacklist(monkeypatch):
    import json

    from app import extract, llm

    captured = {}

    async def fake_chat(messages, **kwargs):
        captured["messages"] = messages
        return json.dumps([{
            "scene_index": 0,
            "type": "face_slap",
            "title": "测试桥段",
            "summary": "镜头切到男主，镜头拉远，画面给到特写，男主缓缓抬头。",
            "hook": "被轻视",
            "conflict": "表面与真实",
            "release": "男主抬手",
            "loop": "全场死寂",
            "mechanism": "先压后扬",
            "template": "压制→反转→反应",
            "intensity": 4,
            "tags": [],
            "quote": "",
        }], ensure_ascii=False)

    monkeypatch.setattr(llm, "chat", fake_chat)
    out = asyncio.run(extract.llm_extract_chapter(
        "书", "第一章",
        [{"index": 0, "text": "男主抬手，剑匣一震。全场死寂。", "position": 0.5}],
        {"男主": "男主"},
    ))
    # The model prompt owns this judgment; there is no hard-coded keyword gate.
    assert "镜头" in captured["messages"][-1]["content"]
    assert len(out) == 1
    assert out[0]["summary"].startswith("镜头切到")


def test_level_up_rejects_sabotage_backstory():
    scene = "三年前我丹田碎裂，是有人在我突破时动了手脚。从那以后，我再也无法修炼，成了所有人眼里的废物。"
    beats = detect_rule_beats(scene, scene_count=1)
    assert "level_up" not in [b["type"] for b in beats]


def test_progression_lines_detected_as_level_up():
    scene = "林砚闭上眼。炼气一层。炼气二层。一直到炼气三层，那股力量才缓缓停下。他睁开眼，眸子里有一线剑光。"
    beats = detect_rule_beats(scene, scene_count=1)
    assert "level_up" in [b["type"] for b in beats]


def test_analyze_text_reports_density():
    text = (
        "“废物也敢上台？”林骁冷笑。\n\n"
        "林砚抬手一剑。林骁双膝跪地，脸色惨白，全场鸦雀无声。\n\n"
        "“我从来没说过，我只炼气三层。”"
    )
    result = analyze_text(text)
    assert result["word_count"] > 0
    assert result["beat_count"] >= 1
    assert result["density_per_1k"] > 0
