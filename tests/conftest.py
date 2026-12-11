import os
import tempfile

# Must be set before app.config is imported anywhere.
os.environ["NOVELBUDDY_PROVIDER"] = "mock"
os.environ["NOVELBUDDY_DATA_DIR"] = tempfile.mkdtemp(prefix="novelbuddy-test-")
os.environ["NOVELBUDDY_DB"] = os.path.join(
    os.environ["NOVELBUDDY_DATA_DIR"], "test.sqlite3"
)
os.environ.pop("NOVELBUDDY_API_KEY", None)
os.environ.pop("NOVELBUDDY_BASE_URL", None)
os.environ.pop("NOVELBUDDY_MODEL", None)
os.environ["NOVELBUDDY_STREAM"] = "0"

import asyncio

import pytest

from app import db, seed


@pytest.fixture(scope="session", autouse=True)
def seeded_db():
    db.init_db()
    asyncio.run(seed.ensure_seed())
    yield


@pytest.fixture()
def kb_novel_id():
    with db.db() as conn:
        row = conn.execute(
            "SELECT id FROM novels WHERE kind='kb' ORDER BY created_at LIMIT 1"
        ).fetchone()
    assert row
    return row["id"]


@pytest.fixture()
def draft_novel_id():
    with db.db() as conn:
        row = conn.execute(
            "SELECT id FROM novels WHERE kind='draft' ORDER BY created_at LIMIT 1"
        ).fetchone()
    assert row
    return row["id"]
