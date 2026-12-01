"""Add workflow transcript and at-most-once completion-summary state."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "028_fund_workflow_summary"
down_revision = "027_fund_action_graph"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "fund_action_runs", sa.Column("request_text", sa.Text(), nullable=False, server_default="")
    )
    op.add_column("fund_action_runs", sa.Column("completion_receipt", postgresql.JSONB()))
    op.add_column("fund_action_runs", sa.Column("summary", sa.Text()))
    op.add_column("fund_action_runs", sa.Column("summary_status", sa.String(16)))
    op.add_column(
        "fund_action_runs",
        sa.Column("summary_attempted", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade():
    for name in (
        "summary_attempted",
        "summary_status",
        "summary",
        "completion_receipt",
        "request_text",
    ):
        op.drop_column("fund_action_runs", name)
