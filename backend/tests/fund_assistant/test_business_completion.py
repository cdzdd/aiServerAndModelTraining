"""Program-fact summary producers and old-run replay; no model invocation/substitution."""

# Imported pytest fixtures deliberately share parameter names.
# ruff: noqa: F811

from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.core.security import AuthError
from app.modules.fund_assistant import completion, workflow
from app.modules.fund_assistant.models import FundActionRun
from tests.fund_assistant.test_workflow_queries import (  # noqa: F401
    migrated_engine,
    query_context,
    seed,
)


@pytest.mark.parametrize("kind", sorted(completion.BUSINESS_SENTENCES))
def test_business_summary_only_persists_checkpoint_kind_and_old_run_replays_once(
    query_context, kind
):
    state, _, cid = query_context
    # This fixture chooses an admitted caller; family tests assert the exact role matrices.
    role = next(role for role, allowed in workflow.ROLE_INTENTS.items() if kind in allowed)
    rid, _ = seed(state, cid, kind, role)
    action = uuid4()
    workflow.advance(state, "1", role, cid, rid, action)
    result = workflow.advance(state, "1", role, cid, rid, action, "completed")
    assert result["run"]["summaryStatus"] == "pending"
    with state.session_factory.begin() as db:
        row = db.get(FundActionRun, rid)
        assert row.completion_receipt == {"businessKind": kind}
        assert row.summary_attempted is False
        # A completed legacy run had no program receipt or summary. Replay enriches it safely.
        row.completion_receipt, row.summary_status, row.summary = None, None, None
    result = workflow.advance(state, "1", role, cid, rid, action, "completed")
    assert result["run"]["summaryStatus"] == "pending"
    assert workflow.advance(state, "1", role, cid, rid, action, "completed") == result
    with state.session_factory.begin() as db:
        db.get(FundActionRun, rid).summary_attempted = True
    completion.recover(state)
    recovered = workflow.advance(state, "1", role, cid, rid, action, "completed")
    assert recovered["run"]["status"] == "completed"
    assert recovered["run"]["summaryStatus"] == "fallback"
    assert recovered["run"]["summary"] == completion.BUSINESS_SENTENCES[kind][0]
    with state.session_factory() as db:
        row = db.get(FundActionRun, rid)
        assert row.summary_attempted is True
        assert row.completion_receipt == {"businessKind": kind}


def test_business_phrases_match_only_confirmed_scope_and_export_acceptance():
    assert set(completion.BUSINESS_SENTENCES) == workflow.BUSINESS_INTENTS
    for kind in workflow.EXPORT_INTENTS:
        assert all(
            "任务" in text and "受理" in text
            for text in completion.sentences({"businessKind": kind})
        )
        assert all(
            "已生成" not in text and "可下载" not in text and "完成" not in text
            for text in completion.sentences({"businessKind": kind})
        )
    assert all(
        "受理" in text and "到账" not in text
        for text in completion.sentences({"businessKind": "PURCHASE_FUND"})
    )


def test_favorite_summary_contract_stays_separate_and_cannot_change_receipt():
    row = SimpleNamespace(completion_receipt=None, summary=None, summary_status=None)
    facts = {"fundName": "教学基金", "fundCode": "000001", "alreadySaved": False}
    completion.accept(row, facts)
    assert row.completion_receipt == facts and row.summary_status == "pending"
    assert completion.sentences(row.completion_receipt)[0] == "已将教学基金（000001）加入自选。"
    with pytest.raises(AuthError):
        completion.accept(row, None, business_kind="PURCHASE_FUND")
