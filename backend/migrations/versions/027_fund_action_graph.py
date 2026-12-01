"""Persist bounded fund workflow runs and LangGraph checkpoints."""

import sqlalchemy as sa
from alembic import op

revision = "027_fund_action_graph"
down_revision = "023_fund_assistant"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "fund_action_runs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "conversation_id",
            sa.Uuid(),
            sa.ForeignKey("fund_assistant_conversations.conversation_id"),
            nullable=False,
        ),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("step", sa.String(32), nullable=False),
        sa.Column("action_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_fund_action_runs_conversation_id", "fund_action_runs", ["conversation_id"])
    op.create_table(
        "fund_graph_checkpoints",
        sa.Column("thread_id", sa.String(36), primary_key=True),
        sa.Column("checkpoint_id", sa.String(64), primary_key=True),
        sa.Column("parent_id", sa.String(64), nullable=True),
        sa.Column("value_type", sa.String(32), nullable=False),
        sa.Column("value", sa.LargeBinary(), nullable=False),
        sa.Column("metadata_type", sa.String(32), nullable=False),
        sa.Column("checkpoint_metadata", sa.LargeBinary(), nullable=False),
    )
    op.create_table(
        "fund_graph_writes",
        sa.Column("thread_id", sa.String(36), primary_key=True),
        sa.Column("checkpoint_id", sa.String(64), primary_key=True),
        sa.Column("task_id", sa.String(64), primary_key=True),
        sa.Column("index", sa.Integer(), primary_key=True),
        sa.Column("channel", sa.Text(), nullable=False),
        sa.Column("value_type", sa.String(32), nullable=False),
        sa.Column("value", sa.LargeBinary(), nullable=False),
    )


def downgrade():
    op.drop_table("fund_graph_writes")
    op.drop_table("fund_graph_checkpoints")
    op.drop_table("fund_action_runs")
