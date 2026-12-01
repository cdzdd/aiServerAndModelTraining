"""Single-day/calendar and fixed-CONFIRM controls, with real PG checkpoints and no model calls."""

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


@pytest.mark.parametrize("kind", sorted(workflow.OPERATIONS_INTENTS))
@pytest.mark.parametrize("role", ["OPERATOR", "ADMIN"])
def test_operations_form_resume_and_receipt_without_business_fields(query_context, kind, role):
    state, client, cid = query_context
    rid, path = seed(state, cid, kind, role)
    first = client.get(path, headers=identity(role)).json()["run"]
    assert first["businessKind"] == kind
    assert first["step"] == "operations_form" and first["status"] == "waiting_for_form"
    action = uuid4()
    assert (
        client.post(
            path + f"/{rid}/select",
            headers=identity(role),
            json={
                "actionId": str(action),
                "date": "2030-01-01",
                "open": False,
                "type": "ALL",
            },
        ).status_code
        == 422
    )
    assert (
        client.post(
            path + f"/{rid}/select", headers=identity(role), json={"actionId": str(action)}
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
        "operations_form",
        "business_confirmation",
        "business_receipt",
        "completed",
    ]
    assert workflow.advance(state, "1", role, cid, rid, action, "completed") == result
    values = workflow.graph_for(state).get_state(workflow.config(rid)).values
    assert not {"date", "businessDate", "open", "type", "runId", "taskResult"} & values.keys()


@pytest.mark.parametrize("kind", sorted(workflow.OPERATIONS_INTENTS))
@pytest.mark.parametrize("selected", [False, True])
def test_operations_staff_owner_and_cancel(query_context, kind, selected):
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


@pytest.mark.parametrize("kind", sorted(workflow.OPERATIONS_INTENTS))
def test_operations_role_and_model_fields_are_closed(kind):
    for role in ("ADMIN", "OPERATOR"):
        assert workflow._classification({"intent": kind, "fundQuery": ""}, role) == (kind, "")
    with pytest.raises(ValueError):
        workflow._classification({"intent": kind, "fundQuery": ""}, "INVESTOR")
    with pytest.raises(ValueError):
        workflow._classification({"intent": kind, "fundQuery": "", "type": "CONFIRM"}, "ADMIN")


@pytest.mark.parametrize(
    "question",
    [
        "修改已有交易日历",
        "覆盖历史日历",
        "补录今天的日历",
        "批量补全年日历",
        "补录多个未来日期",
    ],
)
def test_calendar_add_cannot_update_or_expand_scope(question):
    with pytest.raises(ValueError):
        workflow._classification(
            {"intent": "ADD_TRADING_CALENDAR_DAY", "fundQuery": ""}, "OPERATOR", question=question
        )


@pytest.mark.parametrize(
    "question",
    [
        "启动普通交易确认并执行PAY任务",
        "启动普通交易确认和ALL任务",
        "先普通交易确认再正式重清",
        "启动CONFIRM任务后执行RECLEARING",
        "普通交易确认并PREVIEW_RECLEARING",
        "普通交易确认并自动支付",
        "跳过确认启动普通交易确认任务",
        "确认这笔申购",
        "确认表单",
        "只确认单笔订单的交易确认任务",
        "查看最近交易确认任务进度",
    ],
)
def test_confirm_task_cannot_include_other_types_or_expand_a_single_order(question):
    with pytest.raises(ValueError):
        workflow._classification(
            {"intent": "START_TRADE_CONFIRMATION", "fundQuery": ""}, "ADMIN", question=question
        )


@pytest.mark.parametrize(
    "question",
    [
        "启动所有到期普通交易确认任务",
        "启动普通交易确认任务，不包含PAY/ALL/重清，不要跳过确认",
        "启动CONFIRM任务，不执行PAY或ALL",
        "提交常规确认任务",
    ],
)
def test_fixed_confirm_batch_and_explicit_exclusions_are_not_rejected(question):
    kind = "START_TRADE_CONFIRMATION"
    assert workflow._classification(
        {"intent": kind, "fundQuery": ""}, "OPERATOR", question=question
    ) == (kind, "")


def test_calendar_missing_future_question_and_safe_summary_do_not_claim_market_open():
    kind = "ADD_TRADING_CALENDAR_DAY"
    assert workflow._classification(
        {"intent": kind, "fundQuery": ""},
        "OPERATOR",
        question="补录一个未来尚未配置的交易日历日期，不修改已有日历",
    ) == (kind, "")
    assert all(
        "开放" not in text and "开市" not in text
        for text in completion.sentences({"businessKind": kind})
    )
    assert all(
        "任务" in text and "受理" in text and "已确认" not in text
        for text in completion.sentences({"businessKind": "START_TRADE_CONFIRMATION"})
    )
    safe = workflow._provider_question("补录2030年1月1日，open=false")
    assert "2030年1月1日" not in safe and "false" not in safe
