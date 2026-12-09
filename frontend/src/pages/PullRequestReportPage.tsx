import React, { useEffect, useMemo, useState } from 'react';
import { Link, useParams, useSearchParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { AlertCircle, AlertTriangle, ArrowLeft, ExternalLink, FileCode2, Loader2, Play, RotateCcw, Sparkles, XCircle } from 'lucide-react';
import { apiErrorMessage, pullRequestApi } from '../services/api';
import { AnalysisReport, AnalysisSummary, Finding, FindingCategory, FindingKind, FindingSeverity } from '../types';
import { Markdown } from '../components/chat/Markdown';
import { DiffViewer } from '../components/pull-requests/DiffViewer';
import { FindingCard } from '../components/pull-requests/FindingCard';
import {
  CATEGORIES, CATEGORY_LABEL, PHASE_LABEL, RiskBadge, SEVERITIES, SKIP_REASON_LABEL, StatusBadge, formatDate, isActive, shortSha,
} from '../components/pull-requests/labels';
import { POLL_INTERVAL_MS } from './PullRequestsPage';

const CATEGORY_STATUS_TEXT: Record<string, string> = {
  failed: 'could not be analysed',
  not_run: 'was not analysed',
};

const ProgressPanel: React.FC<{ analysis: AnalysisSummary; onCancel: () => void; cancelling: boolean }> = ({ analysis, onCancel, cancelling }) => (
  <div className="rounded-xl border border-blue-500/30 bg-blue-500/5 p-4 space-y-2" data-testid="progress">
    <div className="flex items-center justify-between gap-3">
      <div className="flex items-center gap-2 text-xs text-blue-200">
        <Loader2 className="w-4 h-4 animate-spin" />
        {analysis.status === 'pending' ? 'Queued — waiting for a worker' : PHASE_LABEL[analysis.phase ?? ''] ?? 'Analysing'}
        <span className="text-slate-400">· commit {shortSha(analysis.head_sha)}</span>
        {analysis.attempts > 1 && <span className="text-slate-400">· attempt {analysis.attempts}</span>}
      </div>
      <button type="button" onClick={onCancel} disabled={cancelling}
        className="inline-flex items-center gap-1 px-2.5 py-1 rounded-md bg-slate-800 hover:bg-slate-700 text-[11px] text-slate-200 disabled:opacity-50">
        <XCircle className="w-3 h-3" /> Cancel
      </button>
    </div>
    <div className="h-1.5 rounded bg-slate-800 overflow-hidden" role="progressbar" aria-valuenow={analysis.progress} aria-valuemin={0} aria-valuemax={100}>
      <div className="h-full bg-blue-500 transition-all" style={{ width: `${Math.max(3, analysis.progress)}%` }} />
    </div>
    {analysis.error_message && <p className="text-[11px] text-amber-200/80">{analysis.error_message}</p>}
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
    <div className="grid grid-cols-1 lg:grid-cols-[18rem_1fr] gap-4">
      <ul className="rounded-xl border border-slate-800 bg-slate-900 divide-y divide-slate-800 max-h-[32rem] overflow-y-auto" aria-label="Changed files">
        {report.files.map((f) => (
          <li key={f.path}>
            <button type="button" onClick={() => onSelect(f.path)}
              className={`w-full text-left px-3 py-2 text-[11px] space-y-0.5 ${selected === f.path ? 'bg-slate-800' : 'hover:bg-slate-800/50'}`}>
              <div className="flex items-center gap-1.5 font-mono text-slate-200 break-all">
                <FileCode2 className="w-3 h-3 shrink-0 text-slate-500" />{f.path}
              </div>
              <div className="flex flex-wrap gap-x-2 text-slate-500">
                <span>{f.status}</span>
                <span className="text-emerald-400">+{f.additions}</span>
                <span className="text-rose-400">-{f.deletions}</span>
                {f.is_test && <span>test</span>}
                {(perFile.get(f.path) ?? 0) > 0 && <span className="text-amber-300">{perFile.get(f.path)} finding(s)</span>}
              </div>
              {f.skip_reason && <div className="text-slate-500 italic">{SKIP_REASON_LABEL[f.skip_reason] ?? f.skip_reason}</div>}
            </button>
          </li>
        ))}
      </ul>
      <div className="space-y-3 min-w-0">
        {!file ? (
          <p className="text-xs text-slate-500 p-4">Select a file to see its diff.</p>
        ) : (
          <>
            <div className="text-xs text-slate-300 font-mono break-all">
              {file.previous_path && file.previous_path !== file.path ? `${file.previous_path} → ` : ''}{file.path}
            </div>
            {file.changed_symbols && file.changed_symbols.length > 0 && (
              <div className="flex flex-wrap gap-1.5">
                {file.changed_symbols.map((s) => (
                  <span key={`${s.name}-${s.change}-${s.side}`} className="px-2 py-0.5 rounded bg-slate-800 text-[10px] font-mono text-slate-300">
                    {s.change} {s.name}
                  </span>
                ))}
              </div>
            )}
            {hunks.isLoading ? (
              <div className="text-xs text-slate-400 flex items-center gap-2"><Loader2 className="w-3 h-3 animate-spin" /> Loading diff…</div>
            ) : hunks.isError ? (
              <p className="text-xs text-rose-300">{apiErrorMessage(hunks.error, 'Could not load the diff.')}</p>
            ) : hunks.data?.redacted ? (
              <p className="text-xs text-slate-400">This file looks sensitive, so its content is never stored or shown.</p>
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
    return <div className="p-10 flex items-center justify-center gap-2 text-xs text-slate-400"><Loader2 className="w-4 h-4 animate-spin" /> Loading pull request…</div>;
  }
  if (pr.isError || !pr.data) {
    return (
      <div className="rounded-xl bg-slate-900 border border-rose-500/30 p-6 text-xs text-rose-300 space-y-2">
        <p className="flex items-center gap-2"><AlertCircle className="w-4 h-4" /> {apiErrorMessage(pr.error, 'Pull request not found.')}</p>
        <Link to="/pull-requests" className="text-blue-300 hover:underline">Back to pull requests</Link>
      </div>
    );
  }

  const data = pr.data;
  const active = data.active_analysis;
  const rep = report.data;
  const stats = rep?.stats ?? null;
  const notAnalysed = Object.entries(stats?.categories ?? {}).filter(([, s]) => s.status === 'failed' || s.status === 'not_run');

  return (
    <div className="space-y-5">
      <Link to={`/pull-requests?repo=${data.repository_id}`} className="inline-flex items-center gap-1 text-xs text-slate-400 hover:text-slate-200">
        <ArrowLeft className="w-3 h-3" /> Pull requests
      </Link>
      <div className="flex flex-wrap justify-between items-start gap-3">
        <div className="space-y-1 min-w-0">
          <h2 className="text-xl font-bold text-white tracking-tight break-words">#{data.pr_number} {data.title}</h2>
          <div className="text-xs text-slate-400 flex flex-wrap gap-x-3">
            <span>{data.repository_full_name}</span>
            <span>by {data.author_username}</span>
            <span className="font-mono">{data.head_branch} → {data.base_branch}</span>
            <span className="font-mono">head {shortSha(data.head_sha)}</span>
            <span>{data.state}{data.is_draft ? ' · draft' : ''}</span>
            {data.github_pr_url && (
              <a href={data.github_pr_url} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-0.5 hover:text-slate-200">
                View on GitHub <ExternalLink className="w-3 h-3" />
              </a>
            )}
          </div>
        </div>
        <div className="flex items-center gap-2">
          {data.analyses.length > 0 && (
            <select aria-label="Report version" value={analysisId ?? ''}
              onChange={(e) => { const p = new URLSearchParams(params); p.set('analysis', e.target.value); setParams(p); setSelectedFile(null); }}
              className="bg-slate-900 border border-slate-700 rounded-lg px-2 py-1.5 text-xs text-slate-200 max-w-[18rem]">
              {data.analyses.map((a) => (
                <option key={a.id} value={a.id}>{formatDate(a.created_at)} · {shortSha(a.head_sha)} · {a.status}</option>
              ))}
            </select>
          )}
          <button type="button" disabled={Boolean(active) || data.state !== 'open' || analyze.isPending}
            onClick={() => analyze.mutate(Boolean(rep && rep.status === 'completed' && rep.is_current))}
            className="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg bg-blue-600 hover:bg-blue-500 text-white text-xs disabled:opacity-40">
            {rep && rep.status === 'completed' && rep.is_current ? <RotateCcw className="w-3.5 h-3.5" /> : <Play className="w-3.5 h-3.5" />}
            {rep && rep.status === 'completed' && rep.is_current ? 'Re-run analysis' : 'Analyze'}
          </button>
        </div>
      </div>

      {actionError && <div role="alert" className="rounded-lg border border-rose-500/30 bg-rose-500/5 px-4 py-2 text-xs text-rose-300">{actionError}</div>}
      {active && <ProgressPanel analysis={active} onCancel={() => cancel.mutate(active.id)} cancelling={cancel.isPending} />}

      {!analysisId ? (
        <div className="p-10 text-center rounded-xl bg-slate-900 border border-slate-800 text-xs text-slate-400">
          This pull request has not been analysed yet.
        </div>
      ) : report.isLoading ? (
        <div className="p-10 flex items-center justify-center gap-2 text-xs text-slate-400"><Loader2 className="w-4 h-4 animate-spin" /> Loading report…</div>
      ) : report.isError || !rep ? (
        <div className="rounded-xl bg-slate-900 border border-rose-500/30 p-6 text-xs text-rose-300 flex items-center justify-between">
          <span>{apiErrorMessage(report.error, 'Could not load the report.')}</span>
          <button type="button" onClick={() => report.refetch()} className="px-3 py-1 rounded bg-slate-800 text-slate-200">Retry</button>
        </div>
      ) : rep.status !== 'completed' ? (
        isActive(rep) ? null : (
          <div className="rounded-xl bg-slate-900 border border-slate-800 p-6 space-y-2">
            <div className="flex items-center gap-2"><StatusBadge status={rep.status} /><span className="text-xs text-slate-400">commit {shortSha(rep.head_sha)}</span></div>
            {rep.error_message && <p className="text-xs text-slate-300">{rep.error_message}</p>}
            {rep.status === 'failed' && data.state === 'open' && (
              <button type="button" onClick={() => analyze.mutate(false)} disabled={Boolean(active)}
                className="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-xs text-slate-200">
                <RotateCcw className="w-3.5 h-3.5" /> Retry
              </button>
            )}
          </div>
        )
      ) : (
        <>
          {rep.superseded_by_newer_commits && (
            <div className="rounded-lg border border-amber-500/30 bg-amber-500/5 px-4 py-2 text-xs text-amber-200 flex items-center gap-2" role="status">
              <AlertTriangle className="w-4 h-4 shrink-0" />
              This report is for commit {shortSha(rep.head_sha)}; the pull request is now at {shortSha(rep.current_head_sha)}. Findings may be outdated.
            </div>
          )}

          <section className="grid grid-cols-1 xl:grid-cols-[1fr_20rem] gap-4">
            <div className="rounded-xl border border-slate-800 bg-slate-900 p-5 space-y-3">
              <div className="flex flex-wrap items-center gap-2">
                <h3 className="text-sm font-semibold text-white">Summary</h3>
                <RiskBadge level={rep.risk_level} score={rep.risk_score} />
                <span className="text-[10px] text-slate-500 inline-flex items-center gap-1">
                  {rep.summary_source === 'llm' ? <><Sparkles className="w-3 h-3" /> AI summary (from validated findings)</> : 'Deterministic summary'}
                </span>
              </div>
              <div className="text-xs text-slate-300"><Markdown text={rep.summary ?? 'No summary.'} /></div>
              <p className="text-[10px] text-slate-500">
                base {shortSha(rep.merge_base_sha ?? rep.base_sha)} → head {shortSha(rep.head_sha)} · {stats?.files?.analyzed ?? 0}/{stats?.files?.total ?? rep.files.length} files analysed
                {stats?.ai?.enabled === false && stats.ai.disabled_reason ? ` · AI review off: ${stats.ai.disabled_reason}` : ''}
              </p>
            </div>
            <div className="rounded-xl border border-slate-800 bg-slate-900 p-5 space-y-2">
              <h3 className="text-sm font-semibold text-white">Why this risk score</h3>
              {(stats?.risk_factors ?? []).length === 0 ? (
                <p className="text-xs text-slate-500">No risk factors.</p>
              ) : (
                <ul className="space-y-1.5">
                  {(stats?.risk_factors ?? []).map((f) => (
                    <li key={f.name} className="text-[11px] text-slate-300 flex justify-between gap-2">
                      <span>{f.detail}</span><span className="text-slate-500 font-mono">+{f.points}</span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </section>

          {notAnalysed.length > 0 && (
            <div className="rounded-lg border border-slate-700 bg-slate-900 px-4 py-2 text-xs text-slate-300 space-y-1" data-testid="not-analysed">
              {notAnalysed.map(([name, s]) => (
                <p key={name}>
                  <span className="font-medium">{CATEGORY_LABEL[name] ?? name.replace(/_/g, ' ')}</span> {CATEGORY_STATUS_TEXT[s.status]}
                  {s.reason ? `: ${s.reason}` : '.'}
                </p>
              ))}
            </div>
          )}

          <section className="space-y-3">
            <div className="flex flex-wrap items-center gap-1.5" role="tablist" aria-label="Finding categories">
              <button type="button" role="tab" aria-selected={category === 'all'} onClick={() => setCategory('all')}
                className={`px-2.5 py-1 rounded-md text-[11px] ${category === 'all' ? 'bg-blue-600 text-white' : 'bg-slate-800 text-slate-300'}`}>
                All ({all.length})
              </button>
              {CATEGORIES.map((c) => (
                <button key={c.id} type="button" role="tab" aria-selected={category === c.id} onClick={() => setCategory(c.id)}
                  className={`px-2.5 py-1 rounded-md text-[11px] ${category === c.id ? 'bg-blue-600 text-white' : 'bg-slate-800 text-slate-300'}`}>
                  {c.label} ({countFor(c.id)})
                </button>
              ))}
              <select aria-label="Severity" value={severity} onChange={(e) => setSeverity(e.target.value as FindingSeverity | '')}
                className="ml-auto bg-slate-900 border border-slate-700 rounded-md px-2 py-1 text-[11px] text-slate-200">
                <option value="">All severities</option>
                {SEVERITIES.map((s) => <option key={s} value={s}>{s}</option>)}
              </select>
              <select aria-label="Kind" value={kind} onChange={(e) => setKind(e.target.value as FindingKind | '')}
                className="bg-slate-900 border border-slate-700 rounded-md px-2 py-1 text-[11px] text-slate-200">
                <option value="">Confirmed and potential</option>
                <option value="confirmed_issue">Confirmed only</option>
                <option value="potential_risk">Potential only</option>
              </select>
            </div>
            {findings.isLoading ? (
              <div className="text-xs text-slate-400 flex items-center gap-2"><Loader2 className="w-3 h-3 animate-spin" /> Loading findings…</div>
            ) : findings.isError ? (
              <p className="text-xs text-rose-300">{apiErrorMessage(findings.error, 'Could not load findings.')}</p>
            ) : visible.length === 0 ? (
              <p className="text-xs text-slate-500 rounded-lg border border-slate-800 p-4">
                {all.length === 0 ? 'No findings for this pull request.' : 'No findings match these filters.'}
              </p>
            ) : (
              <div className="space-y-2">
                {visible.map((f) => <FindingCard key={f.id} finding={f} onOpenFile={(x) => setSelectedFile(x.file_path)} />)}
              </div>
            )}
          </section>

          <section className="space-y-2">
            <h3 className="text-sm font-semibold text-white">Changed files</h3>
            <FileExplorer report={rep} findings={all} selected={selectedFile} onSelect={setSelectedFile} />
          </section>

          <section className="space-y-2">
            <h3 className="text-sm font-semibold text-white">Affected importers</h3>
            {stats?.regression_explanation && <p className="text-xs text-slate-300">{stats.regression_explanation}</p>}
            {rep.impacts.length === 0 ? (
              <p className="text-xs text-slate-500">
                {stats?.index?.indexed ? 'No indexed file imports the changed code.' : 'Index the repository to see which files import the changed code.'}
              </p>
            ) : (
              <div className="rounded-xl border border-slate-800 overflow-x-auto">
                <table className="w-full text-left text-[11px]">
                  <thead className="bg-slate-900 text-slate-400">
                    <tr><th className="px-3 py-2 font-medium">Changed</th><th className="px-3 py-2 font-medium">Imported by</th><th className="px-3 py-2 font-medium">Impact</th></tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800 font-mono">
                    {rep.impacts.map((i, n) => (
                      <tr key={n} className="text-slate-300">
                        <td className="px-3 py-1.5">{i.source_file_path} · {i.source_symbol}</td>
                        <td className="px-3 py-1.5">{i.affected_file_path}</td>
                        <td className={`px-3 py-1.5 ${i.impact_type === 'breaking' ? 'text-rose-300' : 'text-slate-400'}`}>{i.impact_type}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            {stats?.index?.indexed && !stats.index.matches_merge_base && (
              <p className="text-[10px] text-slate-500">The index is at {shortSha(stats.index.commit)}, not the PR&apos;s merge base; importer data may be slightly stale.</p>
            )}
          </section>
        </>
      )}
    </div>
  );
};
