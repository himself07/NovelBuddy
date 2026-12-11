import asyncio

from app import db
from app.extract import analyze_text, detect_rule_beats, extract_novel
from app.taxonomy import BEAT_TYPES


def test_extract_produces_typed_cards(kb_novel_id):
    result = asyncio.run(extract_novel(kb_novel_id, use_llm=False))
    assert result["chapters"] == 6
    assert result["beats"] >= 10
    assert result["engine"] == "rule"

    with db.db() as conn:
        rows = conn.execute("SELECT * FROM beats WHERE novel_id=?", (kb_novel_id,)).fetchall()
    assert rows
    types = {r["type"] for r in rows}
    assert {"face_slap", "cheat", "reveal", "comeback"} <= types

    for r in rows:
        assert r["type"] in {t["key"] for t in BEAT_TYPES}
        assert 1 <= r["intensity"] <= 5
        assert 0 <= r["position"] <= 1
        assert r["title"] and not r["title"].startswith(("“", '"', "「"))
        assert r["summary"]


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


def test_detect_face_slap_requires_pressure_and_reaction():
    scene = (
        "“一个连灵气都聚不起来的废物，也配站在这里？”林骁冷笑。\n\n"
        "林砚抬手，一道剑光掠过。林骁双膝跪地，脸色惨白，瞳孔骤缩。\n\n"
        "满场鸦雀无声，所有人倒吸一口凉气。"
    )
    beats = detect_rule_beats(scene, scene_count=1, is_chapter_end=True)
    keys = [b["type"] for b in beats]
    assert "face_slap" in keys
    assert 1 <= max(b["intensity"] for b in beats) <= 5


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
