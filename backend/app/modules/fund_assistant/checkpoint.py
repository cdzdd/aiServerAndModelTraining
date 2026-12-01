"""LangGraph's checkpoint protocol backed by the application's PostgreSQL sessions.

Only this fixed, flat graph uses this saver; checkpoints contain no provider credentials.
The full checkpoint (including channel values) is stored, without a separate blob store.
"""

import asyncio

from langgraph.checkpoint.base import (
    WRITES_IDX_MAP,
    BaseCheckpointSaver,
    CheckpointTuple,
    get_checkpoint_metadata,
)
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.modules.fund_assistant.models import FundGraphCheckpoint, FundGraphWrite


class FundCheckpointSaver(BaseCheckpointSaver[int]):
    def __init__(self, factory):
        super().__init__()
        self.factory = factory

    def get_tuple(self, config):
        scope = config["configurable"]
        thread = scope["thread_id"]
        with self.factory() as db:
            query = select(FundGraphCheckpoint).where(FundGraphCheckpoint.thread_id == thread)
            if scope.get("checkpoint_id"):
                query = query.where(FundGraphCheckpoint.checkpoint_id == scope["checkpoint_id"])
            row = db.scalar(query.order_by(FundGraphCheckpoint.checkpoint_id.desc()).limit(1))
            if row is None:
                return None
            writes = db.scalars(
                select(FundGraphWrite)
                .where(
                    FundGraphWrite.thread_id == thread,
                    FundGraphWrite.checkpoint_id == row.checkpoint_id,
                )
                .order_by(FundGraphWrite.task_id, FundGraphWrite.index)
            ).all()
            return CheckpointTuple(
                config={
                    "configurable": {
                        "thread_id": thread,
                        "checkpoint_ns": "",
                        "checkpoint_id": row.checkpoint_id,
                    }
                },
                checkpoint=self.serde.loads_typed((row.value_type, row.value)),
                metadata=self.serde.loads_typed((row.metadata_type, row.checkpoint_metadata)),
                parent_config=(
                    {
                        "configurable": {
                            "thread_id": thread,
                            "checkpoint_ns": "",
                            "checkpoint_id": row.parent_id,
                        }
                    }
                    if row.parent_id
                    else None
                ),
                pending_writes=[
                    (w.task_id, w.channel, self.serde.loads_typed((w.value_type, w.value)))
                    for w in writes
                ],
            )

    def put(self, config, checkpoint, metadata, new_versions):
        scope = config["configurable"]
        kind, value = self.serde.dumps_typed(checkpoint)
        metadata_kind, metadata_value = self.serde.dumps_typed(
            get_checkpoint_metadata(config, metadata)
        )
        values = dict(
            thread_id=scope["thread_id"],
            checkpoint_id=checkpoint["id"],
            parent_id=scope.get("checkpoint_id"),
            value_type=kind,
            value=value,
            metadata_type=metadata_kind,
            checkpoint_metadata=metadata_value,
        )
        with self.factory.begin() as db:
            db.execute(insert(FundGraphCheckpoint).values(**values).on_conflict_do_nothing())
        return {
            "configurable": {
                "thread_id": scope["thread_id"],
                "checkpoint_ns": "",
                "checkpoint_id": checkpoint["id"],
            }
        }

    def put_writes(self, config, writes, task_id, task_path=""):
        scope = config["configurable"]
        with self.factory.begin() as db:
            for index, (channel, value) in enumerate(writes):
                kind, data = self.serde.dumps_typed(value)
                position = WRITES_IDX_MAP.get(channel, index)
                statement = insert(FundGraphWrite).values(
                    thread_id=scope["thread_id"],
                    checkpoint_id=scope["checkpoint_id"],
                    task_id=task_id,
                    index=position,
                    channel=channel,
                    value_type=kind,
                    value=data,
                )
                if position < 0:
                    statement = statement.on_conflict_do_update(
                        index_elements=["thread_id", "checkpoint_id", "task_id", "index"],
                        set_={"channel": channel, "value_type": kind, "value": data},
                    )
                else:
                    statement = statement.on_conflict_do_nothing()
                db.execute(statement)

    async def aget_tuple(self, config):
        return await asyncio.to_thread(self.get_tuple, config)

    async def aput(self, config, checkpoint, metadata, new_versions):
        return await asyncio.to_thread(self.put, config, checkpoint, metadata, new_versions)

    async def aput_writes(self, config, writes, task_id, task_path=""):
        await asyncio.to_thread(self.put_writes, config, writes, task_id, task_path)
