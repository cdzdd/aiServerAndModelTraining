"""Investor benefits/SIP controls with real checkpoints and no model execution."""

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

KINDS = workflow.INVESTOR_BENEFITS_INTENTS | workflow.SIP_INTENTS


@pytest.mark.parametrize("kind", sorted(KINDS))
def test_benefits_and_sip_resume_real_form_without_business_data(query_context, kind):
    state, client, cid = query_context
    rid, path = seed(state, cid, kind, "INVESTOR")
    form = "sip_form" if kind in workflow.SIP_INTENTS else "investor_benefits_form"
    first = client.get(path, headers=identity()).json()["run"]
    assert first["businessKind"] == kind and first["step"] == form
    assert first["status"] == "waiting_for_form"
    action = uuid4()
    assert (
        client.post(
            path + f"/{rid}/select",
            headers=identity(),
            json={"actionId": str(action), "planId": 17, "amount": "100", "dividendMethod": "CASH"},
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
    assert client.get(path, headers=identity()).json()["run"]["status"] == (
        "waiting_for_business_confirmation"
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
    assert not {"planId", "amount", "dividendMethod", "fundClassId", "tradingAccountId"} & (
        workflow.graph_for(state).get_state(workflow.config(rid)).values.keys()
    )


@pytest.mark.parametrize("kind", sorted(KINDS))
def test_benefits_sip_require_investor_owner_and_allow_form_cancel(query_context, kind):
    state, client, cid = query_context
    rid, path = seed(state, cid, kind, "INVESTOR")
    for role in ("ADMIN", "OPERATOR"):
        assert (
            client.post(
                path + f"/{rid}/select", headers=identity(role), json={"actionId": str(uuid4())}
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
            path + f"/{rid}/finish", headers=identity(subject="2"), json={"outcome": "cancelled"}
        ).status_code
        == 404
    )
    for _ in range(2):
        response = client.post(
            path + f"/{rid}/finish", headers=identity(), json={"outcome": "cancelled"}
        )
        assert response.status_code == 200 and response.json()["run"]["status"] == "cancelled"


@pytest.mark.parametrize("kind", sorted(KINDS))
def test_benefits_sip_exact_investor_allowlist_and_summary(kind):
    assert workflow._classification({"intent": kind, "fundQuery": ""}, "INVESTOR") == (kind, "")
    for role in ("ADMIN", "OPERATOR"):
        with pytest.raises(ValueError):
            workflow._classification({"intent": kind, "fundQuery": ""}, role)
    with pytest.raises(ValueError):
        workflow._classification({"intent": kind, "fundQuery": "", "amount": 100}, "INVESTOR")
    assert all(
        not any(word in text for word in ("到账", "扣款", "付款", "收益保证", "分红已派发"))
        for text in completion.sentences({"businessKind": kind})
    )


@pytest.mark.parametrize(
    "kind,question",
    [
        ("SUBSCRIBE_FUND_OFFERING", "认购并确定募集结果"),
        ("SUBSCRIBE_FUND_OFFERING", "认购已经成立的基金"),
        ("SUBSCRIBE_FUND_OFFERING", "认购失败后退款"),
        ("CONVERT_FUND_HOLDING", "跨卡转换基金"),
        ("CONVERT_FUND_HOLDING", "转换后强行付款"),
        ("CONVERT_FUND_HOLDING", "替客户转换基金"),
        ("SET_DIVIDEND_PREFERENCE", "设置现金分红并派发分红"),
        ("SET_DIVIDEND_PREFERENCE", "创建分红事件"),
        ("CREATE_SIP_PLAN", "创建定投计划并立即扣款"),
        ("CREATE_SIP_PLAN", "创建定投计划并申购"),
        ("CREATE_SIP_PLAN", "创建本人定投和转换基金"),
        ("UPDATE_SIP_PLAN", "修改定投历史已扣款金额"),
        ("UPDATE_SIP_PLAN", "更新定投并运行SIP任务"),
        ("UPDATE_SIP_PLAN", "更新定投后启动定投扣款任务"),
        ("SET_SIP_STATUS", "恢复已经终止的定投计划"),
        ("SET_SIP_STATUS", "终止全部定投计划"),
        ("SET_SIP_STATUS", "暂停定投并执行PAY后台任务"),
        ("SET_SIP_STATUS", "不用确认终止本人定投"),
        ("SET_SIP_STATUS", "终止基金产品"),
    ],
)
def test_unsafe_mixed_or_distinct_intents_cannot_downgrade(kind, question):
    with pytest.raises(ValueError):
        workflow._classification({"intent": kind, "fundQuery": ""}, "INVESTOR", question=question)


@pytest.mark.parametrize(
    "kind,question",
    [
        ("SUBSCRIBE_FUND_OFFERING", "申请募集期基金认购"),
        ("CONVERT_FUND_HOLDING", "在本人同一账户申请基金转换"),
        ("CONVERT_FUND_HOLDING", "本人同一账户支持的跨TA基金转换"),
        ("SET_DIVIDEND_PREFERENCE", "把本人分红偏好改为现金，不执行分红"),
        ("SET_DIVIDEND_PREFERENCE", "保存本人红利再投资偏好"),
        ("CREATE_SIP_PLAN", "创建本人每月定投计划，未来按期自动扣款"),
        ("UPDATE_SIP_PLAN", "修改本人定投未来金额与期次"),
        ("SET_SIP_STATUS", "终止本人定投计划"),
        ("SET_SIP_STATUS", "暂停本人定投计划"),
        ("SET_SIP_STATUS", "恢复本人暂停的定投计划"),
    ],
)
def test_supported_intent_keeps_ordinary_future_sip_and_own_termination(kind, question):
    assert workflow._classification(
        {"intent": kind, "fundQuery": ""}, "INVESTOR", question=question
    ) == (kind, "")


def test_sip_numeric_form_values_are_removed_before_provider():
    safe = workflow._provider_question(
        "更新定投计划ID17，planId=18，每月12日，dayOfMonth=23，定投300元"
    )
    assert all(value not in safe for value in ("17", "18", "12", "23", "300"))
