import React from 'react';
import { CircleAlert, CircleDashed } from 'lucide-react';
import { AnalysisStatus, AnalysisSummary, FindingCategory, FindingKind, FindingSeverity, RiskLevel } from '../../types';

export const CATEGORIES: { id: FindingCategory; label: string }[] = [
  { id: 'bug', label: 'Bugs' },
  { id: 'security', label: 'Security' },
  { id: 'performance', label: 'Performance' },
  { id: 'breaking_change', label: 'Breaking changes' },
  { id: 'regression', label: 'Regression risk' },
  { id: 'missing_test', label: 'Missing tests' },
];

export const CATEGORY_LABEL: Record<string, string> = Object.fromEntries(CATEGORIES.map((c) => [c.id, c.label]));

export const SEVERITIES: FindingSeverity[] = ['critical', 'high', 'medium', 'low', 'info'];

export const PHASE_LABEL: Record<string, string> = {
  checking_head: 'Checking the pull request',
  fetching_changes: 'Reading the diff',
  mapping_symbols: 'Mapping changed symbols',
  static_checks: 'Running static checks',
  gathering_context: 'Gathering repository context',
  reviewing: 'AI reviewers running',
  review_impact: 'Explaining impact',
  validating: 'Validating findings',
  checking_tests: 'Checking tests',
  scoring_risk: 'Scoring risk',
  summarizing: 'Writing the summary',
  rechecking_head: 'Re-checking the head commit',
  saving: 'Saving the report',
};

export const SKIP_REASON_LABEL: Record<string, string> = {
  sensitive_filename: 'Sensitive file — content hidden',
  excluded_directory: 'Excluded directory',
  excluded_pattern: 'Generated or vendored file',
  unsupported_language: 'Language not analysed',
  binary_or_generated: 'Binary or generated content',
  no_patch: 'No textual diff (binary or too large)',
  renamed_only: 'Renamed without changes',
  file_limit: 'Over the file limit',
  patch_truncated: 'Diff truncated — partially analysed',
  too_large: 'File too large',
};

export const ACTIVE: AnalysisStatus[] = ['pending', 'running'];
export const isActive = (a?: AnalysisSummary | null) => Boolean(a && ACTIVE.includes(a.status));

const SEVERITY_STYLE: Record<FindingSeverity, string> = {
  critical: 'badge-bad',
  high: 'badge-bad',
  medium: 'badge-warn',
  low: 'badge-info',
  info: '',
};

export const SeverityBadge: React.FC<{ severity: FindingSeverity }> = ({ severity }) => (
  <span className={`badge capitalize ${SEVERITY_STYLE[severity] ?? ''}`}>
    <span className="badge-dot" />
    {severity}
  </span>
);

export const KindBadge: React.FC<{ kind: FindingKind }> = ({ kind }) =>
  kind === 'confirmed_issue' ? (
    <span className="inline-flex items-center gap-1 text-xs font-medium text-bad">
      <CircleAlert className="h-3.5 w-3.5" strokeWidth={2} />Confirmed
    </span>
  ) : (
    <span className="inline-flex items-center gap-1 text-xs text-ink-muted">
      <CircleDashed className="h-3.5 w-3.5" strokeWidth={1.75} />Potential risk
    </span>
  );

const RISK_STYLE: Record<RiskLevel, string> = {
  high: 'badge-bad',
  medium: 'badge-warn',
  low: 'badge-ok',
};

export const RiskBadge: React.FC<{ level: RiskLevel | null; score?: number | null }> = ({ level, score }) =>
  level ? (
    <span className={`badge num ${RISK_STYLE[level]}`} title="Risk score (0–100), explained in the report">
      {level} risk{score !== null && score !== undefined ? ` · ${score}` : ''}
    </span>
  ) : null;

const STATUS_STYLE: Record<AnalysisStatus, string> = {
  pending: '',
  running: 'badge-info',
  completed: 'badge-ok',
  failed: 'badge-bad',
  cancelled: 'text-ink-muted',
  superseded: 'text-ink-muted',
};

const STATUS_LABEL: Record<AnalysisStatus, string> = {
  pending: 'Queued', running: 'Analysing', completed: 'Analysed', failed: 'Failed', cancelled: 'Cancelled',
  superseded: 'Superseded',
};

export const StatusBadge: React.FC<{ status: AnalysisStatus }> = ({ status }) => (
  <span className={`badge ${STATUS_STYLE[status]}`}>
    {status === 'running' ? <span className="badge-dot animate-pulse" /> : <span className="badge-dot" />}
    {STATUS_LABEL[status] ?? status}
  </span>
);

export const shortSha = (sha?: string | null) => (sha ? sha.slice(0, 7) : '—');

export function formatDate(value?: string | null): string {
  if (!value) return '—';
  const d = new Date(value);
  return Number.isNaN(d.getTime()) ? '—' : d.toLocaleString();
}
