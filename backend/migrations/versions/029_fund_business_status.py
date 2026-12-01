"""Allow the explicit 33-character business-confirmation waiting status."""

import sqlalchemy as sa
from alembic import op

revision = "029_fund_business_status"
down_revision = "028_fund_workflow_summary"
branch_labels = None
depends_on = None


def upgrade():
    op.alter_column("fund_action_runs", "status", existing_type=sa.String(32), type_=sa.String(64))


def downgrade():
    op.alter_column("fund_action_runs", "status", existing_type=sa.String(64), type_=sa.String(32))
