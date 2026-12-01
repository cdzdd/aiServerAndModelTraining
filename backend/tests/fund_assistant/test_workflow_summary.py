"""Receipt facts, async summaries and durable transcript; no provider requests."""

# Reused module fixtures intentionally share their names with pytest parameters.
# ruff: noqa: F811

import asyncio
import json
import time
from datetime import timedelta
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.modules.fund_assistant import guidance
from app.modules.fund_assistant.models import FundActionRun
from tests.fund_assistant.test_bridge import headers
from tests.fund_assistant.test_workflow import (  # noqa: F401
    begin,
    bridge,
    flow,
    migrated_engine,
    settled,
)

FACTS = {"fundName": "教学成长基金", "fundCode": "000001", "alreadySaved": False}
TEXT = "已将教学成长基金（000001）加入自选。"


def complete(flow, receipt=FACTS):
    _, client, _, _, path = flow
    rid, aid = str(uuid4()), str(uuid4())
    begin(client, path, rid)
    settled(client, path)
    assert (
        client.post(
            path + f"/{rid}/select",
            headers=headers(),
            json={
                "actionId": aid,
            },
        ).status_code
        == 200
    )
    payload = {"actionId": aid, "outcome": "completed"}
    if receipt is not None:
        payload["receipt"] = receipt
    response = client.post(path + f"/{rid}/finish", headers=headers(), json=payload)
    return response, rid, payload


def summary_ready(client, path):
    for _ in range(100):
        response = client.get(path, headers=headers())
        assert response.status_code == 200, response.text
        if response.json()["run"].get("summaryStatus") in {"ready", "fallback"}:
            return response.json()
        time.sleep(0.02)
    raise AssertionError("Summary did not settle")


def test_success_receipt_summary_is_async_factual_and_called_once(flow):
    app, client, _, _, path = flow
    calls = []

    async def summarize(receipt):
        calls.append(receipt)
        await asyncio.sleep(0.2)
        return TEXT

    app.state.fund_action_summarizer = summarize
    response, rid, payload = complete(flow)
    assert response.status_code == 200, response.text
    assert response.json()["run"]["status"] == "completed"
    assert response.json()["run"]["summaryStatus"] == "pending"
    result = summary_ready(client, path)
    assert result["run"]["summary"] == TEXT
    assert result["run"]["summaryStatus"] == "ready"
    assert result["run"]["requestText"] == "把教学基金加入我的自选"
    assert result["run"]["createdAt"]
    assert result["history"] == [result["run"]]
    for _ in range(3):
        assert (
            client.post(path + f"/{rid}/finish", headers=headers(), json=payload).status_code == 200
        )
    assert calls == [FACTS]
    changed = dict(payload, receipt=dict(FACTS, fundCode="000002"))
    assert client.post(path + f"/{rid}/finish", headers=headers(), json=changed).status_code == 409


def test_invalid_summary_falls_back_without_changing_completed_result(flow):
    app, client, _, _, path = flow

    async def summarize(receipt):
        return "点击 https://evil.example 即可获利100元。"

    app.state.fund_action_summarizer = summarize
    response, _, _ = complete(flow)
    assert response.status_code == 200, response.text
    result = summary_ready(client, path)["run"]
    assert result["status"] == "completed"
    assert result["summaryStatus"] == "fallback"
    assert result["summary"] == TEXT


def test_old_caller_and_cancelled_receipt_remain_safe(flow):
    app, client, _, _, path = flow

    async def forbidden(receipt):
        raise AssertionError("No receipt must not call provider")

    app.state.fund_action_summarizer = forbidden
    response, _, _ = complete(flow, None)
    assert response.status_code == 200, response.text
    assert response.json()["run"]["summaryStatus"] == "fallback"
    assert response.json()["run"]["summary"] == "添加自选已完成。"
    rid = begin(client, path).json()["run"]["id"]
    settled(client, path)
    assert (
        client.post(
            path + f"/{rid}/finish",
            headers=headers(),
            json={
                "outcome": "cancelled",
                "receipt": FACTS,
            },
        ).status_code
        == 422
    )
    assert (
        client.post(
            path + f"/{rid}/finish",
            headers=headers(),
            json={
                "outcome": "cancelled",
            },
        ).status_code
        == 200
    )


def test_pending_attempt_recovers_to_fallback_without_another_provider_call(flow):
    from app.main import create_app

    app, client, factory, _, path = flow
    response, rid, _ = complete(flow, None)
    assert response.status_code == 200
    with factory.begin() as db:
        row = db.get(FundActionRun, UUID(rid))
        row.completion_receipt = FACTS
        row.summary, row.summary_status, row.summary_attempted = None, "pending", True
    replacement = create_app(app.state.settings)

    async def forbidden(receipt):
        raise AssertionError("Recovery must not repeat a possibly billed request")

    replacement.state.fund_action_summarizer = forbidden
    with TestClient(replacement) as restored:
        result = restored.get(path, headers=headers()).json()["run"]
        assert result["status"] == "completed"
        assert result["summaryStatus"] == "fallback"
        assert result["summary"] == TEXT


def test_history_is_bounded_chronological_owned_and_includes_latest(flow):
    app, client, factory, cid, path = flow
    now = app.state.auth_clock()
    with factory.begin() as db:
        for index in range(23):
            db.add(
                FundActionRun(
                    id=uuid4(),
                    conversation_id=UUID(cid),
                    fingerprint="a" * 64,
                    request_text=f"请求{index}",
                    status="cancelled",
                    step="cancelled",
                    created_at=now + timedelta(seconds=index),
                )
            )
    result = client.get(path, headers=headers()).json()
    assert len(result["history"]) == 20
    assert [row["requestText"] for row in result["history"]] == [f"请求{x}" for x in range(3, 23)]
    assert result["run"] == result["history"][-1]
    assert client.get(path, headers=headers("2")).status_code == 404


def test_production_transport_only_receives_receipt_facts(flow, monkeypatch):
    app, client, _, _, path = flow
    app.state.settings.fund_guide_deepseek_key = SecretStr("test-only-no-network-provider-key")
    calls = []

    async def provider(key, prompt, *, system):
        calls.append(json.loads(prompt))
        return {"summary": TEXT}

    monkeypatch.setattr(guidance, "_classify", provider)
    response, _, _ = complete(flow)
    assert response.status_code == 200
    result = summary_ready(client, path)["run"]
    assert result["summaryStatus"] == "ready"
    assert calls == [FACTS]
    assert "test-only-no-network-provider-key" not in str(result)


def test_existing_favorite_and_provider_failure_use_truthful_fallback(flow):
    app, client, _, _, path = flow

    async def failed(receipt):
        raise TimeoutError("provider-private-details")

    app.state.fund_action_summarizer = failed
    response, _, _ = complete(flow, dict(FACTS, alreadySaved=True))
    assert response.status_code == 200
    result = summary_ready(client, path)["run"]
    assert result["summaryStatus"] == "fallback"
    assert result["summary"] == "教学成长基金（000001）已在自选中，本次未重复添加。"
    assert "provider-private-details" not in str(result)


def test_provider_unsafe_committed_labels_complete_without_call_or_raw_storage(flow):
    app, client, factory, _, path = flow
    calls = []

    async def forbidden(receipt):
        calls.append(receipt)
        raise AssertionError("Unsafe label must not go to provider")

    app.state.fund_action_summarizer = forbidden
    facts = dict(FACTS, fundName="https://untrusted.example", fundCode="FUND/2026:" + "x" * 20)
    assert len(facts["fundCode"]) == 30
    response, rid, payload = complete(flow, facts)
    assert response.status_code == 200, response.text
    assert response.json()["run"]["status"] == "completed"
    assert response.json()["run"]["summaryStatus"] == "fallback"
    assert response.json()["run"]["summary"] == "自选操作已完成。"
    assert client.post(path + f"/{rid}/finish", headers=headers(), json=payload).status_code == 200
    with factory() as db:
        assert "untrusted" not in json.dumps(db.get(FundActionRun, UUID(rid)).completion_receipt)
    assert calls == []


def test_028_forward_upgrade_preserves_existing_027_run(flow):
    from pathlib import Path

    from alembic import command
    from alembic.config import Config

    app, _, factory, _, _ = flow
    response, rid, _ = complete(flow, None)
    assert response.status_code == 200
    config = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
    with app.state.engine.begin() as connection:
        config.attributes["connection"] = connection
        command.downgrade(config, "027_fund_action_graph")
        command.upgrade(config, "head")
    with factory() as db:
        row = db.get(FundActionRun, UUID(rid))
        assert row.status == "completed"
        assert row.request_text == ""
        assert row.summary_status is None
        assert row.summary_attempted is False
