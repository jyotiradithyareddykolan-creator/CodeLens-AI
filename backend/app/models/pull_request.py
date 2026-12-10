import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.session import Base
from app.models.base import GUID, TimestampMixin


class PullRequest(Base, TimestampMixin):
    __tablename__ = "pull_requests"

    id: Mapped[uuid.UUID] = mapped_column(
        GUID(), primary_key=True, default=uuid.uuid4
    )
    repository_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("repositories.id", ondelete="CASCADE"), index=True, nullable=False
    )
    pr_number: Mapped[int] = mapped_column(Integer, index=True, nullable=False)
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    author_username: Mapped[str] = mapped_column(String(255), nullable=False)
    author_avatar_url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    state: Mapped[str] = mapped_column(String(50), default="open", index=True, nullable=False)  # open, closed, merged
    base_branch: Mapped[str] = mapped_column(String(255), nullable=False)
    head_branch: Mapped[str] = mapped_column(String(255), nullable=False)
    base_sha: Mapped[str] = mapped_column(String(100), nullable=False)
    head_sha: Mapped[str] = mapped_column(String(100), nullable=False)
    github_pr_url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    diff_url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    # Phase 5: metadata used for ordering events and display.
    is_draft: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"), nullable=False)
    head_repo_full_name: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    # GitHub's ``updated_at`` of the newest event applied; older events are not applied.
    github_updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    additions: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    deletions: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    changed_files: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    merged_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    closed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    # The analysis shown as the current report (same base and head as the PR). No FK:
    # analyses belong to the PR and are deleted with it.
    latest_analysis_id: Mapped[Optional[uuid.UUID]] = mapped_column(GUID(), nullable=True)

    # Relationships
    repository: Mapped["Repository"] = relationship("Repository", back_populates="pull_requests")
    analyses: Mapped[List["PRAnalysis"]] = relationship("PRAnalysis", back_populates="pull_request", cascade="all, delete-orphan")

    __table_args__ = (
        Index("ix_pull_requests_repo_number", "repository_id", "pr_number", unique=True),
        Index("ix_pull_requests_repo_state_updated", "repository_id", "state", "github_updated_at"),
    )


class PRAnalysis(Base, TimestampMixin):
    __tablename__ = "pr_analyses"

    id: Mapped[uuid.UUID] = mapped_column(
        GUID(), primary_key=True, default=uuid.uuid4
    )
    pull_request_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("pull_requests.id", ondelete="CASCADE"), index=True, nullable=False
    )
    head_sha: Mapped[str] = mapped_column(String(100), index=True, nullable=False)
    base_sha: Mapped[str] = mapped_column(String(100), nullable=False)
    status: Mapped[str] = mapped_column(
        String(50), default="pending", index=True, nullable=False
    )  # pending, running, completed, failed, cancelled, superseded
    summary: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    total_findings: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    # Phase 5: lifecycle (same claim / lease / heartbeat pattern as indexing jobs).
    trigger: Mapped[str] = mapped_column(String(20), default="webhook", server_default="webhook", nullable=False)
    requested_by_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    phase: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    progress: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    lease_token: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    heartbeat_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    next_retry_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    dispatched_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    merge_base_sha: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    index_commit_sha: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    risk_level: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)  # low, medium, high
    risk_score: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    summary_source: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)  # llm, deterministic
    stats: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON, nullable=True)

    # Relationships
    pull_request: Mapped["PullRequest"] = relationship("PullRequest", back_populates="analyses")
    findings: Mapped[List["Finding"]] = relationship("Finding", back_populates="analysis", cascade="all, delete-orphan")
    impact_relationships: Mapped[List["ImpactRelationship"]] = relationship("ImpactRelationship", back_populates="analysis", cascade="all, delete-orphan")
    files: Mapped[List["PRAnalysisFile"]] = relationship("PRAnalysisFile", back_populates="analysis", cascade="all, delete-orphan")

    __table_args__ = (
        # One analysis per (PR, base, head): repeated webhook deliveries and reopen events
        # reuse it instead of creating duplicates.
        Index("uq_pr_analyses_pr_base_head", "pull_request_id", "base_sha", "head_sha", unique=True),
        Index("ix_pr_analyses_pr_created", "pull_request_id", "created_at"),
    )


class Finding(Base, TimestampMixin):
    __tablename__ = "findings"

    id: Mapped[uuid.UUID] = mapped_column(
        GUID(), primary_key=True, default=uuid.uuid4
    )
    pr_analysis_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("pr_analyses.id", ondelete="CASCADE"), index=True, nullable=False
    )
    category: Mapped[str] = mapped_column(
        String(50), index=True, nullable=False
    )  # bug, security, performance, breaking_change, regression, missing_test
    severity: Mapped[str] = mapped_column(
        String(50), index=True, nullable=False
    )  # critical, high, medium, low, info
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    evidence: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    file_path: Mapped[str] = mapped_column(String(1024), index=True, nullable=False)
    start_line: Mapped[int] = mapped_column(Integer, nullable=False)
    end_line: Mapped[int] = mapped_column(Integer, nullable=False)
    suggestion: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # Legacy numeric column, kept for compatibility. Phase 5 does not fill it: model
    # self-reported confidence is not a calibrated probability (see confidence_label).
    confidence: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)

    # Phase 5
    kind: Mapped[str] = mapped_column(String(30), default="potential_risk", server_default="potential_risk",
                                      nullable=False)  # confirmed_issue, potential_risk
    confidence_label: Mapped[str] = mapped_column(String(10), default="low", server_default="low",
                                                  nullable=False)  # high, medium, low
    source: Mapped[str] = mapped_column(String(30), default="static_rule", server_default="static_rule",
                                        nullable=False)  # static_rule, llm, static_rule+llm
    rule_id: Mapped[Optional[str]] = mapped_column("rule_ref", String(100), nullable=True)  # label, not a UUID
    side: Mapped[str] = mapped_column(String(10), default="head", server_default="head", nullable=False)  # head, base
    commit_sha: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    symbol: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    # Stored as "hunk_ref": *_id columns are UUIDs by convention; this is a label like "H3".
    hunk_id: Mapped[Optional[str]] = mapped_column("hunk_ref", String(20), nullable=True)
    snippet: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    context_refs: Mapped[Optional[List[Dict[str, Any]]]] = mapped_column(JSON, nullable=True)
    fingerprint: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)

    # Relationships
    analysis: Mapped["PRAnalysis"] = relationship("PRAnalysis", back_populates="findings")

    __table_args__ = (
        Index("uq_findings_analysis_fingerprint", "pr_analysis_id", "fingerprint", unique=True),
        Index("ix_findings_analysis_severity", "pr_analysis_id", "severity"),
    )


class PRAnalysisFile(Base, TimestampMixin):
    """One changed file of an analysed PR (pinned to the analysis' base/head commits)."""

    __tablename__ = "pr_analysis_files"

    id: Mapped[uuid.UUID] = mapped_column(GUID(), primary_key=True, default=uuid.uuid4)
    pr_analysis_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("pr_analyses.id", ondelete="CASCADE"), index=True, nullable=False
    )
    path: Mapped[str] = mapped_column(String(1024), nullable=False)
    previous_path: Mapped[Optional[str]] = mapped_column(String(1024), nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False)  # added, modified, removed, renamed, ...
    language: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    is_test: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"), nullable=False)
    additions: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    deletions: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    head_blob_sha: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    analyzed: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"), nullable=False)
    skip_reason: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    changed_symbols: Mapped[Optional[List[Dict[str, Any]]]] = mapped_column(JSON, nullable=True)
    # Parsed hunks (secrets redacted, size-limited) for the report's diff viewer.
    hunks: Mapped[Optional[List[Dict[str, Any]]]] = mapped_column(JSON, nullable=True)
    patch_truncated: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"), nullable=False)

    analysis: Mapped["PRAnalysis"] = relationship("PRAnalysis", back_populates="files")

    __table_args__ = (
        Index("uq_pr_analysis_files_path", "pr_analysis_id", "path", unique=True),
    )


class ImpactRelationship(Base, TimestampMixin):
    __tablename__ = "impact_relationships"

    id: Mapped[uuid.UUID] = mapped_column(
        GUID(), primary_key=True, default=uuid.uuid4
    )
    pr_analysis_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("pr_analyses.id", ondelete="CASCADE"), index=True, nullable=False
    )
    source_symbol: Mapped[str] = mapped_column(String(255), nullable=False)
    source_file_path: Mapped[str] = mapped_column(String(1024), nullable=False)
    affected_symbol: Mapped[str] = mapped_column(String(255), nullable=False)
    affected_file_path: Mapped[str] = mapped_column(String(1024), nullable=False)
    impact_type: Mapped[str] = mapped_column(
        String(50), nullable=False
    )  # direct, indirect, breaking, potential, test
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # Phase 6: frozen graph evidence for this report (the repository graph moves on).
    depth: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    relationship_kind: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)  # CALLS, IMPORTS, ...
    resolution: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    confidence: Mapped[Optional[str]] = mapped_column(String(10), nullable=True)
    source_line: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    via: Mapped[Optional[Any]] = mapped_column(JSON, nullable=True)  # path steps from the change
    score: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    is_test: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"), nullable=False)
    affected_kind: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    graph_commit_sha: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    stale: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"), nullable=False)

    # Relationships
    analysis: Mapped["PRAnalysis"] = relationship("PRAnalysis", back_populates="impact_relationships")
