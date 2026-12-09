import React from 'react';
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

const pill = 'inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-medium border whitespace-nowrap';

const SEVERITY_STYLE: Record<FindingSeverity, string> = {
  critical: 'bg-rose-500/15 text-rose-300 border-rose-500/30',
  high: 'bg-orange-500/15 text-orange-300 border-orange-500/30',
  medium: 'bg-amber-500/15 text-amber-300 border-amber-500/30',
  low: 'bg-sky-500/15 text-sky-300 border-sky-500/30',
  info: 'bg-slate-500/15 text-slate-300 border-slate-500/30',
};

export const SeverityBadge: React.FC<{ severity: FindingSeverity }> = ({ severity }) => (
  <span className={`${pill} ${SEVERITY_STYLE[severity] ?? SEVERITY_STYLE.info}`}>{severity}</span>
);

export const KindBadge: React.FC<{ kind: FindingKind }> = ({ kind }) =>
  kind === 'confirmed_issue' ? (
    <span className={`${pill} bg-rose-500/10 text-rose-200 border-rose-500/30`}>Confirmed</span>
  ) : (
    <span className={`${pill} bg-slate-500/10 text-slate-300 border-slate-600`}>Potential risk</span>
  );

const RISK_STYLE: Record<RiskLevel, string> = {
  high: 'bg-rose-500/15 text-rose-300 border-rose-500/30',
  medium: 'bg-amber-500/15 text-amber-300 border-amber-500/30',
  low: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30',
};

export const RiskBadge: React.FC<{ level: RiskLevel | null; score?: number | null }> = ({ level, score }) =>
  level ? (
    <span className={`${pill} ${RISK_STYLE[level]}`} title="Risk score (0–100), explained in the report">
      {level} risk{score !== null && score !== undefined ? ` · ${score}` : ''}
    </span>
  ) : null;

const STATUS_STYLE: Record<AnalysisStatus, string> = {
  pending: 'bg-slate-500/15 text-slate-300 border-slate-600',
  running: 'bg-blue-500/15 text-blue-300 border-blue-500/30',
  completed: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30',
  failed: 'bg-rose-500/15 text-rose-300 border-rose-500/30',
  cancelled: 'bg-slate-500/15 text-slate-400 border-slate-600',
  superseded: 'bg-slate-500/15 text-slate-400 border-slate-600',
};

const STATUS_LABEL: Record<AnalysisStatus, string> = {
  pending: 'Queued', running: 'Analysing', completed: 'Analysed', failed: 'Failed', cancelled: 'Cancelled',
  superseded: 'Superseded',
};

export const StatusBadge: React.FC<{ status: AnalysisStatus }> = ({ status }) => (
  <span className={`${pill} ${STATUS_STYLE[status]}`}>{STATUS_LABEL[status] ?? status}</span>
);

export const shortSha = (sha?: string | null) => (sha ? sha.slice(0, 7) : '—');

export function formatDate(value?: string | null): string {
  if (!value) return '—';
  const d = new Date(value);
  return Number.isNaN(d.getTime()) ? '—' : d.toLocaleString();
}
