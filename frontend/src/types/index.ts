export interface SystemHealth {
  status: string;
  app: string;
  version: string;
  timestamp: string;
  environment: string;
  services: {
    [key: string]: {
      status: string;
      details?: string;
    };
  };
}

export interface ServiceStatus {
  status: 'ok' | 'unavailable';
  /** Present when unavailable: timeout | connection_failed | no_workers | broker_unavailable */
  reason?: string;
  latency_ms?: number;
  engine?: string;
  vector_extension?: string | null;
  count?: number;
}

export interface ReadinessCheck {
  ready: boolean;
  checks: {
    database?: boolean;
    redis?: boolean;
    [key: string]: boolean | undefined;
  };
  services?: {
    database?: ServiceStatus;
    redis?: ServiceStatus;
    workers?: ServiceStatus;
  };
  features?: {
    retrieval?: Record<string, 'implemented' | 'planned' | string>;
  };
}

export interface Repository {
  id: string;
  name: string;
  owner: string;
  full_name: string;
  default_branch: string;
  is_private: boolean;
  description?: string;
  is_indexed: boolean;
  indexing_status: 'unindexed' | 'pending' | 'indexing' | 'indexed' | 'failed';
  last_indexed_at?: string;
  last_indexed_commit?: string;
  total_files: number;
  total_chunks: number;
  created_at: string;
}

// ---------------------------------------------------------------- Phase 5: PR analysis

export type AnalysisStatus = 'pending' | 'running' | 'completed' | 'failed' | 'cancelled' | 'superseded';
export type FindingCategory = 'bug' | 'security' | 'performance' | 'breaking_change' | 'regression' | 'missing_test';
export type FindingSeverity = 'critical' | 'high' | 'medium' | 'low' | 'info';
export type FindingKind = 'confirmed_issue' | 'potential_risk';
export type RiskLevel = 'low' | 'medium' | 'high';

export interface FindingCounts {
  total: number;
  confirmed: number;
  potential: number;
  by_severity: Partial<Record<FindingSeverity, number>>;
  by_category: Partial<Record<FindingCategory, number>>;
}

export interface AnalysisSummary {
  id: string;
  status: AnalysisStatus;
  phase: string | null;
  progress: number;
  trigger: string;
  base_sha: string;
  head_sha: string;
  is_current: boolean;
  risk_level: RiskLevel | null;
  risk_score: number | null;
  total_findings: number;
  counts: FindingCounts | null;
  error_message: string | null;
  attempts: number;
  created_at: string;
  completed_at: string | null;
}

export interface PullRequest {
  id: string;
  repository_id: string;
  repository_full_name: string | null;
  pr_number: number;
  title: string;
  author_username: string;
  author_avatar_url: string | null;
  state: 'open' | 'closed' | 'merged';
  is_draft: boolean;
  base_branch: string;
  head_branch: string;
  base_sha: string;
  head_sha: string;
  head_repo_full_name: string | null;
  github_pr_url: string | null;
  additions: number | null;
  deletions: number | null;
  changed_files: number | null;
  github_updated_at: string | null;
  created_at: string;
  latest_analysis: AnalysisSummary | null;
  active_analysis: AnalysisSummary | null;
}

export interface PullRequestDetail extends PullRequest {
  description: string | null;
  analyses: AnalysisSummary[];
}

export interface PullRequestList {
  items: PullRequest[];
  total: number;
  repository_indexed: boolean;
  last_indexed_commit: string | null;
}

export interface SyncResult {
  synced: number;
  created: number;
  updated: number;
  superseded: number;
}

export interface ChangedSymbol {
  name: string;
  kind: string;
  change: 'added' | 'modified' | 'removed';
  side: 'head' | 'base';
  start_line: number;
  end_line: number;
  signature: string | null;
  is_public: boolean;
}

export interface AnalysisFile {
  path: string;
  previous_path: string | null;
  status: string;
  language: string | null;
  is_test: boolean;
  additions: number;
  deletions: number;
  analyzed: boolean;
  skip_reason: string | null;
  patch_truncated: boolean;
  changed_symbols: ChangedSymbol[] | null;
  hunk_count: number;
}

export interface DiffLine {
  kind: 'add' | 'del' | 'ctx';
  old: number | null;
  new: number | null;
  text: string;
}

export interface DiffHunk {
  id: string;
  header: string;
  section: string;
  lines: DiffLine[];
}

export interface FileHunks {
  path: string;
  status: string;
  hunks: DiffHunk[];
  redacted: boolean;
}

export interface Impact {
  source_symbol: string;
  source_file_path: string;
  affected_symbol: string;
  affected_file_path: string;
  impact_type: string; // direct | indirect | breaking | potential | test
  description?: string | null;
  // Phase 6: dependency-graph evidence frozen with the analysis (null for import-only rows).
  depth?: number | null;
  relationship_kind?: string | null;
  resolution?: string | null;
  confidence?: string | null;
  source_line?: number | null;
  via?: { source: string; target: string; relationship: string; resolution: string; file_path?: string | null; line?: number | null }[] | null;
  score?: number | null;
  is_test?: boolean;
  affected_kind?: string | null;
  graph_commit_sha?: string | null;
  stale?: boolean;
}

export interface GraphEvidenceStats {
  used: boolean;
  fallback: string | null;
  reason: string | null;
  commit: string | null;
  confidence: 'current' | 'stale' | 'unavailable';
  stale_files: string[];
  call_sites: number;
  possible_call_sites: number;
  indirect_dependents: number;
  tests_reaching: number;
  /** Tests reached only through inferred / ambiguous paths (absent on older reports). */
  possible_tests_reaching?: number;
  untested_callers: number;
  truncated: boolean;
  /** Phase 7 (absent on older reports): the indexed commit, whether the graph lagged it,
   *  and whether indexing of a newer commit was queued or running during the analysis. */
  index_commit?: string | null;
  graph_behind_index?: boolean;
  indexing_pending?: boolean;
}

export interface CategoryStatus {
  status: 'completed' | 'skipped' | 'failed' | 'not_run';
  reason?: string;
  [key: string]: unknown;
}

export interface RiskFactor {
  name: string;
  points: number;
  detail: string;
}

export interface AnalysisStats {
  files?: { total: number; analyzed: number; skipped: Record<string, number>; listing_source: string; truncated: boolean };
  categories?: Record<string, CategoryStatus>;
  risk_factors?: RiskFactor[];
  regression_explanation?: string | null;
  rejected_ai_findings_total?: number;
  dropped_by_limits?: number;
  tests?: { status?: string; reason?: string };
  ai?: { enabled: boolean; disabled_reason: string | null; model: string | null };
  index?: { indexed: boolean; commit: string | null; matches_merge_base: boolean };
  graph?: GraphEvidenceStats;
  duration_seconds?: number;
}

export interface AnalysisReport extends AnalysisSummary {
  pull_request_id: string;
  repository_id: string;
  pr_number: number;
  pr_title: string;
  summary: string | null;
  summary_source: 'llm' | 'deterministic' | null;
  merge_base_sha: string | null;
  index_commit_sha: string | null;
  stats: AnalysisStats | null;
  started_at: string | null;
  files: AnalysisFile[];
  impacts: Impact[];
  current_head_sha: string;
  superseded_by_newer_commits: boolean;
}

export interface Finding {
  id: string;
  category: FindingCategory;
  severity: FindingSeverity;
  kind: FindingKind;
  confidence_label: 'high' | 'medium' | 'low';
  source: string;
  rule_id: string | null;
  title: string;
  description: string;
  suggestion: string | null;
  file_path: string;
  side: 'head' | 'base';
  start_line: number;
  end_line: number;
  commit_sha: string | null;
  symbol: string | null;
  hunk_id: string | null;
  snippet: string | null;
  evidence: string | null;
}

export interface AnalysisRequestResult {
  analysis: AnalysisSummary;
  created: boolean;
  dispatched: boolean;
}

export interface HistoryItem extends AnalysisSummary {
  pull_request_id: string;
  repository_id: string;
  repository_full_name: string;
  pr_number: number;
  pr_title: string;
}

export interface AnalysisHistory {
  items: HistoryItem[];
  total: number;
}

export interface CurrentUser {
  id?: string;
  username: string;
  email?: string | null;
  avatar_url?: string | null;
  is_active: boolean;
}

export interface CurrentUserResponse {
  authenticated: boolean;
  user: CurrentUser;
}

export interface Installation {
  id: string;
  installation_id: number;
  account_login: string;
  account_type: 'User' | 'Organization';
  created_at: string;
}

export interface InstallationList {
  installations: Installation[];
  install_url?: string | null;
}

export interface InstallationRepository {
  github_repo_id: number;
  name: string;
  owner: string;
  full_name: string;
  default_branch: string;
  is_private: boolean;
  description?: string | null;
  html_url?: string | null;
  connected_repository_id?: string | null;
}

export type IndexingJobStatus = 'queued' | 'running' | 'succeeded' | 'failed' | 'superseded';

/** How a run treated the repository (Phase 7); null for runs recorded before it. */
export type IndexingMode = 'initial' | 'incremental' | 'full' | 'noop' | 'superseded';

export interface IndexingJob {
  id: string;
  repository_id: string;
  status: IndexingJobStatus;
  trigger: string;
  phase?: string | null;
  progress: number;
  commit_sha?: string | null;
  base_commit_sha?: string | null;
  requested_ref?: string | null;
  force_full: boolean;
  mode?: IndexingMode | null;
  superseded_by_id?: string | null;
  duration_ms?: number | null;
  attempts: number;
  files_total: number;
  files_changed: number;
  files_processed: number;
  files_indexed: number;
  files_skipped: number;
  files_failed: number;
  files_deleted: number;
  chunks_total: number;
  embeddings_created: number;
  embeddings_reused: number;
  stats?: Record<string, unknown> | null;
  error_message?: string | null;
  next_retry_at?: string | null;
  started_at?: string | null;
  finished_at?: string | null;
  created_at: string;
  updated_at: string;
}

export interface IndexingStatus {
  repository_id: string;
  indexing_status: Repository['indexing_status'];
  is_indexed: boolean;
  last_indexed_commit?: string | null;
  last_indexed_at?: string | null;
  total_files: number;
  total_chunks: number;
  embeddings_enabled: boolean;
  active_job?: IndexingJob | null;
  latest_job?: IndexingJob | null;
  indexed_ref?: string | null;
  target_commit_sha?: string | null;
  target_ref?: string | null;
  target_requested_at?: string | null;
  graph_commit_sha?: string | null;
  graph_status?: string | null;
  last_successful_job?: IndexingJob | null;
}

export interface IndexedFileInfo {
  id: string;
  file_path: string;
  language: string;
  size_bytes: number;
  line_count: number;
  has_parse_errors: boolean;
  commit_sha?: string | null;
  chunk_count: number;
}

export interface ChunkInfo {
  id: string;
  chunk_type: string;
  symbol_name?: string | null;
  qualified_name?: string | null;
  parent_symbol?: string | null;
  start_line: number;
  end_line: number;
  start_byte: number;
  end_byte: number;
  token_count: number;
  part_index: number;
  part_count: number;
  has_embedding: boolean;
  commit_sha: string;
  content: string;
}

// ---------------------------------------------------------------- AI Codebase Chat

/** A citation resolved by the backend from a retrieved, persisted code chunk. */
export interface Citation {
  source_id: string;
  chunk_id: string;
  file_path: string;
  start_line: number;
  end_line: number;
  chunk_start_line: number;
  chunk_end_line: number;
  symbol?: string | null;
  symbol_type?: string | null;
  commit_sha?: string | null;
  snippet: string;
  note?: string;
}

export type EvidenceLevel = 'sufficient' | 'partial' | 'insufficient';

export interface ChatMessage {
  id: string;
  conversation_id: string;
  role: 'user' | 'assistant';
  content: string;
  citations: Citation[];
  commit_sha?: string | null;
  evidence?: EvidenceLevel | null;
  relevant_files: string[];
  relationships?: string | null;
  retrieval?: Record<string, any> | null;
  created_at: string;
}

export interface ConversationSummary {
  id: string;
  repository_id: string;
  title: string;
  message_count: number;
  created_at: string;
  updated_at: string;
}

export interface ConversationDetail extends ConversationSummary {
  repository_full_name: string;
  messages: ChatMessage[];
}

export interface ChatTurn {
  conversation: ConversationSummary;
  user_message: ChatMessage;
  assistant_message: ChatMessage;
}

export interface SourceFile {
  file_id: string;
  file_path: string;
  language: string;
  commit_sha?: string | null;
  line_count: number;
  content: string;
  chunks: { chunk_id: string; start_line: number; end_line: number; symbol?: string | null; chunk_type: string }[];
}

// ---------------------------------------------------------------- dependency graph (Phase 6)

export type GraphStatus = 'none' | 'ready' | 'needs_rebuild' | 'building' | 'stale';
export type EdgeResolution = 'resolved' | 'inferred' | 'ambiguous' | 'unresolved' | 'external' | 'dynamic';

export interface GraphNodeData {
  key: string;
  kind: string; // file | module | function | method | class | interface | ...
  label: string;
  file_path?: string | null;
  qualified_name?: string | null;
  module?: string | null;
  language?: string | null;
  start_line?: number | null;
  end_line?: number | null;
  signature?: string | null;
  is_test: boolean;
  is_exported: boolean;
  fan_in?: number | null;
  fan_out?: number | null;
  member_count?: number | null;
}

export interface GraphEdgeData {
  id: string;
  source: string;
  target: string;
  type: string; // IMPORTS | REEXPORTS | CALLS | INHERITS | IMPLEMENTS | CONTAINS | DEPENDS_ON
  resolution: EdgeResolution;
  confidence?: string | null;
  possible: boolean;
  count: number;
  line?: number | null;
  candidates?: string[] | null;
}

export interface GraphStatusInfo {
  repository_id: string;
  status: GraphStatus;
  stored_status: string;
  is_current: boolean;
  graph_commit_sha?: string | null;
  last_indexed_commit?: string | null;
  graph_version?: number | null;
  current_version: number;
  built_at?: string | null;
  stats?: {
    files?: number;
    symbols?: number;
    test_files?: number;
    edges?: Record<string, Record<string, number>>;
    import_cycles?: string[][];
    central_files?: { path: string; dependents: number }[];
    mode?: string;
  } | null;
  active_job?: { id: string; status: string; trigger: string; progress: number } | null;
  message: string;
}

export interface Subgraph {
  graph_commit_sha?: string | null;
  graph_status: string;
  center?: string | null;
  nodes: GraphNodeData[];
  edges: GraphEdgeData[];
  truncated: boolean;
  hidden: Record<string, number>;
}

export interface GraphOverview extends Subgraph {
  level: string;
  total_files: number;
  cycles: string[][];
}

export interface GraphSearchResult {
  graph_commit_sha?: string | null;
  graph_status: string;
  items: GraphNodeData[];
  total: number;
  offset: number;
  limit: number;
}

export interface GraphRelation {
  node?: GraphNodeData | null;
  target_name?: string | null;
  relationship: string;
  resolution: EdgeResolution;
  confidence?: string | null;
  possible: boolean;
  call_form?: string | null;
  file_path?: string | null;
  line?: number | null;
  column?: number | null;
  depth: number;
  candidates?: string[] | null;
  explanation?: string | null;
}

export interface GraphRelations {
  graph_commit_sha?: string | null;
  graph_status: string;
  node: GraphNodeData;
  items: GraphRelation[];
  total: number;
  offset: number;
  limit: number;
  truncated: boolean;
}

export interface ImpactStep {
  source: string;
  target: string;
  relationship: string;
  resolution: string;
  file_path?: string | null;
  line?: number | null;
  name?: string | null;
}

export interface ImpactItem {
  node: GraphNodeData;
  depth: number;
  direct: boolean;
  score: number;
  relationship: string;
  resolution: string;
  possible: boolean;
  via: ImpactStep[];
  explanation: string;
  test_relation?: string | null;
}

export interface ImpactGroup {
  key: string;
  label: string;
  count: number;
  direct: number;
  min_depth: number;
}

export interface ImpactResult {
  graph_commit_sha?: string | null;
  graph_status: string;
  targets: GraphNodeData[];
  items: ImpactItem[];
  tests: ImpactItem[];
  files: ImpactGroup[];
  modules: ImpactGroup[];
  classes: ImpactGroup[];
  cycles: string[][];
  truncated: boolean;
  counts: Record<string, number>;
  limits: Record<string, number>;
}

export interface ImpactTargetInput {
  file_path: string;
  qualified_name?: string | null;
}
