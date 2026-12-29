"""drop the ivfflat embedding index

With lists=100 and the default probes=1, a small table leaves most lists
empty, so a search can miss the right rows or return nothing. Exact search is
fast at this size; add an HNSW index if document_chunks reaches ~50k rows.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-29
"""

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_document_chunks_embedding_cosine")


def downgrade() -> None:
    op.execute(
        "CREATE INDEX ix_document_chunks_embedding_cosine ON document_chunks "
        "USING ivfflat (embedding vector_cosine_ops) WITH (lists = 100)"
    )
