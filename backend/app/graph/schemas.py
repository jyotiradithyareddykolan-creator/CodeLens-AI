"""API schemas of the dependency graph (Phase 6, M3).

Node keys are stable across re-indexing: ``path`` for a file, ``path::qualified_name``
for a symbol and ``module:<directory>`` for a directory cluster.
"""

from datetime import datetime
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field

NodeKind = str  # file | module | function | method | class | interface | type_alias | enum | namespace


class GraphNode(BaseModel):
    key: str
    kind: NodeKind
    label: str
    file_path: Optional[str] = None
    qualified_name: Optional[str] = None
    module: Optional[str] = None
    language: Optional[str] = None
    start_line: Optional[int] = None
    end_line: Optional[int] = None
    signature: Optional[str] = None
    is_test: bool = False
    is_exported: bool = False
    fan_in: Optional[int] = None
    fan_out: Optional[int] = None
    member_count: Optional[int] = None  # module clusters: files inside


class GraphEdge(BaseModel):
    id: str
    source: str
    target: str
    type: str  # IMPORTS | REEXPORTS | CALLS | INHERITS | IMPLEMENTS | CONTAINS | DEPENDS_ON
    resolution: str = "resolved"
    confidence: Optional[str] = None
    possible: bool = False  # inferred / ambiguous: shown as a possible relationship
    count: int = 1
    line: Optional[int] = None
    candidates: Optional[List[str]] = None


class GraphStatusResponse(BaseModel):
    repository_id: str
    status: Literal["none", "ready", "needs_rebuild", "building", "stale"]
    stored_status: str
    is_current: bool
    graph_commit_sha: Optional[str] = None
    last_indexed_commit: Optional[str] = None
    graph_version: Optional[int] = None
    current_version: int
    built_at: Optional[datetime] = None
    stats: Optional[Dict[str, Any]] = None
    active_job: Optional[Dict[str, Any]] = None
    message: str


class SubgraphResponse(BaseModel):
    graph_commit_sha: Optional[str] = None
    graph_status: str
    center: Optional[str] = None
    nodes: List[GraphNode] = Field(default_factory=list)
    edges: List[GraphEdge] = Field(default_factory=list)
    truncated: bool = False
    # Relationships not drawn as edges (unresolved / external / dynamic) by state.
    hidden: Dict[str, int] = Field(default_factory=dict)


class OverviewResponse(SubgraphResponse):
    level: str
    total_files: int = 0
    cycles: List[List[str]] = Field(default_factory=list)


class SearchResponse(BaseModel):
    graph_commit_sha: Optional[str] = None
    graph_status: str
    items: List[GraphNode]
    total: int
    offset: int
    limit: int


class Relation(BaseModel):
    """One caller / callee / dependent relationship."""

    node: Optional[GraphNode] = None  # None for unresolved / external targets
    target_name: Optional[str] = None  # callee as written
    relationship: str
    resolution: str
    confidence: Optional[str] = None
    possible: bool = False
    call_form: Optional[str] = None
    file_path: Optional[str] = None  # where the relationship is written
    line: Optional[int] = None
    column: Optional[int] = None
    depth: int = 1
    candidates: Optional[List[str]] = None
    explanation: Optional[str] = None


class RelationsResponse(BaseModel):
    graph_commit_sha: Optional[str] = None
    graph_status: str
    node: GraphNode
    items: List[Relation]
    total: int
    offset: int
    limit: int
    truncated: bool = False


class ImpactTarget(BaseModel):
    file_path: str = Field(..., min_length=1, max_length=1024)
    qualified_name: Optional[str] = Field(None, min_length=1, max_length=512)


class ImpactRequest(BaseModel):
    targets: List[ImpactTarget] = Field(..., min_length=1, max_length=20)
    depth: int = Field(3, ge=1, le=6)
    include_possible: bool = True
    include_tests: bool = True


class ImpactStep(BaseModel):
    source: str
    target: str
    relationship: str
    resolution: str
    file_path: Optional[str] = None
    line: Optional[int] = None
    name: Optional[str] = None  # imported name, for import steps


class ImpactItem(BaseModel):
    node: GraphNode
    depth: int
    direct: bool
    score: float
    relationship: str
    resolution: str
    possible: bool
    via: List[ImpactStep]
    explanation: str
    test_relation: Optional[str] = None  # direct | indirect | imports_module (tests only)


class ImpactGroup(BaseModel):
    key: str
    label: str
    count: int
    direct: int = 0
    min_depth: int = 1


class ImpactResponse(BaseModel):
    graph_commit_sha: Optional[str] = None
    graph_status: str
    targets: List[GraphNode]
    items: List[ImpactItem]
    tests: List[ImpactItem]
    files: List[ImpactGroup]
    modules: List[ImpactGroup]
    classes: List[ImpactGroup]
    cycles: List[List[str]]
    truncated: bool
    counts: Dict[str, int]
    limits: Dict[str, int]


class UnresolvedItem(BaseModel):
    file_path: str
    caller: str
    target_name: str
    relationship: str
    resolution: str
    call_form: Optional[str] = None
    line: Optional[int] = None
    column: Optional[int] = None
    candidates: Optional[List[str]] = None
    target_path: Optional[str] = None


class UnresolvedResponse(BaseModel):
    graph_commit_sha: Optional[str] = None
    graph_status: str
    items: List[UnresolvedItem]
    total: int
    counts: Dict[str, int]
    offset: int
    limit: int
