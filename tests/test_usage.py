from app import usage


def test_usage_snapshot_records_tokens_and_cost(monkeypatch):
    monkeypatch.setenv("NOVELBUDDY_PRICE_GLM_4_PLUS_IN", "10")
    monkeypatch.setenv("NOVELBUDDY_PRICE_GLM_4_PLUS_OUT", "30")

    with usage.track() as acc:
        usage.record("glm-4-plus", 1_000_000, 500_000, kind="chat")
        usage.record("embedding-3", 1_000_000, 0, kind="embedding")

    snap = usage.snapshot(acc)
    assert snap["totals"]["prompt_tokens"] == 2_000_000
    assert snap["totals"]["completion_tokens"] == 500_000
    assert snap["models"]["glm-4-plus"]["cost"] == 25.0
    assert snap["cost"]["currency"] == "CNY"
    assert snap["cost"]["priced"] is True
    assert snap["cost"]["total"] == 25.0


def test_usage_without_prices_still_records_tokens(monkeypatch):
    for key in (
        "NOVELBUDDY_PRICE_UNKNOWN_MODEL_IN",
        "NOVELBUDDY_PRICE_UNKNOWN_MODEL_OUT",
    ):
        monkeypatch.delenv(key, raising=False)
    with usage.track() as acc:
        usage.record("unknown-model", 1000, 200)
    snap = usage.snapshot(acc)
    assert snap["totals"]["prompt_tokens"] == 1000
    assert snap["cost"]["priced"] is False
    assert snap["cost"]["total"] == 0
