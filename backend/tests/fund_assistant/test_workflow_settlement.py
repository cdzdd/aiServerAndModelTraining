"""Admin settlement permissions and real PG graph controls, without model calls/substitutes."""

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


@pytest.mark.parametrize("kind", sorted(workflow.SETTLEMENT_INTENTS))
def test_settlement_admin_form_confirm_restore_and_opaque_receipt(query_context, kind):
    state, client, cid = query_context
    rid, path = seed(state, cid, kind, "ADMIN")
    first = client.get(path, headers=identity("ADMIN")).json()["run"]
    assert first["businessKind"] == kind
    assert first["step"] == "settlement_form" and first["status"] == "waiting_for_form"
    action = uuid4()
    assert (
        client.post(
            path + f"/{rid}/select",
            headers=identity("ADMIN"),
            json={
                "actionId": str(action),
                "cardId": 17,
                "holderName": "张三",
                "reason": "核验通过",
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
    assert (
        client.get(path, headers=identity("ADMIN")).json()["run"]["status"]
        == "waiting_for_business_confirmation"
    )
    result = workflow.advance(state, "1", "ADMIN", cid, rid, action, "completed")
    assert result["run"]["status"] == "completed"
    assert result["run"]["summaryStatus"] == "pending"
    assert result["run"]["visited"] == [
        "business_dispatch",
        "settlement_form",
        "business_confirmation",
        "business_receipt",
        "completed",
    ]
    assert workflow.advance(state, "1", "ADMIN", cid, rid, action, "completed") == result
    values = workflow.graph_for(state).get_state(workflow.config(rid)).values
    assert not {"cardId", "accountId", "holderName", "reason", "paymentId"} & values.keys()


@pytest.mark.parametrize("kind", sorted(workflow.SETTLEMENT_INTENTS))
@pytest.mark.parametrize("selected", [False, True])
def test_settlement_current_admin_owner_and_cancel_are_enforced(query_context, kind, selected):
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
        result = client.post(
            path + f"/{rid}/finish", headers=identity("ADMIN"), json={"outcome": "cancelled"}
        )
        assert result.status_code == 200 and result.json()["run"]["status"] == "cancelled"


@pytest.mark.parametrize("kind", sorted(workflow.SETTLEMENT_INTENTS))
def test_settlement_classifier_does_not_expand_role_or_parameters(kind):
    assert workflow._classification({"intent": kind, "fundQuery": ""}, "ADMIN") == (kind, "")
    for role in ("INVESTOR", "OPERATOR"):
        with pytest.raises(ValueError):
            workflow._classification({"intent": kind, "fundQuery": ""}, role)
    with pytest.raises(ValueError):
        workflow._classification({"intent": kind, "fundQuery": "", "cardId": 17}, "ADMIN")
    assert all(
        "到账" not in text and "付款" not in text
        for text in completion.sentences({"businessKind": kind})
    )


@pytest.mark.parametrize(
    "question",
    [
        "我要换卡",
        "发起换卡申请",
        "提交新的换卡申请并自动审批",
        "帮我换卡再核准",
        "帮我申请换卡并自动审批",
        "核准申请并跳过确认",
    ],
)
def test_new_requests_and_confirmation_bypass_are_not_approvals(question):
    with pytest.raises(ValueError):
        workflow._classification(
            {"intent": "APPROVE_CARD_CHANGE", "fundQuery": ""}, "ADMIN", question=question
        )


@pytest.mark.parametrize(
    "question",
    [
        "恢复卡收款后自动付款",
        "恢复银行卡并重试支付",
        "恢复收款让资金到账",
        "批量恢复受阻卡收款",
        "恢复所有卡的收款能力",
        "恢复卡收款并支付",
        "跳过确认恢复卡收款",
    ],
)
def test_payments_and_batch_requests_do_not_downgrade_to_receipt_restoration(question):
    with pytest.raises(ValueError):
        workflow._classification(
            {"intent": "RESTORE_CARD_RECEIPTS", "fundQuery": ""}, "ADMIN", question=question
        )


def test_existing_approval_and_capability_only_wording_remain_distinct():
    assert workflow._classification(
        {"intent": "APPROVE_CARD_CHANGE", "fundQuery": ""},
        "ADMIN",
        question="核准用户已提交的换卡申请",
    ) == ("APPROVE_CARD_CHANGE", "")
    for question in ("恢复银行卡收款，不自动付款", "恢复待付款卡的收款能力，不重试支付"):
        assert workflow._classification(
            {"intent": "RESTORE_CARD_RECEIPTS", "fundQuery": ""}, "ADMIN", question=question
        ) == ("RESTORE_CARD_RECEIPTS", "")


def test_settlement_identity_and_reason_values_stay_out_of_provider_question():
    safe = workflow._provider_question(
        "核准换卡申请ID17，cardId=88，账户19，姓名：张三，理由：人工同名核验通过"
    )
    assert all(value not in safe for value in ("17", "88", "19", "张三", "人工同名核验通过"))
