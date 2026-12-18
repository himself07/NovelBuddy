from app import mentions

DRAFT = "第1章 甲\n正文甲\n\n第2章 乙\n正文乙"


def test_resolve_chapter_pick():
    out = mentions.resolve(DRAFT, [{"type": "chapter", "index": 1}], "")
    assert len(out) == 1
    assert out[0]["title"] == "第2章 乙"
    assert "正文乙" in out[0]["content"]


def test_resolve_from_typed_at_token():
    out = mentions.resolve(DRAFT, [], "参考 @第2章 的写法")
    assert [m["title"] for m in out] == ["第2章 乙"]

    out = mentions.resolve(DRAFT, [], "接上 @第1章 甲 的情绪")
    assert [m["title"] for m in out] == ["第1章 甲"]


def test_resolve_dedupes_and_caps():
    draft = "\n\n".join(f"第{i}章 标题\n正文{i}" for i in range(1, 6))
    picks = [{"type": "chapter", "index": i} for i in [0, 1, 2, 3, 4, 1]]
    out = mentions.resolve(draft, picks)
    assert len(out) == 3
    assert len({m["ref"] for m in out}) == 3


def test_resolve_ignores_bad_input():
    assert mentions.resolve(DRAFT, [{"type": "chapter", "index": 99}], "") == []
    assert mentions.resolve(DRAFT, [{"type": "beat", "id": "beat_missing"}], "") == []
