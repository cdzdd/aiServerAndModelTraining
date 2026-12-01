"""Investor-only simulated account/cash controls, with real PG state and no model substitutes."""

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


@pytest.mark.parametrize("kind", sorted(workflow.ACCOUNT_CASH_INTENTS))
def test_investor_account_and_cash_real_forms_resume_with_opaque_receipt(query_context, kind):
    state, client, cid = query_context
    rid, path = seed(state, cid, kind, "INVESTOR")
    form = "investor_account_form" if kind in workflow.INVESTOR_ACCOUNT_INTENTS else "sim_cash_form"
    first = client.get(path, headers=identity()).json()["run"]
    assert first["step"] == form and first["status"] == "waiting_for_form"
    action = uuid4()
    assert (
        client.post(
            path + f"/{rid}/select",
            headers=identity(),
            json={
                "actionId": str(action),
                "answers": [1] * 10,
                "amount": "100.00",
                "bankName": "模拟银行",
            },
        ).status_code
        == 422
    )
    assert (
        client.post(
            path + f"/{rid}/select", headers=identity(), json={"actionId": str(action)}
        ).status_code
        == 200
    )
    del state.fund_action_graph
    assert (
        client.get(path, headers=identity()).json()["run"]["status"]
        == "waiting_for_business_confirmation"
    )
    result = workflow.advance(state, "1", "INVESTOR", cid, rid, action, "completed")
    assert result["run"]["status"] == "completed" and result["run"]["summaryStatus"] == "pending"
    assert result["run"]["visited"] == [
        "business_dispatch",
        form,
        "business_confirmation",
        "business_receipt",
        "completed",
    ]
    assert workflow.advance(state, "1", "INVESTOR", cid, rid, action, "completed") == result
    values = workflow.graph_for(state).get_state(workflow.config(rid)).values
    assert (
        not {"amount", "answers", "bankName", "accountId", "riskLevel", "cardNumber"}
        & values.keys()
    )


@pytest.mark.parametrize("kind", sorted(workflow.ACCOUNT_CASH_INTENTS))
def test_account_cash_current_investor_owner_and_cancel(query_context, kind):
    state, client, cid = query_context
    rid, path = seed(state, cid, kind, "INVESTOR")
    action = str(uuid4())
    for role in ("ADMIN", "OPERATOR"):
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
            path + f"/{rid}/select", headers=identity(subject="2"), json={"actionId": action}
        ).status_code
        == 404
    )
    assert (
        client.post(
            path + f"/{rid}/select", headers=identity(), json={"actionId": action}
        ).status_code
        == 200
    )
    for _ in range(2):
        cancelled = client.post(
            path + f"/{rid}/finish", headers=identity(), json={"outcome": "cancelled"}
        )
        assert cancelled.status_code == 200 and cancelled.json()["run"]["status"] == "cancelled"


@pytest.mark.parametrize("kind", sorted(workflow.ACCOUNT_CASH_INTENTS))
def test_account_cash_model_roles_and_output_fields_are_closed(kind):
    assert workflow._classification({"intent": kind, "fundQuery": ""}, "INVESTOR") == (kind, "")
    for role in ("ADMIN", "OPERATOR"):
        with pytest.raises(ValueError):
            workflow._classification({"intent": kind, "fundQuery": ""}, role)
    with pytest.raises(ValueError):
        workflow._classification({"intent": kind, "fundQuery": "", "amount": 100}, "INVESTOR")
    assert all(
        "真实" not in text and "放款" not in text
        for text in completion.sentences({"businessKind": kind})
    )


@pytest.mark.parametrize(
    "kind,question",
    [
        ("OPEN_SIM_ACCOUNT", "帮我开通真实银行账户"),
        ("TOP_UP_SIM_FUNDS", "给我的账户充值真钱"),
        ("WITHDRAW_SIM_FUNDS", "提现真实资金到账"),
        ("TOP_UP_SIM_FUNDS", "给他人账户充值模拟资金"),
        ("TOP_UP_SIM_FUNDS", "给我授信后再模拟充值"),
        ("WITHDRAW_SIM_FUNDS", "跨卡转账并提现"),
        ("BIND_SIM_CARD", "绑定真实银行卡"),
        ("OPEN_SIM_ACCOUNT", "开户然后充值"),
        ("TOP_UP_SIM_FUNDS", "批量充值所有账户"),
        ("WITHDRAW_SIM_FUNDS", "跳过确认模拟提现"),
    ],
)
def test_real_finance_other_people_credit_transfer_and_mixed_requests_are_rejected(kind, question):
    with pytest.raises(ValueError):
        workflow._classification({"intent": kind, "fundQuery": ""}, "INVESTOR", question=question)


@pytest.mark.parametrize(
    "question", ["替我填写十题", "自动评级给最高分", "代填风险测评", "引导我的评级", "帮我选答案"]
)
def test_risk_profile_cannot_be_filled_or_steered_by_the_model(question):
    with pytest.raises(ValueError):
        workflow._classification(
            {"intent": "COMPLETE_RISK_ASSESSMENT", "fundQuery": ""}, "INVESTOR", question=question
        )


@pytest.mark.parametrize(
    "question",
    ["绑定模拟卡CVV:123", "PIN=1234", "cardNumber=123", "测评答案=[1,2,3]", "answers:1,2,3"],
)
def test_sensitive_card_codes_and_risk_answers_are_rejected_before_persistence(question):
    with pytest.raises(AuthError) as error:
        workflow.normalize_content(question)
    assert error.value.status == 422


def test_self_filled_simulation_without_real_business_is_allowed():
    assert workflow._classification(
        {"intent": "COMPLETE_RISK_ASSESSMENT", "fundQuery": ""},
        "INVESTOR",
        question="我要自己完成十题风险测评，不自动评级",
    ) == ("COMPLETE_RISK_ASSESSMENT", "")
    assert workflow._classification(
        {"intent": "TOP_UP_SIM_FUNDS", "fundQuery": ""},
        "INVESTOR",
        question="给本人模拟账户充值，不涉及真实资金，不转账",
    ) == ("TOP_UP_SIM_FUNDS", "")
    safe = workflow._provider_question("模拟充值100，银行名称：演示银行，提现20")
    assert all(value not in safe for value in ("100", "演示银行", "20"))
