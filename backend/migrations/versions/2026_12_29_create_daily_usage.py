"""create daily usage"""

import sqlalchemy as sa
from alembic import op

revision = "8d41f0a6c7b3"
down_revision = "ccbb7ccc5da2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "daily_usage",
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("visitor", sa.Text(), nullable=False),
        sa.Column("used", sa.Integer(), nullable=False),
        sa.Column("allowed", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("day", "kind", "visitor"),
        sa.CheckConstraint("used <= allowed", name="daily_usage_limit"),
    )


def downgrade() -> None:
    op.drop_table("daily_usage")
