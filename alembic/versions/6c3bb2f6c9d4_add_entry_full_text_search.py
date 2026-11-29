"""Add a generated full-text search vector and GIN index for entries."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import TSVECTOR


revision = "6c3bb2f6c9d4"
down_revision = "f4c2d8a91b7e"
branch_labels = None
depends_on = None


# Keep the expression local to this revision so future model changes do not
# change the result of applying this migration.
_SEARCH_VECTOR_EXPRESSION = """
    setweight(to_tsvector('pg_catalog.english'::regconfig, coalesce(title, '')), 'A')
    || setweight(to_tsvector('pg_catalog.english'::regconfig, coalesce(statement, '')), 'A')
    || setweight(to_tsvector('pg_catalog.english'::regconfig, coalesce(topic, '')), 'B')
"""


def upgrade() -> None:
    op.add_column(
        "entries",
        sa.Column(
            "search_vector",
            TSVECTOR(),
            sa.Computed(_SEARCH_VECTOR_EXPRESSION, persisted=True),
            nullable=False,
        ),
        schema="proofvault",
    )
    op.create_index(
        "ix_entries_search_vector",
        "entries",
        ["search_vector"],
        schema="proofvault",
        postgresql_using="gin",
    )


def downgrade() -> None:
    op.drop_index("ix_entries_search_vector", table_name="entries", schema="proofvault")
    op.drop_column("entries", "search_vector", schema="proofvault")
