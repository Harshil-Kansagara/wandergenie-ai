"""Our own tables. Alembic compares them with the database to write a migration.

LangGraph creates and updates its own tables, so they are not here.
"""

import sqlalchemy as sa

METADATA = sa.MetaData()

# How much each visitor used today, and all of them together. Older days are deleted.
DAILY_USAGE = sa.Table(
    "daily_usage",
    METADATA,
    sa.Column("day", sa.Date, primary_key=True),
    sa.Column("kind", sa.Text, primary_key=True),
    # A hash, never the address.
    sa.Column("visitor", sa.Text, primary_key=True),
    sa.Column("used", sa.Integer, nullable=False),
    sa.Column("allowed", sa.Integer, nullable=False),
    # UsageStore needs this rule to refuse an action. Alembic does not compare it.
    sa.CheckConstraint("used <= allowed", name="daily_usage_limit"),
)

TRIPS = sa.Table(
    "trips",
    METADATA,
    sa.Column("id", sa.Text, primary_key=True),
    sa.Column("title", sa.Text, nullable=False),
    sa.Column("status", sa.Text, nullable=False),
    sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
    sa.Column("updated_at", sa.TIMESTAMP(timezone=True), nullable=False),
)
