"""Ordinary publication controls only; real PG nodes, no model invocation or substitutes."""

# Imported pytest fixtures deliberately share parameter names.
# ruff: noqa: F811

from uuid import UUID, uuid4

import pytest

from app.core.security import AuthError
from app.modules.fund_assistant import workflow
from tests.fund_assistant.test_workflow_queries import (  # noqa: F401
    identity,
    migrated_engine,
    query_context,
    seed,
)


@pytest.mark.parametrize("kind", sorted(workflow.MAINTENANCE_INTENTS))
@pytest.mark.parametrize("role", ["OPERATOR", "ADMIN"])
def test_ordinary_maintenance_uses_shared_form_and_opaque_committed_callback(
    query_context, kind, role
):
    state, client, cid = query_context
    rid, path = seed(state, cid, kind, role)
    first = client.get(path, headers=identity(role)).json()["run"]
    assert first["businessKind"] == kind
    assert first["step"] == "maintenance_form" and first["status"] == "waiting_for_form"
    assert first["visited"] == ["business_dispatch", "maintenance_form"]
    aid = str(uuid4())
    finish = path + f"/{rid}/finish"
    assert (
        client.post(
            finish,
            headers=identity(role),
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
            headers=identity(role),
            json={
                "actionId": aid,
                "fundClassId": 1,
                "date": "2026-12-01",
                "nav": "1.250000",
            },
        ).status_code
        == 422
    )
    chosen = client.post(path + f"/{rid}/select", headers=identity(role), json={"actionId": aid})
    assert chosen.status_code == 200, chosen.text
    assert chosen.json()["run"]["status"] == "waiting_for_business_confirmation"
    del state.fund_action_graph
    assert client.get(path, headers=identity(role)).json()["run"] == chosen.json()["run"]
    assert (
        client.post(
            finish,
            headers=identity(role),
            json={
                "actionId": str(uuid4()),
                "outcome": "completed",
            },
        ).status_code
        == 409
    )
    result = workflow.advance(state, "1", role, cid, rid, UUID(aid), "completed")
    assert result["run"]["status"] == "completed"
    assert result["run"]["visited"] == [
        "business_dispatch",
        "maintenance_form",
        "business_confirmation",
        "business_receipt",
        "completed",
    ]
    assert result["run"]["summaryStatus"] == "pending"
    assert workflow.advance(state, "1", role, cid, rid, UUID(aid), "completed") == result
    values = workflow.graph_for(state).get_state(workflow.config(rid)).values
    assert not {"fundClassId", "date", "nav", "incomePerTenThousand", "annualYield"} & values.keys()


@pytest.mark.parametrize("kind", sorted(workflow.MAINTENANCE_INTENTS))
@pytest.mark.parametrize("selected", [False, True])
def test_maintenance_owner_staff_and_cancel_remain_authoritative(query_context, kind, selected):
    state, client, cid = query_context
    rid, path = seed(state, cid, kind, "OPERATOR")
    aid = str(uuid4())
    assert (
        client.post(path + f"/{rid}/select", headers=identity(), json={"actionId": aid}).status_code
        == 403
    )
    assert (
        client.post(
            path + f"/{rid}/finish", headers=identity(), json={"outcome": "cancelled"}
        ).status_code
        == 403
    )
    assert (
        client.post(
            path + f"/{rid}/select", headers=identity("ADMIN", "2"), json={"actionId": aid}
        ).status_code
        == 404
    )
    if selected:
        assert (
            client.post(
                path + f"/{rid}/select", headers=identity("OPERATOR"), json={"actionId": aid}
            ).status_code
            == 200
        )
    for role in ("ADMIN", "OPERATOR"):
        response = client.post(
            path + f"/{rid}/finish", headers=identity(role), json={"outcome": "cancelled"}
        )
        assert response.status_code == 200, response.text
        assert response.json()["run"]["status"] == "cancelled"


@pytest.mark.parametrize("kind", sorted(workflow.MAINTENANCE_INTENTS))
def test_maintenance_role_and_parameters_cannot_be_expanded(kind):
    for role in ("ADMIN", "OPERATOR"):
        assert workflow._classification({"intent": kind, "fundQuery": ""}, role) == (kind, "")
    with pytest.raises(ValueError):
        workflow._classification({"intent": kind, "fundQuery": ""}, "INVESTOR")
    with pytest.raises(AuthError):
        workflow.require_business_role("INVESTOR", kind)
    with pytest.raises(ValueError):
        workflow._classification({"intent": kind, "fundQuery": "", "nav": "1.25"}, "ADMIN")
    for correction in ("REVISE_NAV", "RECLEAR", "CORRECT_MONEY_INCOME", "UPDATE_MONEY_INCOME"):
        with pytest.raises(ValueError):
            workflow._classification({"intent": correction, "fundQuery": ""}, "ADMIN")


@pytest.mark.parametrize(
    "question,private",
    [
        ("发布产品ID77的净值1.250000", ["77", "1.250000"]),
        ("登记万份收益=-0.12345678，七日年化2.35%", ["-0.12345678", "2.35"]),
        ("登记fundClassId=88的incomePerTenThousand=1e-4", ["88", "1e-4"]),
    ],
)
def test_maintenance_values_do_not_reach_provider_question(question, private):
    assert all(value not in workflow._provider_question(question) for value in private)
