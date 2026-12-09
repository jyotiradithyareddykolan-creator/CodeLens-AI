"""Pull Request Analyzer (Phase 5).

* ``pull_requests``: draft flag, head repository, GitHub ``updated_at`` (events older
  than the stored value are not applied), size counters, merge/close times and
  ``latest_analysis_id`` (the analysis shown as the current report).
* ``pr_analyses``: lifecycle columns (trigger, requester, attempts, phase, progress,
  lease token, heartbeat, retry and dispatch times), the commits used (merge base,
  indexed commit), risk level/score, summary source and statistics. Unique on
  (pull_request_id, base_sha, head_sha) so repeated deliveries reuse one analysis.
* ``findings``: finding kind (confirmed issue / potential risk), qualitative confidence
  label, source, rule id, diff side, commit, symbol, hunk label (hunk_ref), redacted snippet,
  context references and a per-analysis unique fingerprint (deduplication).
* ``pr_analysis_files`` (new): one row per changed file with status, skip reason,
  changed symbols and redacted, size-limited hunks for the diff viewer.

Existing rows: a PR may already have several analyses for the same base/head (no
unique key existed). Duplicates are removed before the unique index is created,
keeping the most recently created row.

Revision ID: 006_pr_analysis
Revises: 005_rag_chat
Create Date: 2026-12-09
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "006_pr_analysis"
down_revision: Union[str, None] = "005_rag_chat"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

UUID_TYPE = sa.CHAR(36).with_variant(postgresql.UUID(as_uuid=True), "postgresql")
false = sa.text("false")

REMOVE_DUPLICATE_ANALYSES = """
DELETE FROM pr_analyses WHERE id IN (
  SELECT id FROM (
    SELECT id, ROW_NUMBER() OVER (
      PARTITION BY pull_request_id, base_sha, head_sha ORDER BY created_at DESC, id DESC
    ) AS rn FROM pr_analyses
  ) ranked WHERE rn > 1
)
"""


def upgrade() -> None:
    with op.batch_alter_table("pull_requests") as batch:
        batch.add_column(sa.Column("is_draft", sa.Boolean(), server_default=false, nullable=False))
        batch.add_column(sa.Column("head_repo_full_name", sa.String(512), nullable=True))
        batch.add_column(sa.Column("github_updated_at", sa.DateTime(timezone=True), nullable=True))
        batch.add_column(sa.Column("additions", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("deletions", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("changed_files", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("merged_at", sa.DateTime(timezone=True), nullable=True))
        batch.add_column(sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True))
        batch.add_column(sa.Column("latest_analysis_id", UUID_TYPE, nullable=True))
    op.create_index("ix_pull_requests_repo_state_updated", "pull_requests",
                    ["repository_id", "state", "github_updated_at"])

    # Child rows of removed duplicates go with them (findings/impact have ON DELETE CASCADE
    # on PostgreSQL; delete explicitly so SQLite without FK enforcement stays consistent).
    for child in ("findings", "impact_relationships"):
        op.execute(
            f"DELETE FROM {child} WHERE pr_analysis_id IN (SELECT id FROM (SELECT id, ROW_NUMBER() OVER ("
            "PARTITION BY pull_request_id, base_sha, head_sha ORDER BY created_at DESC, id DESC) AS rn "
            "FROM pr_analyses) ranked WHERE rn > 1)"
        )
    op.execute(REMOVE_DUPLICATE_ANALYSES)

    with op.batch_alter_table("pr_analyses") as batch:
        batch.add_column(sa.Column("trigger", sa.String(20), server_default="webhook", nullable=False))
        batch.add_column(sa.Column("requested_by_user_id", UUID_TYPE, nullable=True))
        batch.add_column(sa.Column("attempts", sa.Integer(), server_default="0", nullable=False))
        batch.add_column(sa.Column("phase", sa.String(50), nullable=True))
        batch.add_column(sa.Column("progress", sa.Integer(), server_default="0", nullable=False))
        batch.add_column(sa.Column("lease_token", sa.String(64), nullable=True))
        batch.add_column(sa.Column("started_at", sa.DateTime(timezone=True), nullable=True))
        batch.add_column(sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True))
        batch.add_column(sa.Column("next_retry_at", sa.DateTime(timezone=True), nullable=True))
        batch.add_column(sa.Column("dispatched_at", sa.DateTime(timezone=True), nullable=True))
        batch.add_column(sa.Column("merge_base_sha", sa.String(100), nullable=True))
        batch.add_column(sa.Column("index_commit_sha", sa.String(100), nullable=True))
        batch.add_column(sa.Column("risk_level", sa.String(20), nullable=True))
        batch.add_column(sa.Column("risk_score", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("summary_source", sa.String(20), nullable=True))
        batch.add_column(sa.Column("stats", sa.JSON(), nullable=True))
        batch.create_foreign_key("fk_pr_analyses_requested_by_user_id", "users",
                                 ["requested_by_user_id"], ["id"], ondelete="SET NULL")
    op.create_index("uq_pr_analyses_pr_base_head", "pr_analyses",
                    ["pull_request_id", "base_sha", "head_sha"], unique=True)
    op.create_index("ix_pr_analyses_pr_created", "pr_analyses", ["pull_request_id", "created_at"])

    with op.batch_alter_table("findings") as batch:
        batch.add_column(sa.Column("kind", sa.String(30), server_default="potential_risk", nullable=False))
        batch.add_column(sa.Column("confidence_label", sa.String(10), server_default="low", nullable=False))
        batch.add_column(sa.Column("source", sa.String(30), server_default="static_rule", nullable=False))
        batch.add_column(sa.Column("rule_ref", sa.String(100), nullable=True))  # "py.eval": a label, not a UUID
        batch.add_column(sa.Column("side", sa.String(10), server_default="head", nullable=False))
        batch.add_column(sa.Column("commit_sha", sa.String(100), nullable=True))
        batch.add_column(sa.Column("symbol", sa.String(512), nullable=True))
        batch.add_column(sa.Column("hunk_ref", sa.String(20), nullable=True))  # "H3": a label, not a UUID
        batch.add_column(sa.Column("snippet", sa.Text(), nullable=True))
        batch.add_column(sa.Column("context_refs", sa.JSON(), nullable=True))
        batch.add_column(sa.Column("fingerprint", sa.String(64), nullable=True))
    op.create_index("uq_findings_analysis_fingerprint", "findings", ["pr_analysis_id", "fingerprint"], unique=True)
    op.create_index("ix_findings_analysis_severity", "findings", ["pr_analysis_id", "severity"])

    op.create_table(
        "pr_analysis_files",
        sa.Column("id", UUID_TYPE, primary_key=True),
        sa.Column("pr_analysis_id", UUID_TYPE, sa.ForeignKey("pr_analyses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("path", sa.String(1024), nullable=False),
        sa.Column("previous_path", sa.String(1024), nullable=True),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("language", sa.String(50), nullable=True),
        sa.Column("is_test", sa.Boolean(), server_default=false, nullable=False),
        sa.Column("additions", sa.Integer(), server_default="0", nullable=False),
        sa.Column("deletions", sa.Integer(), server_default="0", nullable=False),
        sa.Column("head_blob_sha", sa.String(64), nullable=True),
        sa.Column("analyzed", sa.Boolean(), server_default=false, nullable=False),
        sa.Column("skip_reason", sa.String(50), nullable=True),
        sa.Column("changed_symbols", sa.JSON(), nullable=True),
        sa.Column("hunks", sa.JSON(), nullable=True),
        sa.Column("patch_truncated", sa.Boolean(), server_default=false, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_pr_analysis_files_pr_analysis_id", "pr_analysis_files", ["pr_analysis_id"])
    op.create_index("uq_pr_analysis_files_path", "pr_analysis_files", ["pr_analysis_id", "path"], unique=True)


def downgrade() -> None:
    op.drop_index("uq_pr_analysis_files_path", table_name="pr_analysis_files")
    op.drop_index("ix_pr_analysis_files_pr_analysis_id", table_name="pr_analysis_files")
    op.drop_table("pr_analysis_files")

    op.drop_index("ix_findings_analysis_severity", table_name="findings")
    op.drop_index("uq_findings_analysis_fingerprint", table_name="findings")
    with op.batch_alter_table("findings") as batch:
        for column in ("fingerprint", "context_refs", "snippet", "hunk_ref", "symbol", "commit_sha", "side",
                       "rule_ref", "source", "confidence_label", "kind"):
            batch.drop_column(column)

    op.drop_index("ix_pr_analyses_pr_created", table_name="pr_analyses")
    op.drop_index("uq_pr_analyses_pr_base_head", table_name="pr_analyses")
    with op.batch_alter_table("pr_analyses") as batch:
        batch.drop_constraint("fk_pr_analyses_requested_by_user_id", type_="foreignkey")
        for column in ("stats", "summary_source", "risk_score", "risk_level", "index_commit_sha", "merge_base_sha",
                       "dispatched_at", "next_retry_at", "heartbeat_at", "started_at", "lease_token", "progress",
                       "phase", "attempts", "requested_by_user_id", "trigger"):
            batch.drop_column(column)

    op.drop_index("ix_pull_requests_repo_state_updated", table_name="pull_requests")
    with op.batch_alter_table("pull_requests") as batch:
        for column in ("latest_analysis_id", "closed_at", "merged_at", "changed_files", "deletions", "additions",
                       "github_updated_at", "head_repo_full_name", "is_draft"):
            batch.drop_column(column)
