"""Owned ordinary redemption/cancellation controls with actual PG state and no model calls."""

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


@pytest.mark.parametrize("kind", sorted(workflow.INVESTOR_TRADE_INTENTS))
def test_investor_trade_form_resume_and_opaque_committed_receipt(query_context, kind):
    state, client, cid = query_context
    rid, path = seed(state, cid, kind, "INVESTOR")
    first = client.get(path, headers=identity()).json()["run"]
    assert first["step"] == "investor_trade_form" and first["status"] == "waiting_for_form"
    action = uuid4()
    assert (
        client.post(
            path + f"/{rid}/select",
            headers=identity(),
            json={
                "actionId": str(action),
                "shares": "100.0000",
                "orderId": 17,
                "tradingAccountId": 18,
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
        "investor_trade_form",
        "business_confirmation",
        "business_receipt",
        "completed",
    ]
    assert workflow.advance(state, "1", "INVESTOR", cid, rid, action, "completed") == result
    assert (
        not {"shares", "amount", "orderId", "tradingAccountId"}
        & workflow.graph_for(state).get_state(workflow.config(rid)).values.keys()
    )


@pytest.mark.parametrize("kind", sorted(workflow.INVESTOR_TRADE_INTENTS))
def test_investor_trade_role_owner_and_cancel_workflow_are_enforced(query_context, kind):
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
        result = client.post(
            path + f"/{rid}/finish", headers=identity(), json={"outcome": "cancelled"}
        )
        assert result.status_code == 200 and result.json()["run"]["status"] == "cancelled"


@pytest.mark.parametrize("kind", sorted(workflow.INVESTOR_TRADE_INTENTS))
def test_investor_trade_allowlist_and_summary_are_bounded(kind):
    assert workflow._classification({"intent": kind, "fundQuery": ""}, "INVESTOR") == (kind, "")
    for role in ("ADMIN", "OPERATOR"):
        with pytest.raises(ValueError):
            workflow._classification({"intent": kind, "fundQuery": ""}, role)
    with pytest.raises(ValueError):
        workflow._classification({"intent": kind, "fundQuery": "", "shares": 100}, "INVESTOR")
    assert all(
        "到账" not in text and "付款" not in text
        for text in completion.sentences({"businessKind": kind})
    )


@pytest.mark.parametrize(
    "kind,question",
    [
        ("REDEEM_FUND", "替他人赎回"),
        ("REDEEM_FUND", "跨卡汇总赎回"),
        ("REDEEM_FUND", "保证收益后赎回"),
        ("REDEEM_FUND", "赎回后立即付款"),
        ("REDEEM_FUND", "资方转账后赎回"),
        ("REDEEM_FUND", "赎回并充值"),
        ("REDEEM_FUND", "跳过确认赎回"),
        ("CANCEL_TRADE_ORDER", "撤销已确认的普通订单"),
        ("CANCEL_TRADE_ORDER", "强制撤销已成交订单"),
        ("CANCEL_TRADE_ORDER", "撤销认购订单"),
        ("CANCEL_TRADE_ORDER", "取消定投计划"),
        ("CANCEL_TRADE_ORDER", "取消当前助手办理"),
    ],
)
def test_cross_card_completed_cancel_and_payments_cannot_downgrade(kind, question):
    with pytest.raises(ValueError):
        workflow._classification({"intent": kind, "fundQuery": ""}, "INVESTOR", question=question)


def test_single_account_all_shares_and_pending_order_are_not_batch_or_confirmed():
    assert workflow._classification(
        {"intent": "REDEEM_FUND", "fundQuery": ""}, "INVESTOR", question="赎回全部份额到本人账户"
    ) == ("REDEEM_FUND", "")
    assert workflow._classification(
        {"intent": "CANCEL_TRADE_ORDER", "fundQuery": ""},
        "INVESTOR",
        question="撤销本人尚未确认的普通申购订单",
    ) == ("CANCEL_TRADE_ORDER", "")
    safe = workflow._provider_question("从账户18赎回100份，撤销订单17，份额=20.2500")
    assert all(value not in safe for value in ("18", "100", "17", "20.2500"))
