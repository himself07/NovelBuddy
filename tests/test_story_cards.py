import asyncio
import json
from types import SimpleNamespace

from app import db, extract, llm


def _story_payload(**over):
    steps = [
        ("起", "当众退婚", "宴席上，退婚方带着族中长辈当众退婚，逼她交出铺子钥匙。满堂宾客看笑话，她攥紧袖口没哭，只盯着对方手里的退婚书。"),
        ("起", "收回铺子", "族中长辈趁势收走铺子钥匙，说女子不该抛头露面。她没争辩，转身离开宴席，心里第一次把账本和这场退婚连在一起。"),
        ("起", "夜查旧账", "夜里她翻出父亲留下的旧账本，发现印鉴与账册对不上，缺了整整三年的银两。她把账本藏进床板下，决定先查清谁在背后做局。"),
        ("承", "族会发难", "族会当日，长辈先发难，说她私藏铺子账册、败坏门风，要她当众认错交出钥匙。两位旁支长辈跟着附和，场面一边倒。"),
        ("承", "暗线递刀", "她故意示弱，引长辈说出账目早已核对无误。等在门外的老掌柜送来一盒旧印泥，暗线里提前找好的证人也进了族会院子。"),
        ("承", "对手威胁", "退婚方派人传话，只要她肯低头，可以给她一间小铺子养老。她当面把话顶回去，说今天要么拿回铺子，要么把事闹到衙门。"),
        ("转", "账本曝光", "族会正吵到最凶时，她拿出账本与印鉴，当众指出长辈挪用银两、伪造父亲签字。账页一页页翻过，满屋人脸色全变。"),
        ("转", "局势翻转", "旁观者开始倒戈，原本站在长辈那边的旁支主动要求查账。退婚方想撇清关系，被她用一纸往来信拦下，现场从审她变成审他们。"),
        ("合", "夺回铺子", "她拿回铺子钥匙，当众请人重新挂上牌匾；族中长辈被逐出族会，挪用的银两限期归还，退婚方灰头土脸离场。"),
        ("合", "关系切割", "她当着所有人的面把退婚书撕成两半，宣布与旧日关系彻底切割。老掌柜把新账册交到她手里，她正式接手铺子。"),
    ]
    card = {
        "title": "退婚之后翻盘",
        "goal": "她想查清母亲留下的账本去向，保住被族中长辈盯上的铺子，并让当众退婚的人付出代价。",
        "summary": (
            "她在宴席上被当众退婚，族中长辈趁机收走铺子钥匙，想把她挤出族产。她表面退让，夜里翻出父亲留下的旧账本，"
            "发现印鉴与账册对不上，意识到有人做局吞了她家三年的银两。族会当日，长辈先发难逼她认错，她故意示弱引对方"
            "说出账目无误，再在门外老掌柜和证人的接应下，当众拿出账本与印鉴，揭穿长辈挪用银两、伪造签字。"
            "局势瞬间翻转，旁支倒戈、退婚方急着撇清。她最终拿回铺子、把长辈逐出族会，并当众撕掉退婚书与旧日关系切割。"
        ),
        "steps": [
            {"phase": phase, "title": title, "description": desc, "substeps": []}
            for phase, title, desc in steps
        ],
        "outcome": "她夺回铺子并把长辈逐出族会，退婚方登门赔礼，她当众撕掉婚书与旧日关系彻底切割，代价是族中再无人替她说话。",
        "lines": {"bright": "她在台前硬撑并当众反击", "dark": "她提前藏好账本、找好老掌柜与证人"},
        "impact": {"characters": "她与退婚方彻底决裂", "plot": "主线身世伏笔浮出水面", "world": "族中权力格局洗牌"},
        "quotes": [
            {"chapter": "第1章 风波1", "text": "她在宴席上被当众退婚，族中长辈收走铺子钥匙。"},
            {"chapter": "第2章 风波2", "text": "她转身拿出账本，众人脸色惨白。"},
        ],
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
    assert len(card["payload"]["steps"]) >= 10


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


def test_story_card_requires_ten_points_and_keeps_verified_quotes(monkeypatch):
    arc = [
        {"id": "c1", "title": "第1章 风波1", "position": 0.1,
         "content": "她在宴席上被当众退婚，族中长辈收走铺子钥匙。她转身拿出账本，众人脸色惨白。"},
        {"id": "c2", "title": "第2章 风波2", "position": 0.4,
         "content": "族会当日她当众揭穿长辈，拿回铺子。"},
    ]

    async def fake_chat(messages, **kwargs):
        return json.dumps(_story_payload(), ensure_ascii=False)

    monkeypatch.setattr(llm, "chat", fake_chat)
    card = asyncio.run(extract.llm_story_card("书", arc, [], "女主"))
    assert card is not None
    assert len(card["payload"]["steps"]) == 10
    assert card["payload"]["quotes"]
    assert card["payload"]["quotes"][0]["chapter"] == "第1章 风波1"
    assert len(card["summary"]) >= 150

    async def fake_few(messages, **kwargs):
        data = _story_payload()
        data["steps"] = data["steps"][:4]
        return json.dumps(data, ensure_ascii=False)

    monkeypatch.setattr(llm, "chat", fake_few)
    assert asyncio.run(extract.llm_story_card("书", arc, [], "女主")) is None


def test_update_story_card_api_tool_and_validation():
    from fastapi.testclient import TestClient
    from app import retrieve, tools
    from app.main import app

    client = TestClient(app)
    nid = _make_book()
    try:
        data = _story_payload()
        with db.db() as conn:
            card = {
                "type": "story",
                "title": data["title"],
                "summary": data["summary"],
                "mechanism": "",
                "template": "",
                "excerpt": data["quotes"][0]["text"],
                "tags": data["tags"],
                "intensity": data["intensity"],
                "quality": 70.0,
                "position": 0.1,
                "source": "llm",
                "payload": {
                    "goal": data["goal"],
                    "outcome": data["outcome"],
                    "steps": data["steps"],
                    "lines": data["lines"],
                    "impact": data["impact"],
                    "quotes": data["quotes"],
                    "chapter_range": ["第1章 风波1", "第4章 风波4"],
                },
                "chapter_title": "第1章 风波1 — 第4章 风波4",
            }
            beat_id = extract._insert_card(conn, nid, None, card["chapter_title"], None, card, kind="story")

        detail = client.get(f"/api/beats/{beat_id}").json()
        assert detail["kind"] == "story"
        assert len(detail["payload"]["steps"]) == 10

        # Partial update preserves untouched fields and refreshes indexes.
        res = client.put(f"/api/beats/{beat_id}", json={
            "title": "改名后的退婚翻盘",
            "summary": data["summary"] + "（修订版）",
            "quotes": [{"chapter": "第2章 风波2", "text": "她转身拿出账本，众人脸色惨白。"}],
        })
        assert res.status_code == 200, res.text
        updated = res.json()
        assert updated["title"] == "改名后的退婚翻盘"
        assert "修订版" in updated["summary"]
        assert len(updated["payload"]["steps"]) == 10
        assert updated["payload"]["goal"] == data["goal"]
        assert updated["payload"]["quotes"][0]["chapter"] == "第2章 风波2"
        assert updated["quality"] > 0
        assert retrieve.get_beat(beat_id)["title"] == "改名后的退婚翻盘"

        # Fewer than 10 points is rejected.
        bad = client.put(f"/api/beats/{beat_id}", json={
            "steps": data["steps"][:3],
        })
        assert bad.status_code == 400
        assert "10" in bad.json()["detail"]

        # A non-story card is not editable through this endpoint.
        trope_id = db.new_id("beat")
        with db.db() as conn:
            conn.execute(
                "INSERT INTO beats(id,novel_id,kind,type,title,summary,created_at)"
                " VALUES (?,?,?,?,?,?,?)",
                (trope_id, nid, "trope", "face_slap", "桥段", "摘要", db.now()),
            )
        assert client.put(f"/api/beats/{trope_id}", json={"title": "x"}).status_code == 400
        assert client.put("/api/beats/missing", json={"title": "x"}).status_code == 404

        # Agent tool uses the same validation and persistence path.
        token = tools.set_context({})
        try:
            out = tools.update_story_card(beat_id, json.dumps({
                "title": "工具改名故事卡",
                "tags": ["退婚", "打脸"],
                "intensity": 5,
            }, ensure_ascii=False))
            assert "已更新故事卡" in out
            assert tools.update_story_card(beat_id, "不是 json").startswith("changes_json")
        finally:
            tools.reset_context(token)
        final = client.get(f"/api/beats/{beat_id}").json()
        assert final["title"] == "工具改名故事卡"
        assert final["intensity"] == 5
    finally:
        _cleanup(nid)


def test_match_story_cards_workflow_tool_and_prompts():
    from app import agent, retrieve, tools
    from app.config import SKILLS_DIR

    nid = _make_book()
    try:
        data = _story_payload()
        with db.db() as conn:
            card = {
                "type": "story", "title": data["title"], "summary": data["summary"],
                "mechanism": "", "template": "", "excerpt": data["quotes"][0]["text"],
                "tags": data["tags"], "intensity": data["intensity"], "quality": 82.0,
                "position": 0.1, "source": "llm",
                "payload": {
                    "goal": data["goal"], "outcome": data["outcome"],
                    "steps": data["steps"], "lines": data["lines"],
                    "impact": data["impact"], "quotes": data["quotes"],
                },
                "chapter_title": "第1章 风波1 — 第4章 风波4",
            }
            beat_id = extract._insert_card(conn, nid, None, card["chapter_title"], None, card, kind="story")

        token = tools.set_context({"kb_novel_ids": [nid], "last_refs": []})
        try:
            out = tools.match_story_cards("退婚翻盘")
            assert "故事卡命中" in out
            assert "故事卡改编" in out
            assert 'search_beats(kind="trope")' in out
            assert "退婚之后翻盘" in out
            assert tools.current_context()["last_refs"][0]["id"] == beat_id
            assert "query 不能为空" in tools.match_story_cards("", 2)
        finally:
            tools.reset_context(token)

        assert "match_story_cards" in agent.FAST_SYSTEM
        assert "match_story_cards" in agent.DEEP_SYSTEM
        assert "故事卡改编" in agent.FAST_SYSTEM
        assert "update_story_card" in agent.FAST_SYSTEM
        skill = (SKILLS_DIR / "故事卡改编" / "SKILL.md").read_text(encoding="utf-8")
        assert "先匹配故事卡" in skill and "至少 10 个剧情点" in skill
        writing = (SKILLS_DIR / "写作工程" / "SKILL.md").read_text(encoding="utf-8")
        assert "核心创作流程" in writing and "match_story_cards" in writing
        outline = (SKILLS_DIR / "大纲规划" / "SKILL.md").read_text(encoding="utf-8")
        assert "先故事卡，后桥段卡" in outline
        chapter = (SKILLS_DIR / "章节创作流程" / "SKILL.md").read_text(encoding="utf-8")
        assert "match_story_cards" in chapter
        names = {fn.__name__ for fn in tools.WRITING_TOOLS}
        assert {"match_story_cards", "update_story_card"} <= names
    finally:
        _cleanup(nid)
