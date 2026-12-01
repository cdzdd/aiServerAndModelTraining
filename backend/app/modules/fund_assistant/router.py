import asyncio
from typing import Annotated, Literal
from uuid import UUID

import anyio
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StrictBool, model_validator
from starlette.concurrency import run_in_threadpool

from app.modules.auth.schemas import clean_display_name
from app.modules.chat import service as chat
from app.modules.chat.schemas import Content
from app.modules.fund_assistant import completion, runner, service, workflow

router = APIRouter(prefix="/internal/fund-assistant", tags=["fund-assistant"])
Identity = Annotated[tuple[str, str, str], Depends(service.authenticate)]


class ConversationInput(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    title: Annotated[
        str, BeforeValidator(clean_display_name), Field(min_length=1, max_length=50)
    ] = "新会话"


class QuestionInput(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    content: Content
    requestId: UUID


@router.get("/status")
def status(request: Request, identity: Identity):
    with request.app.state.session_factory() as db:
        result = service.status(db, request.app.state)
        result["actionsEnabled"] = request.app.state.settings.fund_action_graph_enabled
        return result


@router.get("/conversations")
def conversations(request: Request, identity: Identity):
    with request.app.state.session_factory() as db:
        return service.list_conversations(
            db, identity[0], request.app.state.settings.fund_assistant_kb_id
        )


@router.post("/conversations", status_code=201)
def create(data: ConversationInput, request: Request, identity: Identity):
    with request.app.state.session_factory.begin() as db:
        return service.create_conversation(
            db,
            identity[0],
            request.app.state.settings.fund_assistant_kb_id,
            data.title,
            request.state.request_id,
        )


@router.get("/conversations/{conversation_id}")
def conversation(conversation_id: UUID, request: Request, identity: Identity):
    state = request.app.state
    subject, _, role = identity
    with state.session_factory() as db:
        return service.conversation_view(
            db,
            subject,
            state.settings.fund_assistant_kb_id,
            conversation_id,
            role,
            guide_enabled=state.settings.fund_guide_deepseek_key is not None,
        )


@router.post("/conversations/{conversation_id}/messages", status_code=202)
async def ask(conversation_id: UUID, data: QuestionInput, request: Request, identity: Identity):
    state = request.app.state
    subject, digest, role = identity
    kb_id = state.settings.fund_assistant_kb_id
    guide_enabled = state.settings.fund_guide_deepseek_key is not None

    def preflight():
        with state.session_factory() as db:
            service.require_knowledge(db, kb_id)
            actor, _ = service.owned_conversation(db, subject, kb_id, conversation_id)
            prior = service.prior_request(
                db, actor, conversation_id, data, guide_enabled=guide_enabled
            )
            if prior is None:
                service.require_available(db, state)
            return prior

    prior = await run_in_threadpool(preflight)
    if prior:
        return prior
    slot = state.chat_runtime.reserve(conversation_id)

    def reserve():
        with state.session_factory.begin() as db:
            actor, _ = service.owned_conversation(db, subject, kb_id, conversation_id)
            return service.reserve(
                db, actor, conversation_id, data, request.state.request_id, state
            )

    interrupted = False
    operation = asyncio.create_task(run_in_threadpool(reserve))
    try:
        # A disconnect cannot abandon a committed reservation with no task to settle it.
        with anyio.CancelScope(shield=True):
            while not operation.done():
                try:
                    await asyncio.shield(operation)
                except asyncio.CancelledError:
                    interrupted = True
        reservation, session_hash = operation.result()
    except BaseException:
        state.chat_runtime.release(conversation_id, slot)
        raise
    task = asyncio.create_task(
        runner.run(state, subject, digest, reservation, session_hash, slot, role)
    )
    state.chat_runtime.bind(conversation_id, slot, task)
    if interrupted:
        raise asyncio.CancelledError
    return dict(conversationId=str(conversation_id), requestId=str(data.requestId), status="queued")


@router.post("/conversations/{conversation_id}/cancel")
async def cancel(conversation_id: UUID, request: Request, identity: Identity):
    state = request.app.state

    def cancel_transaction():
        with state.session_factory.begin() as db:
            _, conversation = service.owned_conversation(
                db, identity[0], state.settings.fund_assistant_kb_id, conversation_id, lock=True
            )
            chat._cancel_generation(db, conversation, state.chat_clock())

    await run_in_threadpool(cancel_transaction)
    state.chat_runtime.cancel(conversation_id)
    return dict(conversationId=str(conversation_id), status="cancelled")


class WorkflowStart(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    content: Annotated[str, Field(min_length=1, max_length=500)]
    requestId: UUID


class WorkflowSelection(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    actionId: UUID


class CompletionReceipt(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    fundName: Annotated[str, Field(strict=True, min_length=1, max_length=200)]
    fundCode: Annotated[str, Field(strict=True, min_length=1, max_length=30)]
    alreadySaved: StrictBool


class WorkflowFinish(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    actionId: UUID | None = None
    outcome: Literal["completed", "cancelled"]
    receipt: CompletionReceipt | None = None

    @model_validator(mode="after")
    def only_completed_receipt(self):
        if self.receipt is not None and self.outcome != "completed":
            raise ValueError("Only successful receipts are accepted")
        return self


@router.get("/workflow/graph")
def action_graph(request: Request, identity: Identity):
    return {"graph": workflow.topology(request.app.state)}


@router.get("/conversations/{conversation_id}/workflow")
def action_workflow(conversation_id: UUID, request: Request, identity: Identity):
    return workflow.view(request.app.state, identity[0], conversation_id)


@router.post("/conversations/{conversation_id}/workflow", status_code=202)
async def start_workflow(
    conversation_id: UUID, data: WorkflowStart, request: Request, identity: Identity
):
    state = request.app.state
    subject, digest, role = identity
    operation = asyncio.create_task(
        run_in_threadpool(
            workflow.reserve, state, subject, role, conversation_id, data.content, data.requestId
        )
    )
    interrupted = False
    with anyio.CancelScope(shield=True):
        while not operation.done():
            try:
                await asyncio.shield(operation)
            except asyncio.CancelledError:
                interrupted = True
    result, slot, content = operation.result()
    if slot:
        if not hasattr(state, "fund_workflow_tasks"):
            state.fund_workflow_tasks = {}
        task = asyncio.create_task(
            workflow.run(
                state, subject, digest, conversation_id, data.requestId, content, slot, role
            )
        )
        state.fund_workflow_tasks[data.requestId] = task
        state.chat_runtime.bind(conversation_id, slot, task)
    if interrupted:
        raise asyncio.CancelledError
    return result


class QueryCompleteInput(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


@router.post("/conversations/{conversation_id}/workflow/{run_id}/query-complete")
def complete_query(
    conversation_id: UUID,
    run_id: UUID,
    request: Request,
    identity: Identity,
    data: QueryCompleteInput | None = None,
):
    return workflow.query_complete(
        request.app.state, identity[0], identity[2], conversation_id, run_id
    )


@router.post("/conversations/{conversation_id}/workflow/{run_id}/select")
def select_workflow(
    conversation_id: UUID,
    run_id: UUID,
    data: WorkflowSelection,
    request: Request,
    identity: Identity,
):
    return workflow.advance(
        request.app.state, identity[0], identity[2], conversation_id, run_id, data.actionId
    )


@router.post("/conversations/{conversation_id}/workflow/{run_id}/finish")
async def finish_workflow(
    conversation_id: UUID, run_id: UUID, data: WorkflowFinish, request: Request, identity: Identity
):
    if data.outcome == "cancelled":
        result = await workflow.cancel_running(
            request.app.state, identity[0], identity[2], conversation_id, run_id
        )
        if result is not None:
            return result
    result = await run_in_threadpool(
        workflow.advance,
        request.app.state,
        identity[0],
        identity[2],
        conversation_id,
        run_id,
        data.actionId,
        data.outcome,
        data.receipt.model_dump() if data.receipt is not None else None,
    )
    if data.outcome == "completed" and result["run"].get("summaryStatus") == "pending":
        completion.schedule(request.app.state, run_id, identity[1])
    return result
