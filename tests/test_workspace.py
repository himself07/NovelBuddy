import uuid

from app import workspace


def _fresh() -> str:
    nid = "novel_ws_" + uuid.uuid4().hex[:8]
    workspace.ensure_workspace(nid)
    return nid


def test_seed_from_headings_roundtrips():
    nid = _fresh()
    try:
        workspace.ensure_workspace(nid, "第1章 甲\n正文甲\n\n第2章 乙\n正文乙")
        chapters = workspace.list_chapters(nid)
        assert [c["title"] for c in chapters] == ["第1章 甲", "第2章 乙"]
        assert workspace.read_all_chapters(nid) == "第1章 甲\n正文甲\n\n第2章 乙\n正文乙"
        tree = workspace.tree(nid)
        assert tree["章节"]
        assert tree["构思"] and tree["记忆"]
    finally:
        workspace.remove_workspace(nid)


def test_single_text_without_heading_roundtrips():
    nid = _fresh()
    try:
        workspace.ensure_workspace(nid, "只有一段正文。")
        assert workspace.read_all_chapters(nid) == "只有一段正文。"
        assert workspace.list_chapters(nid)[0]["title"] == "第1章 正文"
    finally:
        workspace.remove_workspace(nid)


def test_chapter_files_sort_naturally():
    nid = _fresh()
    try:
        for name in ("第10章 十", "第2章 二", "第1章 一"):
            workspace.create_file(nid, f"章节/{name}.md", name)
        titles = [c["title"] for c in workspace.list_chapters(nid)]
        assert titles == ["第1章 一", "第2章 二", "第10章 十"]
    finally:
        workspace.remove_workspace(nid)


def test_write_create_delete_and_conflict():
    nid = _fresh()
    try:
        workspace.ensure_workspace(nid, "第1章 甲\n正文")
        workspace.write_file(nid, "章节/第1章 甲.md", "第1章 甲\n正文改")
        assert workspace.read_file(nid, "章节/第1章 甲.md") == "第1章 甲\n正文改"

        try:
            workspace.write_file(nid, "章节/第1章 甲.md", "x", base="stale")
            raise AssertionError("conflict should have been raised")
        except workspace.ConflictError:
            pass

        workspace.create_file(nid, "记忆/新角色.md", "张三")
        assert "记忆/新角色.md" in workspace.snapshot(nid)
        workspace.delete_file(nid, "记忆/新角色.md")
        assert "记忆/新角色.md" not in workspace.snapshot(nid)
    finally:
        workspace.remove_workspace(nid)


def test_path_safety_rejects_escape_and_bad_folders():
    for bad in ("../x.md", "/abs/x.md", "章节/../../x.md", "其他/x.md", "章节"):
        try:
            workspace.safe_rel(bad)
            raise AssertionError(f"should reject {bad}")
        except ValueError:
            pass


def test_checkpoint_snapshot_and_restore():
    nid = _fresh()
    try:
        workspace.ensure_workspace(nid, "第1章 甲\n正文")
        raw = workspace.dump_checkpoint(nid)
        workspace.write_file(nid, "章节/第1章 甲.md", "第1章 甲\n新正文")
        workspace.write_file(nid, "记忆/伏笔记录.md", "伏笔A")
        assert workspace.load_checkpoint(nid, raw) is True
        assert "新正文" not in workspace.read_file(nid, "章节/第1章 甲.md")
        assert "伏笔A" not in workspace.read_file(nid, "记忆/伏笔记录.md")
    finally:
        workspace.remove_workspace(nid)


def test_legacy_checkpoint_is_not_json():
    nid = _fresh()
    try:
        assert workspace.load_checkpoint(nid, "纯文本旧存档") is False
    finally:
        workspace.remove_workspace(nid)


def test_joined_chapters_offsets_map_back():
    nid = _fresh()
    try:
        workspace.ensure_workspace(nid, "第1章 甲\n正文甲\n\n第2章 乙\n正文乙")
        text, offsets = workspace.joined_chapters(nid)
        assert [o[0] for o in offsets] == ["章节/第1章 甲.md", "章节/第2章 乙.md"]
        for path, start, end in offsets:
            assert text[start:end].strip()
    finally:
        workspace.remove_workspace(nid)
