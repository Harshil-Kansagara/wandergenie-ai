"""Our own tables. Alembic compares them with the database to write a migration.

LangGraph creates and updates its own tables, so they are not here.
"""

import sqlalchemy as sa

METADATA = sa.MetaData()

TRIPS = sa.Table(
    "trips",
    METADATA,
    sa.Column("id", sa.Text, primary_key=True),
    sa.Column("title", sa.Text, nullable=False),
    sa.Column("status", sa.Text, nullable=False),
    sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
    sa.Column("updated_at", sa.TIMESTAMP(timezone=True), nullable=False),
)
