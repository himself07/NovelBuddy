from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_checkpoints_create_restore_and_safety_snapshot():
    nid = client.post("/api/novels", json={"title": "存档测试"}).json()["id"]
    try:
        client.put(f"/api/novels/{nid}", json={"content": "第一版正文"})
        cp = client.post(
            f"/api/novels/{nid}/checkpoints", json={"label": "第一版"}
        ).json()
        assert cp["word_count"] == 5

        client.put(f"/api/novels/{nid}", json={"content": "第二版正文"})
        restored = client.post(
            f"/api/novels/{nid}/checkpoints/{cp['id']}/restore"
        ).json()
        assert restored["content"] == "第一版正文"

        items = client.get(f"/api/novels/{nid}/checkpoints").json()
        labels = {c["label"] for c in items}
        assert "第一版" in labels
        assert "回滚前自动保存" in labels

        assert client.delete(f"/api/novels/{nid}/checkpoints/{cp['id']}").json()["ok"] is True
    finally:
        client.delete(f"/api/novels/{nid}")


def test_restore_missing_checkpoint_404():
    nid = client.post("/api/novels", json={"title": "空存档"}).json()["id"]
    try:
        res = client.post(f"/api/novels/{nid}/checkpoints/cp_missing/restore")
        assert res.status_code == 404
    finally:
        client.delete(f"/api/novels/{nid}")
