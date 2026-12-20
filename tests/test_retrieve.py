from app import db, retrieve
from app.extract import _insert_card


def _ensure_semantic_cards(novel_id: str) -> None:
    """Rule mode no longer creates story/character cards; seed them for retrieval tests."""
    with db.db() as conn:
        for kind in ("story", "character"):
            if conn.execute(
                "SELECT 1 FROM beats WHERE novel_id=? AND kind=?", (novel_id, kind)
            ).fetchone():
                continue
            card = {
                "type": kind,
                "title": "测试故事卡" if kind == "story" else "测试人设卡",
                "summary": "测试用卡片梗概，用于验证按粒度检索。",
                "mechanism": "",
                "template": "",
                "excerpt": "",
                "tags": [kind],
                "intensity": 3,
                "quality": 60,
                "position": 0.5,
                "source": "test",
                "payload": {
                    "steps": [],
                    "impact": {},
                    "traits": ["测试"],
                    "source_names": [],
                },
            }
            _insert_card(conn, novel_id, None, "", None, card, kind=kind)


def test_precision_tiers_all_return_face_slap(kb_novel_id):
    for precision in (1, 2, 3):
        res = retrieve.search("退婚打脸", precision=precision, limit=5)
        assert res["label"]
        assert res["results"], f"precision {precision} returned nothing"
        assert res["results"][0]["type"] == "face_slap"


def test_type_filter(kb_novel_id):
    res = retrieve.search("", beat_type="身份揭露", precision=1, limit=5)
    assert res["results"]
    assert all(b["type"] == "reveal" for b in res["results"])


def test_min_intensity_filter(kb_novel_id):
    res = retrieve.search("", min_intensity=4, precision=2, limit=20)
    assert res["results"]
    assert all(b["intensity"] >= 4 for b in res["results"])


def test_deep_recall_finds_comeback(kb_novel_id):
    res = retrieve.search("越阶反杀", precision=3, limit=3)
    assert res["results"][0]["type"] == "comeback"


def test_limit_is_respected(kb_novel_id):
    res = retrieve.search("打脸", precision=3, limit=2)
    assert len(res["results"]) <= 2


def test_unknown_query_does_not_crash(kb_novel_id):
    res = retrieve.search("完全不存在的桥段关键词xyz", precision=3, limit=5)
    assert isinstance(res["results"], list)


def test_get_beat_returns_scene(kb_novel_id):
    res = retrieve.search("打脸", precision=2, limit=1)
    beat = retrieve.get_beat(res["results"][0]["id"])
    assert beat and beat["scene_text"]
    assert beat["type_name"]


def test_format_cards_contains_id(kb_novel_id):
    res = retrieve.search("打脸", precision=2, limit=2)
    text = retrieve.format_cards(res["results"])
    assert "beat_id:" in text
    assert "质量" in text
    assert "桥段卡" in text


def test_kind_filter_separates_granularities(kb_novel_id):
    _ensure_semantic_cards(kb_novel_id)
    tropes = retrieve.search("", kind="trope", precision=1, limit=20)
    assert tropes["results"]
    assert all(b["kind"] == "trope" for b in tropes["results"])

    stories = retrieve.search("", kind="story", precision=1, limit=20)
    assert stories["results"]
    assert all(b["kind"] == "story" for b in stories["results"])

    characters = retrieve.search("", kind="character", precision=1, limit=20)
    assert characters["results"]
    assert all(b["kind"] == "character" for b in characters["results"])


def test_search_all_kinds_when_kind_is_none(kb_novel_id):
    _ensure_semantic_cards(kb_novel_id)
    res = retrieve.search("", kind=None, precision=1, limit=30, novel_id=kb_novel_id)
    assert {b["kind"] for b in res["results"]} >= {"trope", "story", "character"}


def test_quality_is_exposed_and_ranked(kb_novel_id):
    res = retrieve.search("", kind="trope", precision=1, limit=10)
    assert all("quality" in b and b["quality"] > 0 for b in res["results"])
    scores = [b["quality"] for b in res["results"]]
    assert scores == sorted(scores, reverse=True)


def test_search_can_restrict_to_selected_novels(kb_novel_id):
    # 只允许检索指定作品；用不存在的作品 id 应返回空结果
    res = retrieve.search("退婚打脸", precision=3, limit=5, novel_ids=[kb_novel_id])
    assert res["results"]
    assert all(b["novel_id"] == kb_novel_id for b in res["results"])

    empty = retrieve.search("退婚打脸", precision=3, limit=5, novel_ids=["nonexistent"])
    assert empty["results"] == []

    # 空列表/None 表示不限定范围
    all_res = retrieve.search("退婚打脸", precision=3, limit=5, novel_ids=[])
    assert all_res["results"]
