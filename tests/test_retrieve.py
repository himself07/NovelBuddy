from app import retrieve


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
    assert "强度" in text
