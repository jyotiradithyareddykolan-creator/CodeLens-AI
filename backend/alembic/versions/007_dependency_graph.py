"""Dependency and call graph (Phase 6).

The graph reuses existing tables: nodes are ``indexed_files`` and ``code_symbols``,
edges are ``dependencies`` rows (IMPORTS already existed; CALLS, REEXPORTS, INHERITS
and IMPLEMENTS are new relationship types).

* ``dependencies``: source column, call form, resolution state, confidence, stable
  target qualified name, ambiguous candidates, extraction details and a test-source
  flag; ``target_name`` widened to 512 characters; indexes for reverse traversal.
  Existing IMPORTS rows are backfilled: resolved when they point at an indexed file,
  unresolved for unmatched relative imports, external otherwise.
* ``indexed_files``: ``is_test`` (backfilled from the path) and ``export_map``.
* ``repositories``: graph status, version, commit, build time and statistics. Existing
  repositories start at ``needs_rebuild`` when indexed (their snapshots have no call
  sites) and ``none`` otherwise.
* ``impact_relationships``: frozen per-report graph evidence (depth, relationship,
  resolution, confidence, line, path, score, test flag, kind, graph commit, staleness).

Revision ID: 007_dependency_graph
Revises: 006_pr_analysis
Create Date: 2026-12-10
"""
from pathlib import PurePosixPath
from typing import Sequence, Union
import re

import sqlalchemy as sa
from alembic import op

revision: str = "007_dependency_graph"
down_revision: Union[str, None] = "006_pr_analysis"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

false = sa.text("false")

# Frozen copy of the test-path rule at the time of this migration.
_TEST_DIRECTORIES = {"tests", "test", "__tests__", "spec", "specs", "testing"}
_JS_TEST = re.compile(r"\.(test|spec)\.(js|jsx|ts|tsx|mjs|cjs|mts|cts)$")


def _is_test_path(path: str) -> bool:
    pure = PurePosixPath(path)
    name = pure.name.lower()
    if name == "conftest.py" or (name.startswith("test_") and name.endswith(".py")) or name.endswith("_test.py"):
        return True
    if _JS_TEST.search(name):
        return True
    return any(part.lower() in _TEST_DIRECTORIES for part in pure.parts[:-1])


def upgrade() -> None:
    with op.batch_alter_table("dependencies") as batch:
        batch.alter_column("target_name", existing_type=sa.String(255), type_=sa.String(512),
                           existing_nullable=False)
        batch.add_column(sa.Column("source_column", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("call_form", sa.String(20), nullable=True))
        batch.add_column(sa.Column("resolution", sa.String(20), server_default="unresolved", nullable=False))
        batch.add_column(sa.Column("confidence", sa.String(10), nullable=True))
        batch.add_column(sa.Column("target_qualified_name", sa.String(512), nullable=True))
        batch.add_column(sa.Column("candidates", sa.JSON(), nullable=True))
        batch.add_column(sa.Column("site_info", sa.JSON(), nullable=True))
        batch.add_column(sa.Column("is_test_source", sa.Boolean(), server_default=false, nullable=False))
    op.create_index("ix_dependencies_repo_type_target_symbol", "dependencies",
                    ["repository_id", "relationship_type", "target_symbol_id"])
    op.create_index("ix_dependencies_repo_type_target_file", "dependencies",
                    ["repository_id", "relationship_type", "target_file_id"])
    op.create_index("ix_dependencies_source_symbol_id", "dependencies", ["source_symbol_id"])
    op.create_index("ix_dependencies_repo_resolution", "dependencies", ["repository_id", "resolution"])
    op.create_index("ix_dependencies_repo_target_qname", "dependencies", ["repository_id", "target_qualified_name"])

    with op.batch_alter_table("indexed_files") as batch:
        batch.add_column(sa.Column("is_test", sa.Boolean(), server_default=false, nullable=False))
        batch.add_column(sa.Column("export_map", sa.JSON(), nullable=True))

    with op.batch_alter_table("repositories") as batch:
        batch.add_column(sa.Column("graph_status", sa.String(20), server_default="none", nullable=False))
        batch.add_column(sa.Column("graph_version", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("graph_commit_sha", sa.String(100), nullable=True))
        batch.add_column(sa.Column("graph_built_at", sa.DateTime(timezone=True), nullable=True))
        batch.add_column(sa.Column("graph_stats", sa.JSON(), nullable=True))

    with op.batch_alter_table("impact_relationships") as batch:
        batch.add_column(sa.Column("depth", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("relationship_kind", sa.String(30), nullable=True))
        batch.add_column(sa.Column("resolution", sa.String(20), nullable=True))
        batch.add_column(sa.Column("confidence", sa.String(10), nullable=True))
        batch.add_column(sa.Column("source_line", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("via", sa.JSON(), nullable=True))
        batch.add_column(sa.Column("score", sa.Float(), nullable=True))
        batch.add_column(sa.Column("is_test", sa.Boolean(), server_default=false, nullable=False))
        batch.add_column(sa.Column("affected_kind", sa.String(30), nullable=True))
        batch.add_column(sa.Column("graph_commit_sha", sa.String(100), nullable=True))
        batch.add_column(sa.Column("stale", sa.Boolean(), server_default=false, nullable=False))

    conn = op.get_bind()
    conn.execute(sa.text(
        "UPDATE dependencies SET resolution = CASE "
        "WHEN target_file_id IS NOT NULL THEN 'resolved' "
        "WHEN target_name LIKE '.%' THEN 'unresolved' ELSE 'external' END, "
        "confidence = CASE WHEN target_file_id IS NOT NULL THEN 'high' ELSE NULL END "
        "WHERE relationship_type = 'IMPORTS'"))
    files = conn.execute(sa.text("SELECT id, file_path FROM indexed_files")).all()
    test_ids = [row[0] for row in files if _is_test_path(row[1])]
    for start in range(0, len(test_ids), 500):
        batch_ids = test_ids[start:start + 500]
        conn.execute(sa.text("UPDATE indexed_files SET is_test = :t WHERE id IN :ids")
                     .bindparams(sa.bindparam("ids", expanding=True)), {"t": True, "ids": batch_ids})
    # Snapshots indexed before Phase 6 hold no call sites: a one-time rebuild is needed.
    conn.execute(sa.text("UPDATE repositories SET graph_status = 'needs_rebuild' WHERE is_indexed = :t"),
                 {"t": True})


def downgrade() -> None:
    with op.batch_alter_table("impact_relationships") as batch:
        for column in ("stale", "graph_commit_sha", "affected_kind", "is_test", "score", "via", "source_line",
                       "confidence", "resolution", "relationship_kind", "depth"):
            batch.drop_column(column)

    with op.batch_alter_table("repositories") as batch:
        for column in ("graph_stats", "graph_built_at", "graph_commit_sha", "graph_version", "graph_status"):
            batch.drop_column(column)

    with op.batch_alter_table("indexed_files") as batch:
        batch.drop_column("export_map")
        batch.drop_column("is_test")

    conn = op.get_bind()
    # Rows of relationship types that did not exist before Phase 6 are removed.
    conn.execute(sa.text("DELETE FROM dependencies WHERE relationship_type IN "
                         "('CALLS', 'REEXPORTS', 'INHERITS', 'IMPLEMENTS')"))
    op.drop_index("ix_dependencies_repo_target_qname", table_name="dependencies")
    op.drop_index("ix_dependencies_repo_resolution", table_name="dependencies")
    op.drop_index("ix_dependencies_source_symbol_id", table_name="dependencies")
    op.drop_index("ix_dependencies_repo_type_target_file", table_name="dependencies")
    op.drop_index("ix_dependencies_repo_type_target_symbol", table_name="dependencies")
    with op.batch_alter_table("dependencies") as batch:
        for column in ("is_test_source", "site_info", "candidates", "target_qualified_name", "confidence",
                       "resolution", "call_form", "source_column"):
            batch.drop_column(column)
        batch.alter_column("target_name", existing_type=sa.String(512), type_=sa.String(255),
                           existing_nullable=False)
