"""Admin candidate/preview controls only, with real PG nodes and no model calls."""

# Imported pytest fixtures deliberately share parameter names.
# ruff: noqa: F811

from uuid import uuid4

import pytest

from app.core.security import AuthError
from app.modules.fund_assistant import completion, workflow
from tests.fund_assistant.test_workflow_queries import (  # noqa: F401
    identity,
    migrated_engine,
    query_context,
    seed,
)


@pytest.mark.parametrize("kind", sorted(workflow.RECLEARING_INTENTS))
def test_admin_candidate_preview_follow_real_confirmation_and_opaque_receipt(query_context, kind):
    state, client, cid = query_context
    rid, path = seed(state, cid, kind, "ADMIN")
    first = client.get(path, headers=identity("ADMIN")).json()["run"]
    assert first["businessKind"] == kind
    assert first["step"] == "reclearing_form" and first["status"] == "waiting_for_form"
    assert first["visited"] == ["business_dispatch", "reclearing_form"]
    action = uuid4()
    assert (
        client.post(
            path + f"/{rid}/select",
            headers=identity("ADMIN"),
            json={
                "actionId": str(action),
                "revisionSetId": 1,
                "reason": "行情录入错误",
            },
        ).status_code
        == 422
    )
    assert (
        client.post(
            path + f"/{rid}/finish",
            headers=identity("ADMIN"),
            json={
                "actionId": str(action),
                "outcome": "completed",
            },
        ).status_code
        == 409
    )
    assert (
        client.post(
            path + f"/{rid}/select",
            headers=identity("ADMIN"),
            json={
                "actionId": str(action),
            },
        ).status_code
        == 200
    )
    del state.fund_action_graph
    restored = client.get(path, headers=identity("ADMIN")).json()["run"]
    assert restored["status"] == "waiting_for_business_confirmation"
    with pytest.raises(AuthError) as wrong:
        workflow.advance(state, "1", "ADMIN", cid, rid, uuid4(), "completed")
    assert wrong.value.status == 409
    result = workflow.advance(state, "1", "ADMIN", cid, rid, action, "completed")
    assert result["run"]["status"] == "completed" and result["run"]["summaryStatus"] == "pending"
    assert result["run"]["visited"] == [
        "business_dispatch",
        "reclearing_form",
        "business_confirmation",
        "business_receipt",
        "completed",
    ]
    assert workflow.advance(state, "1", "ADMIN", cid, rid, action, "completed") == result
    values = workflow.graph_for(state).get_state(workflow.config(rid)).values
    assert (
        not {"revisionSetId", "previewId", "fundClassId", "reason", "nav", "scopeVersion"}
        & values.keys()
    )


@pytest.mark.parametrize("kind", sorted(workflow.RECLEARING_INTENTS))
@pytest.mark.parametrize("selected", [False, True])
def test_reclearing_admin_owner_and_cancel_current_authority(query_context, kind, selected):
    state, client, cid = query_context
    rid, path = seed(state, cid, kind, "ADMIN")
    action = str(uuid4())
    for role in ("INVESTOR", "OPERATOR"):
        assert (
            client.post(
                path + f"/{rid}/select", headers=identity(role), json={"actionId": action}
            ).status_code
            == 403
        )
        assert (
            client.post(
                path + f"/{rid}/finish", headers=identity(role), json={"outcome": "cancelled"}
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
                path + f"/{rid}/select", headers=identity("ADMIN"), json={"actionId": action}
            ).status_code
            == 200
        )
    for _ in range(2):
        cancelled = client.post(
            path + f"/{rid}/finish", headers=identity("ADMIN"), json={"outcome": "cancelled"}
        )
        assert cancelled.status_code == 200 and cancelled.json()["run"]["status"] == "cancelled"


@pytest.mark.parametrize("kind", sorted(workflow.RECLEARING_INTENTS))
@pytest.mark.parametrize(
    "question",
    [
        "执行正式重清",
        "提交重清",
        "先预演然后直接重清",
        "跳过确认生成预演",
        "无需二次确认保存候选并重清",
    ],
)
def test_execution_requests_never_downgrade_to_candidate_or_preview(kind, question):
    with pytest.raises(ValueError):
        workflow._classification({"intent": kind, "fundQuery": ""}, "ADMIN", question=question)


@pytest.mark.parametrize("kind", sorted(workflow.RECLEARING_INTENTS))
def test_reclearing_role_and_output_params_are_closed(kind):
    assert workflow._classification({"intent": kind, "fundQuery": ""}, "ADMIN") == (kind, "")
    for role in ("INVESTOR", "OPERATOR"):
        with pytest.raises(ValueError):
            workflow._classification({"intent": kind, "fundQuery": ""}, role)
    with pytest.raises(ValueError):
        workflow._classification({"intent": kind, "fundQuery": "", "revisionSetId": 1}, "ADMIN")
    for execution in ("EXECUTE_RECLEARING", "RECLEAR", "APPLY_NAV_REVISION"):
        with pytest.raises(ValueError):
            workflow._classification({"intent": execution, "fundQuery": ""}, "ADMIN")
    assert all(
        "已调整" not in text and "已执行" not in text
        for text in completion.sentences({"businessKind": kind})
    )


def test_reclearing_values_references_and_reason_are_removed_before_provider():
    question = "保存产品ID77候选净值1.250000，revisionSetId=88，修订原因：行情来源录入错误"
    safe = workflow._provider_question(question)
    assert all(value not in safe for value in ("77", "88", "1.250000", "行情来源录入错误"))


@pytest.mark.parametrize("kind", sorted(workflow.RECLEARING_INTENTS))
def test_explicitly_declining_execution_does_not_trigger_the_execution_veto(kind):
    assert workflow._classification(
        {"intent": kind, "fundQuery": ""},
        "ADMIN",
        question="只保存候选或生成预演，不执行正式重清，不要跳过确认",
    ) == (kind, "")
    with pytest.raises(ValueError):
        workflow._classification(
            {"intent": kind, "fundQuery": ""},
            "ADMIN",
            question="先不执行重清，但预演后直接执行正式重清",
        )
