"""Advanced incremental indexing (Phase 7). Additive only.

* ``repositories``: ``indexed_ref`` (branch/ref the published snapshot came from) and
  the desired target (``target_commit_sha``, ``target_ref``, ``target_requested_at``),
  so a newer push supersedes an in-flight job instead of being published after it.
* ``indexing_jobs``: worker lease (``lease_token``, ``lease_expires_at``) used to fence
  stale workers, the run ``mode`` (initial | incremental | full | noop | superseded),
  the job that superseded it and the run duration.
* ``indexed_files``: ``index_version`` of the parse/chunk pipeline that produced the
  rows (NULL = the pre-Phase-7 output, treated as version 1).

Revision ID: 008_incremental_indexing
Revises: 007_dependency_graph
Create Date: 2026-12-10
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "008_incremental_indexing"
down_revision: Union[str, None] = "007_dependency_graph"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


UUID_TYPE = sa.CHAR(36).with_variant(postgresql.UUID(as_uuid=True), "postgresql")


def upgrade() -> None:
    with op.batch_alter_table("repositories") as batch:
        batch.add_column(sa.Column("indexed_ref", sa.String(255), nullable=True))
        batch.add_column(sa.Column("target_commit_sha", sa.String(100), nullable=True))
        batch.add_column(sa.Column("target_ref", sa.String(255), nullable=True))
        batch.add_column(sa.Column("target_requested_at", sa.DateTime(timezone=True), nullable=True))

    with op.batch_alter_table("indexing_jobs") as batch:
        batch.add_column(sa.Column("mode", sa.String(20), nullable=True))
        batch.add_column(sa.Column("lease_token", sa.String(64), nullable=True))
        batch.add_column(sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True))
        batch.add_column(sa.Column("superseded_by_id", UUID_TYPE, nullable=True))
        batch.add_column(sa.Column("duration_ms", sa.Integer(), nullable=True))

    with op.batch_alter_table("indexed_files") as batch:
        batch.add_column(sa.Column("index_version", sa.Integer(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("indexed_files") as batch:
        batch.drop_column("index_version")
    with op.batch_alter_table("indexing_jobs") as batch:
        for column in ("duration_ms", "superseded_by_id", "lease_expires_at", "lease_token", "mode"):
            batch.drop_column(column)
    with op.batch_alter_table("repositories") as batch:
        for column in ("target_requested_at", "target_ref", "target_commit_sha", "indexed_ref"):
            batch.drop_column(column)
