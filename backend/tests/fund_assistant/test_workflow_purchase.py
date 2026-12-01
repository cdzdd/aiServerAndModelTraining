"""Purchase-node tests resume actual PG checkpoints; no classifier/provider is invoked."""

# Imported pytest fixtures deliberately share the parameter names.
# ruff: noqa: F811

from uuid import UUID, uuid4

import pytest

from app.modules.fund_assistant import workflow
from app.modules.fund_assistant.models import FundActionRun
from tests.fund_assistant.test_workflow_queries import (  # noqa: F401
    identity,
    migrated_engine,
    query_context,
    seed,
)


def test_purchase_form_confirmation_and_committed_callback_use_real_nodes(query_context):
    state, client, cid = query_context
    rid, path = seed(state, cid, "PURCHASE_FUND", "INVESTOR")
    current = client.get(path, headers=identity()).json()["run"]
    assert current["businessKind"] == "PURCHASE_FUND"
    assert current["step"] == "purchase_form"
    assert current["status"] == "waiting_for_form"
    assert current["visited"] == ["business_dispatch", "purchase_form"]
    aid = str(uuid4())
    assert (
        client.post(
            path + f"/{rid}/finish",
            headers=identity(),
            json={
                "actionId": aid,
                "outcome": "completed",
            },
        ).status_code
        == 409
    )
    assert (
        client.post(
            path + f"/{rid}/select",
            headers=identity(),
            json={
                "actionId": aid,
                "amount": "100.00",
            },
        ).status_code
        == 422
    )
    selected = client.post(path + f"/{rid}/select", headers=identity(), json={"actionId": aid})
    assert selected.status_code == 200, selected.text
    assert selected.json()["run"]["step"] == "business_confirmation"
    assert selected.json()["run"]["status"] == "waiting_for_business_confirmation"
    with state.session_factory() as db:
        assert db.get(FundActionRun, rid).status == "waiting_for_business_confirmation"
    del state.fund_action_graph
    assert client.get(path, headers=identity()).json()["run"] == selected.json()["run"]
    assert (
        client.post(path + f"/{rid}/select", headers=identity(), json={"actionId": aid}).json()
        == selected.json()
    )
    assert (
        client.post(
            path + f"/{rid}/finish",
            headers=identity(),
            json={
                "actionId": str(uuid4()),
                "outcome": "completed",
            },
        ).status_code
        == 409
    )
    assert (
        client.post(
            path + f"/{rid}/finish",
            headers=identity(),
            json={
                "actionId": aid,
                "outcome": "completed",
                "receipt": {"fundName": "教学基金", "fundCode": "000001", "alreadySaved": False},
            },
        ).status_code
        == 422
    )
    # Test the durable callback producer directly; paid summary execution belongs to real E2E.
    finished = workflow.advance(state, "1", "INVESTOR", cid, rid, UUID(aid), "completed")
    assert finished["run"]["status"] == "completed"
    assert finished["run"]["businessKind"] == "PURCHASE_FUND"
    assert finished["run"]["visited"] == [
        "business_dispatch",
        "purchase_form",
        "business_confirmation",
        "business_receipt",
        "completed",
    ]
    assert finished["run"]["summaryStatus"] == "pending"
    assert workflow.advance(state, "1", "INVESTOR", cid, rid, UUID(aid), "completed") == finished
    native = workflow.graph_for(state).get_state(workflow.config(rid))
    assert native.next == ()
    assert not {"amount", "accountId", "tradingAccountId", "orderId"} & native.values.keys()


@pytest.mark.parametrize("selected", [False, True])
def test_purchase_cancel_before_and_after_form_and_actor_checks(query_context, selected):
    state, client, cid = query_context
    rid, path = seed(state, cid, "PURCHASE_FUND", "INVESTOR")
    aid = str(uuid4())
    assert (
        client.post(
            path + f"/{rid}/select", headers=identity("ADMIN"), json={"actionId": aid}
        ).status_code
        == 403
    )
    assert (
        client.post(
            path + f"/{rid}/finish", headers=identity("OPERATOR"), json={"outcome": "cancelled"}
        ).status_code
        == 403
    )
    assert (
        client.post(
            path + f"/{rid}/select", headers=identity(subject="2"), json={"actionId": aid}
        ).status_code
        == 404
    )
    assert client.post(path + f"/{rid}/query-complete", headers=identity()).status_code == 409
    if selected:
        assert (
            client.post(
                path + f"/{rid}/select", headers=identity(), json={"actionId": aid}
            ).status_code
            == 200
        )
    for _ in range(2):
        result = client.post(
            path + f"/{rid}/finish", headers=identity(), json={"outcome": "cancelled"}
        )
        assert result.status_code == 200, result.text
        assert result.json()["run"]["status"] == "cancelled"
    assert (
        client.post(
            path + f"/{rid}/finish",
            headers=identity(),
            json={
                "actionId": aid,
                "outcome": "completed",
            },
        ).status_code
        == 409
    )


def test_purchase_dispatch_and_classification_cannot_expand_actor_or_operation(query_context):
    state, client, cid = query_context
    rid, path = seed(state, cid, "PURCHASE_FUND", "ADMIN")
    assert client.get(path, headers=identity("ADMIN")).json()["run"]["status"] == "failed"
    assert workflow._classification({"intent": "PURCHASE_FUND", "fundQuery": ""}, "INVESTOR") == (
        "PURCHASE_FUND",
        "",
    )
    for role in ("ADMIN", "OPERATOR"):
        with pytest.raises(ValueError):
            workflow._classification({"intent": "PURCHASE_FUND", "fundQuery": ""}, role)
    for value in (
        {"intent": "PURCHASE_FUND", "fundQuery": "100元"},
        {"intent": "PURCHASE_FUND", "fundQuery": "", "accountId": "17"},
        {"intent": "REDEEM_FUND", "fundQuery": ""},
        {"intent": "TRANSFER_FUNDS", "fundQuery": ""},
    ):
        with pytest.raises(ValueError):
            workflow._classification(value, "INVESTOR")


@pytest.mark.parametrize(
    "question,private",
    [
        ("账户17申购500元晨光成长", ["17", "500"]),
        ("买入200 金额=20.50 accountId=18", ["200", "20.50", "18"]),
        ("用五百元申购晨光成长", ["五百元"]),
        ("申购基金，金额一千，账户19", ["一千", "19"]),
    ],
)
def test_provider_question_excludes_typed_amount_and_account_values(question, private):
    safe = workflow._provider_question(question)
    assert all(value not in safe for value in private)


def test_topology_lanes_keep_existing_ids_and_only_supported_business_nodes(query_context):
    state, _, _ = query_context
    topology = workflow.topology(state)
    nodes = {node["id"] for node in topology["nodes"]}
    assert {"intent", "selection", "confirmation", "receipt", "query", "completed"} <= nodes
    assert {
        "business_dispatch",
        "purchase_form",
        "business_confirmation",
        "business_receipt",
    } <= nodes
    assert {"source": "business_confirmation", "target": "business_receipt"} in topology["edges"]
    assert all(
        node["lane"] in {lane["id"] for lane in topology["lanes"]} for node in topology["nodes"]
    )
