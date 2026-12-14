import React, { useEffect, useMemo, useState } from 'react';
import { Link, useParams, useSearchParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { AlertCircle, AlertTriangle, ArrowLeft, ExternalLink, FileCode2, Loader2, Play, RotateCcw, XCircle } from 'lucide-react';
import { apiErrorMessage, pullRequestApi } from '../services/api';
import { AnalysisReport, AnalysisSummary, Finding, FindingCategory, FindingKind, FindingSeverity } from '../types';
import { Markdown } from '../components/chat/Markdown';
import { DiffViewer } from '../components/pull-requests/DiffViewer';
import { FindingCard } from '../components/pull-requests/FindingCard';
import { PRImpactPanel } from '../components/pull-requests/PRImpactPanel';
import {
  CATEGORIES, CATEGORY_LABEL, PHASE_LABEL, SEVERITIES, SKIP_REASON_LABEL, StatusBadge, formatDate, isActive, shortSha,
} from '../components/pull-requests/labels';
import { POLL_INTERVAL_MS } from './PullRequestsPage';

const CATEGORY_STATUS_TEXT: Record<string, string> = {
  failed: 'could not be analysed',
  not_run: 'was not analysed',
};

const ProgressPanel: React.FC<{ analysis: AnalysisSummary; onCancel: () => void; cancelling: boolean }> = ({ analysis, onCancel, cancelling }) => (
  <div className="panel space-y-3 px-4 py-3.5" data-testid="progress">
    <div className="flex items-center justify-between gap-3">
      <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1 text-sm">
        <Loader2 className="h-4 w-4 animate-spin text-info" />
        <span className="font-medium text-ink">
          {analysis.status === 'pending' ? 'Queued — waiting for a worker' : PHASE_LABEL[analysis.phase ?? ''] ?? 'Analysing'}
        </span>
        <span className="text-xs text-ink-muted">commit <code className="font-mono">{shortSha(analysis.head_sha)}</code></span>
        {analysis.attempts > 1 && <span className="text-xs text-ink-muted">attempt {analysis.attempts}</span>}
      </div>
      <button type="button" onClick={onCancel} disabled={cancelling} className="btn btn-secondary btn-sm">
        <XCircle /> Cancel
      </button>
    </div>
    <div className="h-1 overflow-hidden rounded-full bg-raised" role="progressbar" aria-valuenow={analysis.progress} aria-valuemin={0} aria-valuemax={100}>
      <div className="h-full rounded-full bg-info transition-[width] duration-500" style={{ width: `${Math.max(3, analysis.progress)}%` }} />
    </div>
    {analysis.error_message && <p className="text-xs text-warn">{analysis.error_message}</p>}
  </div>
);

const FileExplorer: React.FC<{ report: AnalysisReport; findings: Finding[]; selected: string | null; onSelect: (path: string) => void }> = ({
  report, findings, selected, onSelect,
}) => {
  const perFile = useMemo(() => {
    const m = new Map<string, number>();
    findings.forEach((f) => m.set(f.file_path, (m.get(f.file_path) ?? 0) + 1));
    return m;
  }, [findings]);
  const file = report.files.find((f) => f.path === selected) ?? null;
  const hunks = useQuery({
    queryKey: ['pr-hunks', report.id, selected],
    queryFn: () => pullRequestApi.hunks(report.id, selected as string),
    enabled: Boolean(selected),
  });
  const highlights = findings.filter((f) => f.file_path === selected).map((f) => ({ side: f.side, start: f.start_line, end: f.end_line }));
  return (
    <div className="grid grid-cols-1 gap-4 lg:grid-cols-[18rem_1fr]">
      <ul className="max-h-[32rem] divide-y divide-line/70 overflow-y-auto rounded-lg border border-line bg-surface" aria-label="Changed files">
        {report.files.map((f) => (
          <li key={f.path}>
            <button type="button" onClick={() => onSelect(f.path)}
              aria-current={selected === f.path ? 'true' : undefined}
              className={`w-full space-y-1 px-3 py-2 text-left text-xs transition-colors ${selected === f.path ? 'bg-raised shadow-[inset_2px_0_0_rgb(var(--c-accent))]' : 'hover:bg-raised/60'}`}>
              <div className="flex items-start gap-1.5 break-all font-mono text-[12px] text-ink-soft">
                <FileCode2 className="mt-0.5 h-3 w-3 shrink-0 text-ink-faint" />{f.path}
              </div>
              <div className="num flex flex-wrap gap-x-2 pl-[18px] text-2xs text-ink-faint">
                <span>{f.status}</span>
                <span className="text-ok">+{f.additions}</span>
                <span className="text-bad">-{f.deletions}</span>
                {f.is_test && <span>test</span>}
                {(perFile.get(f.path) ?? 0) > 0 && <span className="text-warn">{perFile.get(f.path)} finding(s)</span>}
              </div>
              {f.skip_reason && <div className="pl-[18px] text-2xs text-ink-faint">{SKIP_REASON_LABEL[f.skip_reason] ?? f.skip_reason}</div>}
            </button>
          </li>
        ))}
      </ul>
      <div className="min-w-0 space-y-3">
        {!file ? (
          <p className="p-4 text-sm text-ink-muted">Select a file to see its diff.</p>
        ) : (
          <>
            <div className="break-all font-mono text-[12.5px] text-ink">
              {file.previous_path && file.previous_path !== file.path ? `${file.previous_path} → ` : ''}{file.path}
            </div>
            {file.changed_symbols && file.changed_symbols.length > 0 && (
              <div className="flex flex-wrap gap-1.5">
                {file.changed_symbols.map((s) => (
                  <span key={`${s.name}-${s.change}-${s.side}`} className="code-chip text-2xs">
                    {s.change} {s.name}
                  </span>
                ))}
              </div>
            )}
            {hunks.isLoading ? (
              <div className="flex items-center gap-2 text-sm text-ink-muted"><Loader2 className="h-3.5 w-3.5 animate-spin" /> Loading diff…</div>
            ) : hunks.isError ? (
              <p className="text-sm text-bad">{apiErrorMessage(hunks.error, 'Could not load the diff.')}</p>
            ) : hunks.data?.redacted ? (
              <p className="text-sm text-ink-muted">This file looks sensitive, so its content is never stored or shown.</p>
            ) : (
              <DiffViewer hunks={hunks.data?.hunks ?? []} highlights={highlights} />
            )}
          </>
        )}
      </div>
    </div>
  );
};

export const PullRequestReportPage: React.FC = () => {
  const { prId = '' } = useParams();
  const [params, setParams] = useSearchParams();
  const queryClient = useQueryClient();
  const [category, setCategory] = useState<FindingCategory | 'all'>('all');
  const [severity, setSeverity] = useState<FindingSeverity | ''>('');
  const [kind, setKind] = useState<FindingKind | ''>('');
  const [selectedFile, setSelectedFile] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  const pr = useQuery({
    queryKey: ['pull-request', prId],
    queryFn: () => pullRequestApi.get(prId),
    retry: false,
    refetchInterval: (q) => (isActive(q.state.data?.active_analysis) ? POLL_INTERVAL_MS : false),
  });
  const analysisId = params.get('analysis') ?? pr.data?.latest_analysis?.id ?? null;
  const report = useQuery({
    queryKey: ['pr-report', analysisId],
    queryFn: () => pullRequestApi.report(analysisId as string),
    enabled: Boolean(analysisId),
    retry: false,
    refetchInterval: (q) => (isActive(q.state.data) ? POLL_INTERVAL_MS : false),
  });
  const completed = report.data?.status === 'completed';
  const findings = useQuery({
    queryKey: ['pr-findings', analysisId],
    queryFn: () => pullRequestApi.findings(analysisId as string),
    enabled: Boolean(analysisId) && completed,
  });

  // When a running analysis finishes, refresh the PR (latest report, history).
  const activeId = pr.data?.active_analysis?.id;
  useEffect(() => {
    if (!activeId && pr.data) queryClient.invalidateQueries({ queryKey: ['pr-report'] });
  }, [activeId]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (!selectedFile && report.data?.files.length) {
      setSelectedFile((report.data.files.find((f) => f.analyzed) ?? report.data.files[0]).path);
    }
  }, [report.data, selectedFile]);

  const refresh = () => {
    queryClient.invalidateQueries({ queryKey: ['pull-request', prId] });
    queryClient.invalidateQueries({ queryKey: ['pr-report'] });
    queryClient.invalidateQueries({ queryKey: ['pull-requests'] });
  };
  const analyze = useMutation({
    mutationFn: (force: boolean) => pullRequestApi.analyze(prId, force),
    onSuccess: () => {
      setActionError(null);
      const p = new URLSearchParams(params);
      p.delete('analysis');
      setParams(p);
      refresh();
    },
    onError: (e) => setActionError(apiErrorMessage(e, 'Could not start the analysis.')),
  });
  const cancel = useMutation({
    mutationFn: (id: string) => pullRequestApi.cancel(id),
    onSuccess: refresh,
    onError: (e) => setActionError(apiErrorMessage(e, 'Could not cancel the analysis.')),
  });

  const all = findings.data ?? [];
  const visible = all.filter((f) => (category === 'all' || f.category === category) && (!severity || f.severity === severity) && (!kind || f.kind === kind));
  const countFor = (c: FindingCategory) => all.filter((f) => f.category === c).length;

  if (pr.isLoading) {
    return <div className="flex items-center justify-center gap-2 p-10 text-sm text-ink-muted"><Loader2 className="h-4 w-4 animate-spin" /> Loading pull request…</div>;
  }
  if (pr.isError || !pr.data) {
    return (
      <div className="panel empty">
        <div className="empty-mark"><AlertCircle /></div>
        <p className="empty-title">{apiErrorMessage(pr.error, 'Pull request not found.')}</p>
        <Link to="/pull-requests" className="btn btn-secondary mt-5"><ArrowLeft /> Back to pull requests</Link>
      </div>
    );
  }

  const data = pr.data;
  const active = data.active_analysis;
  const rep = report.data;
  const stats = rep?.stats ?? null;
  const notAnalysed = Object.entries(stats?.categories ?? {}).filter(([, s]) => s.status === 'failed' || s.status === 'not_run');

  const isCurrentDone = Boolean(rep && rep.status === 'completed' && rep.is_current);

  return (
    <div className="page">
      <div className="space-y-3">
        <Link to={`/pull-requests?repo=${data.repository_id}`} className="inline-flex items-center gap-1 text-xs text-ink-muted hover:text-ink">
          <ArrowLeft className="h-3 w-3" /> Pull requests
        </Link>
        <div className="page-header items-start">
          <div className="min-w-0 space-y-2">
            <h1 className="page-title break-words">#{data.pr_number} {data.title}</h1>
            <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-ink-muted">
              <span>{data.repository_full_name}</span>
              <span>by <span className="text-ink-soft">{data.author_username}</span></span>
              <span className="font-mono">{data.head_branch} → {data.base_branch}</span>
              <span>head <code className="font-mono text-ink-soft">{shortSha(data.head_sha)}</code></span>
              <span className="capitalize">{data.state}{data.is_draft ? ' · draft' : ''}</span>
              {data.github_pr_url && (
                <a href={data.github_pr_url} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-0.5 hover:text-ink">
                  View on GitHub <ExternalLink className="h-3 w-3" />
                </a>
              )}
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {data.analyses.length > 0 && (
              <select aria-label="Report version" value={analysisId ?? ''}
                onChange={(e) => { const p = new URLSearchParams(params); p.set('analysis', e.target.value); setParams(p); setSelectedFile(null); }}
                className="input w-auto max-w-[18rem]">
                {data.analyses.map((a) => (
                  <option key={a.id} value={a.id}>{formatDate(a.created_at)} · {shortSha(a.head_sha)} · {a.status}</option>
                ))}
              </select>
            )}
            <button type="button" disabled={Boolean(active) || data.state !== 'open' || analyze.isPending}
              onClick={() => analyze.mutate(isCurrentDone)}
              className={`btn ${isCurrentDone ? 'btn-secondary' : 'btn-primary'}`}>
              {isCurrentDone ? <RotateCcw /> : <Play />}
              {isCurrentDone ? 'Re-run analysis' : 'Analyze'}
            </button>
          </div>
        </div>
      </div>

      {actionError && <div role="alert" className="callout callout-bad"><AlertCircle /><span>{actionError}</span></div>}
      {active && <ProgressPanel analysis={active} onCancel={() => cancel.mutate(active.id)} cancelling={cancel.isPending} />}

      {!analysisId ? (
        <div className="panel empty">
          <div className="empty-mark"><Play /></div>
          <p className="empty-title">Not analysed yet</p>
          <p className="empty-text">This pull request has not been analysed yet. Analyze reads its diff and reports risks here.</p>
        </div>
      ) : report.isLoading ? (
        <div className="flex items-center justify-center gap-2 p-10 text-sm text-ink-muted"><Loader2 className="h-4 w-4 animate-spin" /> Loading report…</div>
      ) : report.isError || !rep ? (
        <div role="alert" className="callout callout-bad items-center">
          <AlertCircle /><span className="flex-1">{apiErrorMessage(report.error, 'Could not load the report.')}</span>
          <button type="button" onClick={() => report.refetch()} className="btn btn-secondary btn-sm">Retry</button>
        </div>
      ) : rep.status !== 'completed' ? (
        isActive(rep) ? null : (
          <div className="panel space-y-3 p-5">
            <div className="flex items-center gap-2"><StatusBadge status={rep.status} /><span className="text-xs text-ink-muted">commit <code className="font-mono">{shortSha(rep.head_sha)}</code></span></div>
            {rep.error_message && <p className="text-sm text-ink-soft">{rep.error_message}</p>}
            {rep.status === 'failed' && data.state === 'open' && (
              <button type="button" onClick={() => analyze.mutate(false)} disabled={Boolean(active)} className="btn btn-secondary btn-sm">
                <RotateCcw /> Retry
              </button>
            )}
          </div>
        )
      ) : (
        <>
          {rep.superseded_by_newer_commits && (
            <div className="callout callout-warn" role="status">
              <AlertTriangle />
              <span>This report is for commit {shortSha(rep.head_sha)}; the pull request is now at {shortSha(rep.current_head_sha)}. Findings may be outdated.</span>
            </div>
          )}

          <section className="panel grid grid-cols-1 xl:grid-cols-[1fr_19rem]" aria-label="Summary">
            <div className="space-y-3 p-5">
              <div className="flex flex-wrap items-center gap-2">
                <h2 className="section-title">Summary</h2>
                <span className="text-2xs text-ink-faint">
                  {rep.summary_source === 'llm' ? 'Written by the AI reviewer from validated findings' : 'Generated from the findings'}
                </span>
              </div>
              <div className="max-w-[72ch] text-sm"><Markdown text={rep.summary ?? 'No summary.'} /></div>
              <p className="num text-xs text-ink-faint">
                base <code className="font-mono">{shortSha(rep.merge_base_sha ?? rep.base_sha)}</code> → head <code className="font-mono">{shortSha(rep.head_sha)}</code>
                {' · '}{stats?.files?.analyzed ?? 0}/{stats?.files?.total ?? rep.files.length} files analysed
                {stats?.ai?.enabled === false && stats.ai.disabled_reason ? ` · AI review off: ${stats.ai.disabled_reason}` : ''}
              </p>
            </div>
            <div className="border-t border-line p-5 xl:border-l xl:border-t-0">
              <RiskMeter level={rep.risk_level} score={rep.risk_score} />
              <h2 className="mb-2 mt-5 text-xs font-medium text-ink-muted">Why this score</h2>
              {(stats?.risk_factors ?? []).length === 0 ? (
                <p className="text-xs text-ink-faint">No risk factors.</p>
              ) : (
                <ul className="divide-y divide-line/70">
                  {(stats?.risk_factors ?? []).map((f) => (
                    <li key={f.name} className="flex justify-between gap-3 py-1.5 text-xs text-ink-soft first:pt-0">
                      <span>{f.detail}</span><span className="num shrink-0 text-ink-muted">+{f.points}</span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </section>

          {notAnalysed.length > 0 && (
            <div className="callout callout-warn" data-testid="not-analysed">
              <AlertTriangle />
              <div className="space-y-0.5">
                {notAnalysed.map(([name, s]) => (
                  <p key={name}>
                    <span className="font-medium text-ink">{CATEGORY_LABEL[name] ?? name.replace(/_/g, ' ')}</span> {CATEGORY_STATUS_TEXT[s.status]}
                    {s.reason ? `: ${s.reason}` : '.'}
                  </p>
                ))}
              </div>
            </div>
          )}

          <section className="space-y-3" aria-label="Findings">
            <div className="flex flex-wrap items-end justify-between gap-x-4 gap-y-3 border-b border-line">
              <div className="-mb-px flex flex-wrap items-center gap-x-5" role="tablist" aria-label="Finding categories">
                <button type="button" role="tab" aria-selected={category === 'all'} onClick={() => setCategory('all')} className="tab">
                  All ({all.length})
                </button>
                {CATEGORIES.map((c) => (
                  <button key={c.id} type="button" role="tab" aria-selected={category === c.id} onClick={() => setCategory(c.id)}
                    className={`tab ${countFor(c.id) === 0 && category !== c.id ? 'text-ink-faint' : ''}`}>
                    {c.label} ({countFor(c.id)})
                  </button>
                ))}
              </div>
              <div className="flex flex-wrap items-center gap-2 pb-2">
                <select aria-label="Severity" value={severity} onChange={(e) => setSeverity(e.target.value as FindingSeverity | '')}
                  className="input h-7 w-auto text-xs">
                  <option value="">All severities</option>
                  {SEVERITIES.map((s) => <option key={s} value={s}>{s}</option>)}
                </select>
                <select aria-label="Kind" value={kind} onChange={(e) => setKind(e.target.value as FindingKind | '')}
                  className="input h-7 w-auto text-xs">
                  <option value="">Confirmed and potential</option>
                  <option value="confirmed_issue">Confirmed only</option>
                  <option value="potential_risk">Potential only</option>
                </select>
              </div>
            </div>
            {findings.isLoading ? (
              <div className="flex items-center gap-2 text-sm text-ink-muted"><Loader2 className="h-3.5 w-3.5 animate-spin" /> Loading findings…</div>
            ) : findings.isError ? (
              <p role="alert" className="text-sm text-bad">{apiErrorMessage(findings.error, 'Could not load findings.')}</p>
            ) : visible.length === 0 ? (
              <p className="rounded-lg border border-dashed border-line-strong px-4 py-6 text-center text-sm text-ink-muted">
                {all.length === 0 ? 'No findings for this pull request.' : 'No findings match these filters.'}
              </p>
            ) : (
              <div className="space-y-2">
                {visible.map((f) => <FindingCard key={f.id} finding={f} onOpenFile={(x) => setSelectedFile(x.file_path)} />)}
              </div>
            )}
          </section>

          <section className="space-y-3" aria-labelledby="changed-files-title">
            <h2 id="changed-files-title" className="section-title">Changed files</h2>
            <FileExplorer report={rep} findings={all} selected={selectedFile} onSelect={setSelectedFile} />
          </section>

          <PRImpactPanel repositoryId={data.repository_id} impacts={rep.impacts} stats={stats} />
        </>
      )}
    </div>
  );
};

const RISK_TONE: Record<string, { text: string; bar: string; label: string }> = {
  high: { text: 'text-bad', bar: 'bg-bad', label: 'High risk' },
  medium: { text: 'text-warn', bar: 'bg-warn', label: 'Medium risk' },
  low: { text: 'text-ok', bar: 'bg-ok', label: 'Low risk' },
};

/** The risk score as the headline of a report: level, score and a 0–100 scale with the level bands. */
const RiskMeter: React.FC<{ level: string | null; score: number | null | undefined }> = ({ level, score }) => {
  const tone = level ? RISK_TONE[level] : null;
  const value = typeof score === 'number' ? Math.max(0, Math.min(100, score)) : null;
  return (
    <div title="Risk score (0–100). Below 25 is low, 25–54 medium, 55 and above high.">
      <p className="text-xs font-medium text-ink-muted">Risk</p>
      <div className="mt-1 flex items-baseline gap-2">
        <span className={`num font-display text-[34px] font-semibold leading-none tracking-[-0.02em] ${tone?.text ?? 'text-ink'}`}>
          {value ?? '—'}
        </span>
        <span className="text-xs text-ink-faint">/ 100</span>
        {tone && <span className={`ml-auto text-sm font-medium ${tone.text}`}>{tone.label}</span>}
      </div>
      <div className="relative mt-3 flex h-1.5 gap-0.5" aria-hidden>
        <span className="w-[25%] rounded-l-full bg-ok/35" />
        <span className="w-[30%] bg-warn/35" />
        <span className="flex-1 rounded-r-full bg-bad/35" />
        {value !== null && (
          <span className={`absolute top-1/2 h-3 w-1 -translate-x-1/2 -translate-y-1/2 rounded-full ring-2 ring-surface ${tone?.bar ?? 'bg-ink'}`}
            style={{ left: `${value}%` }} />
        )}
      </div>
    </div>
  );
};
