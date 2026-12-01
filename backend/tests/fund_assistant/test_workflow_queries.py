"""Query-node and permission tests seeded from durable checkpoints; no model is invoked."""

from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy.orm import sessionmaker

from app.core.errors import error_response
from app.core.security import AuthError
from app.modules.fund_assistant import service, workflow
from app.modules.fund_assistant.knowledge_contract import KB_DESCRIPTION, KB_NAME
from app.modules.fund_assistant.models import FundActionRun
from app.modules.fund_assistant.router import router
from app.modules.knowledge.models import KnowledgeBase
from tests.conftest import migrated_engine as migrate_test_schema

KEY = "unit-query-service-identity-not-a-model-credential"


@pytest.fixture
def migrated_engine(database_url):
    yield from migrate_test_schema.__wrapped__(database_url)


def identity(role="INVESTOR", subject="1"):
    return {"Authorization": "Bearer " + KEY, "X-Fund-User-Id": subject, "X-Fund-Role": role}


@pytest.fixture
def query_context(migrated_engine):
    factory = sessionmaker(migrated_engine, expire_on_commit=False)
    with factory.begin() as db:
        kb = KnowledgeBase(name=KB_NAME, description=KB_DESCRIPTION, visibility="restricted")
        db.add(kb)
        db.flush()
        cid = UUID(service.create_conversation(db, "1", kb.id, "查询节点测试", str(uuid4()))["id"])
        kb_id = kb.id
    state = SimpleNamespace(
        session_factory=factory,
        settings=SimpleNamespace(
            fund_action_graph_enabled=True,
            fund_assistant_kb_id=kb_id,
            fund_assistant_service_key=SecretStr(KEY),
        ),
    )
    app = FastAPI()
    app.state = state
    app.include_router(router)

    @app.exception_handler(AuthError)
    async def auth_error(request, error):
        request.state.request_id = "query-node-test"
        return error_response(request, error.status, error.code, error.message)

    with TestClient(app) as client:
        yield state, client, cid


def seed(state, cid, kind, role):
    rid = uuid4()
    with state.session_factory.begin() as db:
        db.add(
            FundActionRun(
                id=rid,
                conversation_id=cid,
                fingerprint="a" * 64,
                request_text="读取业务信息",
                status="running",
                step="intent",
            )
        )
    # This tests resume after a classified checkpoint, not a synthetic model response.
    graph = workflow.graph_for(state)
    graph.update_state(workflow.config(rid), {"intent": kind, "role": role}, as_node="intent")
    graph.invoke(None, workflow.config(rid))
    with state.session_factory.begin() as db:
        row = db.get(FundActionRun, rid)
        current = workflow._run_view(state, row)
        row.status, row.step = current["status"], current["step"]
    return rid, f"/internal/fund-assistant/conversations/{cid}/workflow"


@pytest.mark.parametrize(
    "role,kind",
    [
        ("INVESTOR", "LIST_MY_ORDERS"),
        ("OPERATOR", "LIST_CLEARING_RUNS"),
        ("ADMIN", "LIST_CLEARING_RUNS"),
        ("OPERATOR", "RECONCILIATION_SUMMARY"),
        ("ADMIN", "RECONCILIATION_SUMMARY"),
    ],
)
def test_real_query_interrupt_completes_idempotently_without_payload_or_summary(
    query_context, role, kind
):
    state, client, cid = query_context
    rid, path = seed(state, cid, kind, role)
    before = client.get(path, headers=identity(role)).json()["run"]
    assert before["step"] == "query"
    assert before["status"] == "waiting_for_query"
    assert before["queryKind"] == kind
    assert workflow.graph_for(state).get_state(workflow.config(rid)).tasks[0].interrupts
    response = client.post(path + f"/{rid}/query-complete", headers=identity(role))
    assert response.status_code == 200, response.text
    assert response.json()["run"]["status"] == "completed"
    assert response.json()["run"]["queryKind"] == kind
    assert "summaryStatus" not in response.json()["run"]
    assert (
        client.post(path + f"/{rid}/query-complete", headers=identity(role), json={}).json()
        == response.json()
    )
    with state.session_factory() as db:
        assert db.get(FundActionRun, rid).summary_status is None


def test_query_kind_survives_new_graph_and_role_owner_payload_guards(query_context):
    state, client, cid = query_context
    rid, path = seed(state, cid, "LIST_MY_ORDERS", "INVESTOR")
    del state.fund_action_graph
    assert client.get(path, headers=identity()).json()["run"]["queryKind"] == "LIST_MY_ORDERS"
    assert (
        client.post(path + f"/{rid}/query-complete", headers=identity("ADMIN")).status_code == 403
    )
    assert (
        client.post(path + f"/{rid}/query-complete", headers=identity(subject="2")).status_code
        == 404
    )
    assert (
        client.post(
            path + f"/{rid}/query-complete", headers=identity(), json={"orders": []}
        ).status_code
        == 422
    )
    assert (
        client.post(
            path + f"/{rid}/finish", headers=identity(), json={"outcome": "completed"}
        ).status_code
        == 409
    )
    assert (
        client.post(path + f"/{rid}/query-complete", headers=identity(), json={}).status_code == 200
    )


def test_owned_read_cancel_is_three_role_idempotent_and_cannot_be_completed_later(query_context):
    state, client, cid = query_context
    rid, path = seed(state, cid, "LIST_CLEARING_RUNS", "ADMIN")
    endpoint = path + f"/{rid}/finish"
    for role in ("ADMIN", "OPERATOR", "INVESTOR"):
        response = client.post(endpoint, headers=identity(role), json={"outcome": "cancelled"})
        assert response.status_code == 200, response.text
        assert response.json()["run"]["status"] == "cancelled"
    assert (
        client.post(path + f"/{rid}/query-complete", headers=identity("ADMIN")).status_code == 409
    )


def test_queued_admin_cancel_and_favorite_investor_boundary(query_context):
    state, client, cid = query_context
    rid = uuid4()
    with state.session_factory.begin() as db:
        db.add(
            FundActionRun(
                id=rid, conversation_id=cid, fingerprint="b" * 64, status="queued", step="intent"
            )
        )
    path = f"/internal/fund-assistant/conversations/{cid}/workflow"
    for _ in range(2):
        response = client.post(
            path + f"/{rid}/finish", headers=identity("ADMIN"), json={"outcome": "cancelled"}
        )
        assert response.status_code == 200, response.text
    favorite, _ = seed(state, cid, "ADD_FAVORITE", "INVESTOR")
    assert (
        client.post(
            path + f"/{favorite}/select", headers=identity("ADMIN"), json={"actionId": str(uuid4())}
        ).status_code
        == 403
    )
    assert client.post(path + f"/{favorite}/query-complete", headers=identity()).status_code == 409


@pytest.mark.parametrize(
    "role,kind",
    [
        ("INVESTOR", "LIST_CLEARING_RUNS"),
        ("INVESTOR", "RECONCILIATION_SUMMARY"),
        ("OPERATOR", "ADD_FAVORITE"),
        ("ADMIN", "ADD_FAVORITE"),
        ("ADMIN", "LIST_MY_ORDERS"),
    ],
)
def test_model_cannot_expand_role_allowlist(role, kind):
    with pytest.raises(ValueError):
        workflow._classification({"intent": kind, "fundQuery": ""}, role)


@pytest.mark.parametrize("kind", sorted(workflow.READ_INTENTS))
def test_read_intent_cannot_carry_query_parameters(kind):
    role = "INVESTOR" if kind == "LIST_MY_ORDERS" else "ADMIN"
    assert workflow._classification({"intent": kind, "fundQuery": ""}, role) == (kind, "")
    with pytest.raises(ValueError):
        workflow._classification({"intent": kind, "fundQuery": "other-user"}, role)


@pytest.mark.parametrize("role", ["INVESTOR", "OPERATOR", "ADMIN"])
def test_admin_audit_intent_and_query_callback_are_admin_only(role):
    value = {"intent": "ADMIN_AUDIT_SUMMARY", "fundQuery": ""}
    if role == "ADMIN":
        assert workflow._classification(value, role) == ("ADMIN_AUDIT_SUMMARY", "")
        workflow.require_query_role(role, "ADMIN_AUDIT_SUMMARY")
        assert workflow._route_intent({"intent": "ADMIN_AUDIT_SUMMARY"}) == "query"
    else:
        with pytest.raises(ValueError):
            workflow._classification(value, role)
        with pytest.raises(AuthError) as error:
            workflow.require_query_role(role, "ADMIN_AUDIT_SUMMARY")
        assert error.value.status == 403
