"""Request-local coarse progress, without model text or durable job metadata."""

import asyncio
from collections import deque
from collections.abc import AsyncIterator, Callable
from contextlib import aclosing, nullcontext, suppress
from contextvars import ContextVar
from uuid import UUID

from app.modules.compute.trace import watch_trace
from app.modules.rag.schemas import AnswerEvent

STAGES = frozenset({"preparing", "rewriting", "retrieving", "queued", "generating", "validating"})
_listener: ContextVar[Callable[[str], None] | None] = ContextVar("compute_progress", default=None)


def report_stage(stage: str) -> None:
    if stage not in STAGES:
        raise ValueError("Unknown generation stage")
    listener = _listener.get()
    if listener is not None:
        listener(stage)


async def stream_with_progress(
    source: AsyncIterator[AnswerEvent], *, trace_key: UUID | None = None
) -> AsyncIterator[AnswerEvent]:
    loop = asyncio.get_running_loop()
    stages: deque[AnswerEvent] = deque(maxlen=32 if trace_key else 1)
    available = asyncio.Event()
    last = None

    def queue(event):
        stages.append(event)
        available.set()

    def publish(stage):
        nonlocal last
        if stage == last:
            return
        last = stage
        queue(AnswerEvent(type="progress", payload={"stage": stage}))

    def emit_trace(point):
        with suppress(RuntimeError):
            loop.call_soon_threadsafe(queue, AnswerEvent(type="compute_trace", payload=point))

    publish("preparing")
    token = _listener.set(lambda stage: loop.call_soon_threadsafe(publish, stage))
    pending = asyncio.create_task(anext(source))
    waiting = asyncio.create_task(available.wait())
    listener = watch_trace(trace_key, emit_trace) if trace_key else nullcontext()
    try:
        with listener:
            async with aclosing(source):
                try:
                    while True:
                        done, _ = await asyncio.wait(
                            (pending, waiting), return_when=asyncio.FIRST_COMPLETED
                        )
                        if waiting in done or (trace_key and pending in done):
                            batch = tuple(stages)
                            stages.clear()
                            available.clear()
                            if waiting.done():
                                waiting = asyncio.create_task(available.wait())
                            for update in batch:
                                yield update
                        if pending in done:
                            try:
                                event = pending.result()
                            except StopAsyncIteration:
                                return
                            yield event
                            pending = asyncio.create_task(anext(source))
                finally:
                    pending.cancel()
                    waiting.cancel()
                    await asyncio.gather(pending, waiting, return_exceptions=True)
    finally:
        _listener.reset(token)
