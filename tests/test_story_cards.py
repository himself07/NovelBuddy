import asyncio
import json
from types import SimpleNamespace

from app import db, extract, llm


def _story_payload(**over):
    card = {
        "title": "退婚之后翻盘",
        "goal": "她想查清母亲留下的账本去向",
        "summary": "起因是她被当众退婚，目标是保住铺子；阻碍来自族中长辈；转折是账本曝光；最终她夺回铺子并逼退对手。",
        "steps": [
            {"phase": "起", "title": "当众退婚", "description": "她在宴席上被当众退婚，族中长辈收走铺子钥匙，她第一次看清众人嘴脸。"},
            {"phase": "承", "title": "暗中查账", "description": "她夜里翻找旧账本，发现父亲留下的印鉴与账册对不上，意识到有人做局。"},
            {"phase": "转", "title": "账本曝光", "description": "族会当日她拿出账本与印鉴，当众揭穿长辈挪用银两，局势瞬间反转。"},
            {"phase": "合", "title": "夺回铺子", "description": "她拿回铺子并逼退长辈，退婚方上门赔礼，她与旧日关系彻底切割。"},
        ],
        "outcome": "她夺回铺子并把长辈逐出族会，退婚方登门赔礼，关系不可逆地破裂。",
        "lines": {"bright": "她在台前硬撑并当众反击", "dark": "她提前藏好账本等待族会"},
        "impact": {"characters": "她与退婚方彻底决裂", "plot": "主线身世伏笔浮出水面", "world": "族中权力格局洗牌"},
        "tags": ["退婚", "翻盘"],
        "intensity": 4,
    }
    card.update(over)
    return card


def _make_book() -> str:
    content = "\n\n".join(
        f"第{i}章 风波{i}\n她在宴席上被当众退婚，族中长辈收走铺子钥匙。她转身拿出账本，众人脸色惨白。"
        for i in range(1, 5)
    )
    nid = db.new_id("novel")
    with db.db() as conn:
        conn.execute(
            "INSERT INTO novels(id,title,author,genre,kind,synopsis,content,word_count,status,created_at,updated_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (nid, "故事卡测试书", "", "", "kb", "", content, len(content), "ready", db.now(), db.now()),
        )
    return nid


def _cleanup(nid: str) -> None:
    with db.db() as conn:
        conn.execute(
            "DELETE FROM embeddings WHERE owner_type='beat' AND owner_id IN"
            " (SELECT id FROM beats WHERE novel_id=?)",
            (nid,),
        )
        conn.execute("DELETE FROM beats_fts WHERE beat_id IN (SELECT id FROM beats WHERE novel_id=?)", (nid,))
        conn.execute("DELETE FROM beats WHERE novel_id=?", (nid,))
        conn.execute("DELETE FROM chapters WHERE novel_id=?", (nid,))
        conn.execute("DELETE FROM scenes WHERE novel_id=?", (nid,))
        conn.execute("DELETE FROM extract_logs WHERE novel_id=?", (nid,))
        conn.execute("DELETE FROM extract_checkpoints WHERE novel_id=?", (nid,))
        conn.execute("DELETE FROM novels WHERE id=?", (nid,))


def test_story_card_keeps_pronoun_subjects(monkeypatch):
    async def fake_chat(messages, **kwargs):
        return json.dumps(_story_payload(), ensure_ascii=False)

    monkeypatch.setattr(llm, "chat", fake_chat)
    arc = [{"id": "c1", "title": "第一章", "position": 0.1, "content": "正文"}]
    card = asyncio.run(extract.llm_story_card("书", arc, [], "女主"))
    assert card is not None
    assert card["payload"]["goal"].startswith("她")
    assert card["payload"]["outcome"].startswith("她")
    assert len(card["payload"]["steps"]) == 4


def test_story_review_accepts_unwrapped_card_and_llm_quality(monkeypatch):
    card = {
        "title": "退婚之后翻盘",
        "summary": "起因是她被当众退婚，最终她夺回铺子并逼退对手。",
        "quality": 40,
        "payload": {
            "goal": "查清账本",
            "outcome": "夺回铺子",
            "steps": _story_payload()["steps"],
            "lines": {"bright": "明线", "dark": "暗线"},
            "impact": {"characters": "x", "plot": "y", "world": "z"},
        },
    }

    async def fake_chat(messages, **kwargs):
        # A model may return the card directly despite the prompt asking for a wrapper.
        return json.dumps({"card": card, "quality": 91, "issues": []}, ensure_ascii=False)

    monkeypatch.setattr(llm, "chat", fake_chat)
    out = asyncio.run(extract.llm_story_review(card, "材料"))
    assert out is not None
    assert out["quality"] == 91


def test_story_review_rejects_with_empty_card(monkeypatch):
    card = {"title": "x", "summary": "y", "quality": 10, "payload": {"steps": [], "impact": {}, "lines": {}}}

    async def fake_chat(messages, **kwargs):
        return json.dumps({"verdict": "reject", "quality": 10, "issues": ["材料不足"], "card": {}}, ensure_ascii=False)

    monkeypatch.setattr(llm, "chat", fake_chat)
    assert asyncio.run(extract.llm_story_review(card, "材料")) is None


def test_story_quality_has_no_keyword_bonus():
    from app.extract import _story_quality

    base = {
        "title": "测试故事",
        "source": "llm",
        "payload": {
            "goal": "主角想拿回东西",
            "outcome": "主角夺回家产并与旧关系彻底切割，对手失势",
            "steps": _story_payload()["steps"],
            "lines": {"bright": "明线", "dark": "暗线"},
            "impact": {"characters": "x", "plot": "y", "world": "z"},
        },
    }
    a = {**base, "summary": "甲" * 80}
    b = {**base, "summary": "因为最终却" + "甲" * 75}
    assert _story_quality(a) == _story_quality(b)


def test_rule_extraction_logs_story_skip_and_api_exposes_logs():
    from fastapi.testclient import TestClient
    from app.main import app

    nid = _make_book()
    try:
        asyncio.run(extract.extract_novel(nid, use_llm=False))
        logs = extract.list_extract_logs(nid)
        assert logs
        assert any(l["stage"] == "story" for l in logs)
        assert any("大模型" in l["message"] or "story" in l["stage"] for l in logs)

        res = TestClient(app).get(f"/api/novels/{nid}/extract-logs")
        assert res.status_code == 200
        body = res.json()
        assert body["logs"] and body["logs"][0]["stage"]
    finally:
        _cleanup(nid)


def test_rebuild_story_cards_from_existing_tropes(monkeypatch):
    nid = _make_book()
    try:
        # Seed chapters and trope cards as an already-extracted book would have.
        with db.db() as conn:
            for i in range(4):
                ch_id = db.new_id("chap")
                conn.execute(
                    "INSERT INTO chapters(id,novel_id,idx,title,content,word_count) VALUES (?,?,?,?,?,?)",
                    (ch_id, nid, i, f"第{i + 1}章 风波{i + 1}", "她在宴席上被退婚。", 9),
                )
                conn.execute(
                    "INSERT INTO beats(id,novel_id,chapter_id,kind,type,title,summary,payload,tags,"
                    "intensity,quality,position,source,created_at)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (db.new_id("beat"), nid, ch_id, "trope", "face_slap", f"打脸{i}",
                     "她当众反击。", "{}", "[]", 4, 80, (i + 1) / 4, "llm", db.now()),
                )

        class FakeSettings:
            enabled = True
            model = "fake-model"

        monkeypatch.setattr(extract.llm, "resolve_llm", lambda: FakeSettings())

        async def fake_chat_role(role, messages, **kwargs):
            if role == "story":
                return json.dumps(_story_payload(), ensure_ascii=False)
            if role == "review":
                data = _story_payload()
                return json.dumps({"verdict": "pass", "quality": 88, "issues": [], "card": data}, ensure_ascii=False)
            return "{}"

        monkeypatch.setattr(extract.llm, "chat_role", fake_chat_role)

        result = asyncio.run(extract.rebuild_story_cards(nid, use_llm=True))
        assert result["stories"] >= 1
        assert result["llm_used"] is True
        with db.db() as conn:
            rows = conn.execute("SELECT * FROM beats WHERE novel_id=? AND kind='story'", (nid,)).fetchall()
        assert rows
        logs = extract.list_extract_logs(nid)
        assert any(l["stage"] == "story" and l["status"] in ("ok", "done") for l in logs)
    finally:
        _cleanup(nid)
