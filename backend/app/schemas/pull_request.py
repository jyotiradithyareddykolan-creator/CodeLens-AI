import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field


class FindingSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    category: str
    severity: str
    kind: str
    confidence_label: str
    source: str
    rule_id: Optional[str] = None
    title: str
    description: str
    suggestion: Optional[str] = None
    file_path: str
    side: str
    start_line: int
    end_line: int
    commit_sha: Optional[str] = None
    symbol: Optional[str] = None
    hunk_id: Optional[str] = None
    snippet: Optional[str] = None
    evidence: Optional[str] = None
    context_refs: Optional[List[Dict[str, Any]]] = None


class FindingCounts(BaseModel):
    total: int = 0
    confirmed: int = 0
    potential: int = 0
    by_severity: Dict[str, int] = Field(default_factory=dict)
    by_category: Dict[str, int] = Field(default_factory=dict)


class AnalysisSummary(BaseModel):
    """Compact analysis state for lists."""

    id: uuid.UUID
    status: str
    phase: Optional[str] = None
    progress: int = 0
    trigger: str
    base_sha: str
    head_sha: str
    is_current: bool
    risk_level: Optional[str] = None
    risk_score: Optional[int] = None
    total_findings: int = 0
    counts: Optional[FindingCounts] = None
    error_message: Optional[str] = None
    attempts: int = 0
    created_at: datetime
    completed_at: Optional[datetime] = None


class PullRequestResponse(BaseModel):
    id: uuid.UUID
    repository_id: uuid.UUID
    repository_full_name: Optional[str] = None
    pr_number: int
    title: str
    author_username: str
    author_avatar_url: Optional[str] = None
    state: str
    is_draft: bool
    base_branch: str
    head_branch: str
    base_sha: str
    head_sha: str
    head_repo_full_name: Optional[str] = None
    github_pr_url: Optional[str] = None
    additions: Optional[int] = None
    deletions: Optional[int] = None
    changed_files: Optional[int] = None
    github_updated_at: Optional[datetime] = None
    created_at: datetime
    latest_analysis: Optional[AnalysisSummary] = None
    active_analysis: Optional[AnalysisSummary] = None


class PullRequestDetailResponse(PullRequestResponse):
    description: Optional[str] = None
    analyses: List[AnalysisSummary] = Field(default_factory=list)


class PullRequestListResponse(BaseModel):
    items: List[PullRequestResponse]
    total: int
    repository_indexed: bool
    last_indexed_commit: Optional[str] = None


class SyncResponse(BaseModel):
    synced: int
    created: int
    updated: int
    superseded: int


class AnalysisFileResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    path: str
    previous_path: Optional[str] = None
    status: str
    language: Optional[str] = None
    is_test: bool
    additions: int
    deletions: int
    analyzed: bool
    skip_reason: Optional[str] = None
    patch_truncated: bool = False
    changed_symbols: Optional[List[Dict[str, Any]]] = None
    hunk_count: int = 0


class AnalysisFileHunksResponse(BaseModel):
    path: str
    status: str
    hunks: List[Dict[str, Any]]
    redacted: bool


class ImpactResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    source_symbol: str
    source_file_path: str
    affected_symbol: str
    affected_file_path: str
    impact_type: str
    description: Optional[str] = None
    # Phase 6: graph evidence frozen with the analysis (None for import-only rows).
    depth: Optional[int] = None
    relationship_kind: Optional[str] = None
    resolution: Optional[str] = None
    confidence: Optional[str] = None
    source_line: Optional[int] = None
    via: Optional[List[Dict[str, Any]]] = None
    score: Optional[float] = None
    is_test: bool = False
    affected_kind: Optional[str] = None
    graph_commit_sha: Optional[str] = None
    stale: bool = False


class AnalysisResponse(AnalysisSummary):
    pull_request_id: uuid.UUID
    repository_id: uuid.UUID
    pr_number: int
    pr_title: str
    summary: Optional[str] = None
    summary_source: Optional[str] = None
    merge_base_sha: Optional[str] = None
    index_commit_sha: Optional[str] = None
    stats: Optional[Dict[str, Any]] = None
    started_at: Optional[datetime] = None
    files: List[AnalysisFileResponse] = Field(default_factory=list)
    impacts: List[ImpactResponse] = Field(default_factory=list)
    current_head_sha: str
    superseded_by_newer_commits: bool


class AnalysisRequest(BaseModel):
    force: bool = False


class AnalysisRequestResponse(BaseModel):
    analysis: AnalysisSummary
    created: bool
    dispatched: bool


class HistoryItem(AnalysisSummary):
    pull_request_id: uuid.UUID
    repository_id: uuid.UUID
    repository_full_name: str
    pr_number: int
    pr_title: str


class HistoryResponse(BaseModel):
    items: List[HistoryItem]
    total: int
