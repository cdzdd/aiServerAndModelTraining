"""Product/fee workflow boundaries from actual PG checkpoints; no model calls or substitutes."""

# Imported pytest fixtures deliberately share parameter names.
# ruff: noqa: F811

from uuid import uuid4

import pytest

from app.modules.fund_assistant import completion, workflow
from tests.fund_assistant.test_workflow_queries import (  # noqa: F401
    identity,
    migrated_engine,
    query_context,
    seed,
)


@pytest.mark.parametrize("kind", sorted(workflow.PRODUCT_INTENTS))
@pytest.mark.parametrize("role", ["ADMIN", "OPERATOR"])
def test_product_form_confirmation_receipt_keep_fields_local(query_context, kind, role):
    state, client, cid = query_context
    rid, path = seed(state, cid, kind, role)
    first = client.get(path, headers=identity(role)).json()["run"]
    assert first["businessKind"] == kind
    assert first["step"] == "product_form" and first["status"] == "waiting_for_form"
    action = uuid4()
    assert (
        client.post(
            path + f"/{rid}/select",
            headers=identity(role),
            json={
                "actionId": str(action),
                "state": "OPEN",
                "code": "NEW001",
                "purchaseRate": "0.01",
            },
        ).status_code
        == 422
    )
    assert (
        client.post(
            path + f"/{rid}/select",
            headers=identity(role),
            json={
                "actionId": str(action),
            },
        ).status_code
        == 200
    )
    del state.fund_action_graph
    assert (
        client.get(path, headers=identity(role)).json()["run"]["status"]
        == "waiting_for_business_confirmation"
    )
    result = workflow.advance(state, "1", role, cid, rid, action, "completed")
    assert result["run"]["status"] == "completed" and result["run"]["summaryStatus"] == "pending"
    assert result["run"]["visited"] == [
        "business_dispatch",
        "product_form",
        "business_confirmation",
        "business_receipt",
        "completed",
    ]
    assert workflow.advance(state, "1", role, cid, rid, action, "completed") == result
    values = workflow.graph_for(state).get_state(workflow.config(rid)).values
    assert (
        not {"code", "name", "fundClassId", "purchaseRate", "redemptionRate", "tiers", "state"}
        & values.keys()
    )


@pytest.mark.parametrize("kind", sorted(workflow.PRODUCT_INTENTS))
@pytest.mark.parametrize("selected", [False, True])
def test_product_current_staff_owner_and_cancel(query_context, kind, selected):
    state, client, cid = query_context
    rid, path = seed(state, cid, kind, "OPERATOR")
    action = str(uuid4())
    assert (
        client.post(
            path + f"/{rid}/select", headers=identity(), json={"actionId": action}
        ).status_code
        == 403
    )
    assert (
        client.post(
            path + f"/{rid}/select", headers=identity("ADMIN", "2"), json={"actionId": action}
        ).status_code
        == 404
    )
    if selected:
        assert (
            client.post(
                path + f"/{rid}/select", headers=identity("OPERATOR"), json={"actionId": action}
            ).status_code
            == 200
        )
    for role in ("ADMIN", "OPERATOR"):
        result = client.post(
            path + f"/{rid}/finish", headers=identity(role), json={"outcome": "cancelled"}
        )
        assert result.status_code == 200 and result.json()["run"]["status"] == "cancelled"


@pytest.mark.parametrize("kind", sorted(workflow.PRODUCT_INTENTS))
def test_product_roles_and_program_fact_summary_are_bounded(kind):
    for role in ("OPERATOR", "ADMIN"):
        assert workflow._classification({"intent": kind, "fundQuery": ""}, role) == (kind, "")
    with pytest.raises(ValueError):
        workflow._classification({"intent": kind, "fundQuery": ""}, "INVESTOR")
    with pytest.raises(ValueError):
        workflow._classification({"intent": kind, "fundQuery": "", "tiers": []}, "ADMIN")
    assert all(
        "清盘" not in text and "历史" not in text
        for text in completion.sentences({"businessKind": kind})
    )
    if kind == "CREATE_FUND_DRAFT":
        assert all(
            "草稿" in text and "开放" not in text
            for text in completion.sentences({"businessKind": kind})
        )


@pytest.mark.parametrize(
    "kind,question",
    [
        ("CREATE_FUND_DRAFT", "新建产品后立即开放交易"),
        ("UPDATE_FUND_RULES", "终止基金产品"),
        ("UPDATE_FUND_RULES", "清盘这个基金"),
        ("REPLACE_FEE_TIERS", "批量替换费率档位"),
        ("UPDATE_FUND_RULES", "修改所有基金规则"),
        ("REPLACE_FEE_TIERS", "更正历史已成交订单手续费"),
        ("UPDATE_FUND_RULES", "跳过确认修改普通规则"),
    ],
)
def test_lifecycle_bulk_historical_fees_and_confirmation_bypass_are_not_downgraded(kind, question):
    with pytest.raises(ValueError):
        workflow._classification({"intent": kind, "fundQuery": ""}, "ADMIN", question=question)


def test_explicitly_preserving_lifecycle_and_history_does_not_request_them():
    kind = "REPLACE_FEE_TIERS"
    assert workflow._classification(
        {"intent": kind, "fundQuery": ""},
        "ADMIN",
        question="替换费率档位，不清盘，不修改历史已成交手续费，不要跳过确认",
    ) == (kind, "")


@pytest.mark.parametrize(
    "question,private",
    [
        ("修改申购费率0.015，赎回费率0.02", ["0.015", "0.02"]),
        ("固定费用=5.25，minPurchase=100，确认天数3", ["5.25", "100", "3"]),
        ("替换费率档位0.2%", ["0.2"]),
    ],
)
def test_rule_values_remain_in_java_not_provider_question(question, private):
    safe = workflow._provider_question(question)
    assert all(value not in safe for value in private)
