"""Repository-aware RAG: code full-text search and chat persistence.

* ``codelens_code_terms(text)``: IMMUTABLE SQL function that turns source text into
  search terms: punctuation becomes spaces (so ``auth_service.py`` and
  ``user.id`` split into words) and camelCase / PascalCase identifiers are added split
  as well as whole (``getUserName`` -> ``getUserName get User Name``). PostgreSQL's
  default parsers keep paths, dotted names and camelCase as single tokens and the
  English configuration stems words, neither of which suits code.
* ``code_chunks.search_vector``: generated, stored ``tsvector`` using the ``simple``
  (non-stemming) configuration. Weights: A = symbol / qualified / parent names,
  B = enclosing-signature context, C = code. GIN-indexed. PostgreSQL only (other
  dialects use the in-Python keyword search fallback). Existing rows are filled by
  PostgreSQL when the column is added; no re-indexing is needed.
* ``messages``: ``retrieval_metadata`` (JSON) and ``commit_sha`` (indexed commit the
  answer was grounded in); index on (conversation_id, created_at).
* ``conversations``: index on (user_id, repository_id, updated_at) for listing.

Revision ID: 005_rag_chat
Revises: 004_indexed_file_skip_reason
Create Date: 2026-11-14
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "005_rag_chat"
down_revision: Union[str, None] = "004_indexed_file_skip_reason"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

CODE_TERMS_FUNCTION = r"""
CREATE OR REPLACE FUNCTION codelens_code_terms(src text) RETURNS text
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
  SELECT w || ' ' || regexp_replace(
           regexp_replace(w, '([A-Z]+)([A-Z][a-z])', '\1 \2', 'g'),
           '([a-z0-9])([A-Z])', '\1 \2', 'g')
  FROM (SELECT regexp_replace(coalesce(src, ''), '[^A-Za-z0-9]+', ' ', 'g') AS w) AS t
$$
"""

SEARCH_VECTOR_EXPRESSION = (
    "setweight(to_tsvector('simple'::regconfig, codelens_code_terms("
    "coalesce(symbol_name, '') || ' ' || coalesce(qualified_name, '') || ' ' || coalesce(parent_symbol, ''))), 'A') || "
    "setweight(to_tsvector('simple'::regconfig, codelens_code_terms(coalesce(context, ''))), 'B') || "
    "setweight(to_tsvector('simple'::regconfig, codelens_code_terms(content)), 'C')"
)


def upgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute(CODE_TERMS_FUNCTION)
        op.execute(
            f"ALTER TABLE code_chunks ADD COLUMN search_vector tsvector "
            f"GENERATED ALWAYS AS ({SEARCH_VECTOR_EXPRESSION}) STORED"
        )
        op.execute("CREATE INDEX ix_code_chunks_search_vector ON code_chunks USING gin (search_vector)")

    with op.batch_alter_table("messages") as batch:
        batch.add_column(sa.Column("retrieval_metadata", sa.JSON(), nullable=True))
        batch.add_column(sa.Column("commit_sha", sa.String(100), nullable=True))
    op.create_index("ix_messages_conversation_created", "messages", ["conversation_id", "created_at"])
    op.create_index("ix_conversations_user_repo_updated", "conversations",
                    ["user_id", "repository_id", "updated_at"])


def downgrade() -> None:
    op.drop_index("ix_conversations_user_repo_updated", table_name="conversations")
    op.drop_index("ix_messages_conversation_created", table_name="messages")
    with op.batch_alter_table("messages") as batch:
        batch.drop_column("commit_sha")
        batch.drop_column("retrieval_metadata")
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP INDEX IF EXISTS ix_code_chunks_search_vector")
        op.execute("ALTER TABLE code_chunks DROP COLUMN IF EXISTS search_vector")
        op.execute("DROP FUNCTION IF EXISTS codelens_code_terms(text)")
