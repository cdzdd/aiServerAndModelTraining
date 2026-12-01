"""Actual LangGraph interrupts, PostgreSQL checkpoints and service ownership, with no API spend."""

import asyncio
import time
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.modules.fund_assistant import workflow
from app.modules.fund_assistant.models import FundActionRun, FundGraphCheckpoint
from tests.fund_assistant.test_bridge import (  # noqa: F401
    PREFIX,
    bridge,  # noqa: F401
    create,
    headers,
    migrated_engine,
)


@pytest.fixture
def flow(bridge):  # noqa: F811
    app, client, factory, *_ = bridge
    app.state.settings.fund_action_graph_enabled = True

    async def classify(content):
        return {"intent": "ADD_FAVORITE", "fundQuery": "教学基金"}

    app.state.fund_action_classifier = classify
    cid = create(client)
    path = PREFIX + f"/conversations/{cid}/workflow"
    return app, client, factory, cid, path


def begin(client, path, request_id=None, content="把教学基金加入我的自选"):
    return client.post(
        path,
        headers=headers(),
        json={
            "content": content,
            "requestId": request_id or str(uuid4()),
        },
    )


def settled(client, path):
    for _ in range(200):
        response = client.get(path, headers=headers())
        assert response.status_code == 200, response.text
        result = response.json()
        if result["run"]["status"] not in {"queued", "running"}:
            return result
        time.sleep(0.02)
    pytest.fail("Workflow did not settle")


def test_graph_feature_flag_and_service_auth(flow):
    app, client, _, _, path = flow
    assert client.get(PREFIX + "/workflow/graph").status_code == 401
    graph = client.get(PREFIX + "/workflow/graph", headers=headers()).json()["graph"]
    assert {node["id"] for node in graph["nodes"]} == set(workflow.LABELS)
    assert {"source": "selection", "target": "confirmation"} in graph["edges"]
    assert client.get(path, headers=headers()).json()["run"] is None
    assert client.get(PREFIX + "/status", headers=headers()).json()["actionsEnabled"] is True
    app.state.settings.fund_action_graph_enabled = False
    assert client.get(path, headers=headers()).status_code == 404
    assert client.get(PREFIX + "/status", headers=headers()).json()["actionsEnabled"] is False


def test_real_graph_selection_confirmation_receipt_and_idempotency(flow):
    app, client, factory, _, path = flow
    rid, aid = str(uuid4()), str(uuid4())
    response = begin(client, path, rid)
    assert response.status_code == 202, response.text
    first = settled(client, path)["run"]
    assert first == {
        "id": rid,
        "step": "selection",
        "status": "waiting_for_selection",
        "suggestion": "教学基金",
        "requestText": "把教学基金加入我的自选",
        "createdAt": first["createdAt"],
        "visited": ["intent", "selection"],
    }
    assert begin(client, path, rid).json()["run"] == first
    assert begin(client, path, rid, "加入另一个基金").status_code == 409
    assert begin(client, path).status_code == 409
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(FundGraphCheckpoint)) > 1
        assert db.scalar(select(func.count()).select_from(FundActionRun)) == 1
    native = workflow.graph_for(app.state).get_state(workflow.config(rid))
    assert native.next == ("selection",)
    assert native.tasks[0].interrupts
    selection = client.post(path + f"/{rid}/select", headers=headers(), json={"actionId": aid})
    assert selection.status_code == 200, selection.text
    assert selection.json()["run"]["status"] == "waiting_for_confirmation"
    assert (
        client.post(path + f"/{rid}/select", headers=headers(), json={"actionId": aid}).json()
        == selection.json()
    )
    assert (
        client.post(
            path + f"/{rid}/finish",
            headers=headers(),
            json={
                "outcome": "completed",
                "actionId": str(uuid4()),
            },
        ).status_code
        == 409
    )
    result = client.post(
        path + f"/{rid}/finish",
        headers=headers(),
        json={
            "outcome": "completed",
            "actionId": aid,
        },
    )
    assert result.status_code == 200, result.text
    assert result.json()["run"]["step"] == "completed"
    assert workflow.graph_for(app.state).get_state(workflow.config(rid)).next == ()
    assert (
        client.post(
            path + f"/{rid}/finish",
            headers=headers(),
            json={
                "outcome": "completed",
                "actionId": aid,
            },
        ).json()
        == result.json()
    )


def test_cancel_before_selection_and_cross_subject_role_guards(flow):
    _, client, _, _, path = flow
    rid = begin(client, path).json()["run"]["id"]
    settled(client, path)
    assert client.get(path, headers=headers("2")).status_code == 404
    assert (
        client.post(
            path + f"/{rid}/select",
            headers=headers("2"),
            json={
                "actionId": str(uuid4()),
            },
        ).status_code
        == 404
    )
    admin = dict(headers(), **{"X-Fund-Role": "ADMIN"})
    assert client.get(path, headers=admin).status_code == 200
    assert (
        client.post(
            path + f"/{rid}/select",
            headers=admin,
            json={
                "actionId": str(uuid4()),
            },
        ).status_code
        == 403
    )
    result = client.post(path + f"/{rid}/finish", headers=headers(), json={"outcome": "cancelled"})
    assert result.status_code == 200, result.text
    assert result.json()["run"]["status"] == "cancelled"
    assert begin(client, path).status_code == 202


@pytest.mark.parametrize(
    "bad",
    [
        {"intent": "REDEEM", "fundQuery": "教学基金"},
        {"intent": "ADD_FAVORITE", "fundQuery": "教学基金", "userId": "2"},
        {"intent": "ADD_FAVORITE", "fundQuery": "https://evil.example"},
    ],
)
def test_unsupported_or_malformed_model_output_never_reaches_selection(flow, bad):
    app, client, _, _, path = flow

    async def classify(content):
        return bad

    app.state.fund_action_classifier = classify
    assert begin(client, path).status_code == 202
    assert settled(client, path)["run"]["status"] == "failed"


def test_provider_failure_and_private_input_are_safe(flow):
    app, client, _, _, path = flow

    async def classify(content):
        raise TimeoutError("provider-private-secret")

    app.state.fund_action_classifier = classify
    assert begin(client, path, content="密码是:PrivateSecret").status_code == 422
    assert begin(client, path).status_code == 202
    result = settled(client, path)
    assert result["run"]["status"] == "failed"
    assert "provider-private-secret" not in str(result)


def test_new_app_resumes_postgres_interrupt_without_model_replay(flow):
    from app.main import create_app

    app, client, factory, _, path = flow
    rid, aid = str(uuid4()), str(uuid4())
    assert begin(client, path, rid).status_code == 202
    settled(client, path)
    # Simulate a crash between the durable graph checkpoint and run-summary update.
    with factory.begin() as db:
        record = db.get(FundActionRun, UUID(rid))
        record.status, record.step = "running", "intent"
    # A different app and checkpointer instance reload the durable interrupt.
    replacement = create_app(app.state.settings)

    async def forbidden_model(content):
        pytest.fail("Resuming a checkpoint must not call the model")

    replacement.state.fund_action_classifier = forbidden_model
    with TestClient(replacement) as restored:
        current = restored.get(path, headers=headers())
        assert current.json()["run"]["status"] == "waiting_for_selection"
        chosen = restored.post(path + f"/{rid}/select", headers=headers(), json={"actionId": aid})
        assert chosen.status_code == 200, chosen.text
        done = restored.post(
            path + f"/{rid}/finish",
            headers=headers(),
            json={
                "outcome": "completed",
                "actionId": aid,
            },
        )
        assert done.status_code == 200, done.text
        assert done.json()["run"]["status"] == "completed"


def test_cancel_during_model_call_takes_real_cancellation_edge(flow):
    app, client, _, _, path = flow

    async def slow(content):
        await asyncio.sleep(30)
        pytest.fail("Cancelled classifier must not finish")

    app.state.fund_action_classifier = slow
    rid = begin(client, path).json()["run"]["id"]
    result = client.post(path + f"/{rid}/finish", headers=headers(), json={"outcome": "cancelled"})
    assert result.status_code == 200, result.text
    assert result.json()["run"]["status"] == "cancelled"
    native = workflow.graph_for(app.state).get_state(workflow.config(rid))
    assert native.next == ()
    assert native.values["step"] == "cancelled"


def test_accepted_workflows_have_durable_rate_budget(flow):
    app, client, _, _, path = flow
    app.state.settings.chat_requests_per_minute = 1
    rid = begin(client, path).json()["run"]["id"]
    settled(client, path)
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
    assert begin(client, path).status_code == 429
    assert begin(client, path, rid).status_code == 202
