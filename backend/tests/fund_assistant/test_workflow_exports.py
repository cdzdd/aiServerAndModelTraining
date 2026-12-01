"""Export controls resume real PG checkpoints, without files, business data or model calls."""

# Imported pytest fixtures deliberately share parameter names.
# ruff: noqa: F811

from uuid import UUID, uuid4

import pytest

from app.modules.fund_assistant import workflow
from tests.fund_assistant.test_workflow_queries import (  # noqa: F401
    identity,
    migrated_engine,
    query_context,
    seed,
)


@pytest.mark.parametrize("role", ["OPERATOR", "ADMIN"])
@pytest.mark.parametrize("kind", sorted(workflow.EXPORT_INTENTS))
def test_export_form_confirmation_receipt_are_persistent_and_opaque(query_context, role, kind):
    state, client, cid = query_context
    rid, path = seed(state, cid, kind, role)
    current = client.get(path, headers=identity(role)).json()["run"]
    assert current["businessKind"] == kind
    assert current["step"] == "export_form" and current["status"] == "waiting_for_form"
    assert current["visited"] == ["business_dispatch", "export_form"]
    aid = str(uuid4())
    callback = path + f"/{rid}/finish"
    assert (
        client.post(
            callback,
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
                "businessDate": "2026-12-01",
                "registrarId": 1,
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
            callback,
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
    assert result["run"]["businessKind"] == kind
    assert result["run"]["summaryStatus"] == "pending"
    assert result["run"]["visited"] == [
        "business_dispatch",
        "export_form",
        "business_confirmation",
        "business_receipt",
        "completed",
    ]
    assert workflow.advance(state, "1", role, cid, rid, UUID(aid), "completed") == result
    checkpoint = workflow.graph_for(state).get_state(workflow.config(rid))
    assert (
        not {"businessDate", "registrarId", "exportId", "filename", "files"}
        & checkpoint.values.keys()
    )


@pytest.mark.parametrize("kind", sorted(workflow.EXPORT_INTENTS))
@pytest.mark.parametrize("selected", [False, True])
def test_export_current_staff_owner_and_cancel_are_enforced(query_context, kind, selected):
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
    assert (
        client.post(path + f"/{rid}/query-complete", headers=identity("ADMIN")).status_code == 409
    )
    if selected:
        assert (
            client.post(
                path + f"/{rid}/select", headers=identity("OPERATOR"), json={"actionId": aid}
            ).status_code
            == 200
        )
    for role in ("ADMIN", "OPERATOR"):
        result = client.post(
            path + f"/{rid}/finish", headers=identity(role), json={"outcome": "cancelled"}
        )
        assert result.status_code == 200, result.text
        assert result.json()["run"]["status"] == "cancelled"
    assert (
        client.post(
            path + f"/{rid}/finish",
            headers=identity("ADMIN"),
            json={
                "actionId": aid,
                "outcome": "completed",
            },
        ).status_code
        == 409
    )


@pytest.mark.parametrize("kind", sorted(workflow.EXPORT_INTENTS))
def test_export_model_allowlist_and_empty_parameters_are_independent(kind):
    for role in ("OPERATOR", "ADMIN"):
        assert workflow._classification({"intent": kind, "fundQuery": ""}, role) == (kind, "")
    with pytest.raises(ValueError):
        workflow._classification({"intent": kind, "fundQuery": ""}, "INVESTOR")
    for value in (
        {"intent": kind, "fundQuery": "2026-12-01"},
        {"intent": kind, "fundQuery": "", "exportId": 12},
    ):
        with pytest.raises(ValueError):
            workflow._classification(value, "ADMIN")


@pytest.mark.parametrize(
    "question,private",
    [
        ("重导申请文件编号123", "123"),
        ("重新导出第42号申请文件", "42"),
        ("生成2026-12-01的申请文件", "2026-12-01"),
        ("重导申请文件ID=456", "456"),
        ("重新生成导出编号：789", "789"),
        ("生成2026年12月01日的申请文件", "2026年12月01日"),
        ("为TA17生成申请文件", "17"),
    ],
)
def test_export_ids_and_dates_are_removed_from_provider_question(question, private):
    assert private not in workflow._provider_question(question)
