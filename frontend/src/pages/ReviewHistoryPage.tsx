import React, { useState } from 'react';
import { Link } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { AlertCircle, Github, History, Loader2 } from 'lucide-react';
import { apiErrorMessage, pullRequestApi, repositoryApi } from '../services/api';
import { startGitHubSignIn, useAuth } from '../hooks/useAuth';
import { AnalysisStatus } from '../types';
import { RiskBadge, StatusBadge, formatDate, isActive, shortSha } from '../components/pull-requests/labels';
import { POLL_INTERVAL_MS } from './PullRequestsPage';

const PAGE = 30;
const STATUSES: AnalysisStatus[] = ['completed', 'running', 'pending', 'failed', 'cancelled', 'superseded'];

export const ReviewHistoryPage: React.FC = () => {
  const { isAuthenticated, isLoading: authLoading } = useAuth();
  const [repoId, setRepoId] = useState('');
  const [status, setStatus] = useState<AnalysisStatus | ''>('');
  const [skip, setSkip] = useState(0);

  const repositories = useQuery({ queryKey: ['repositories'], queryFn: repositoryApi.getRepositories, enabled: isAuthenticated });
  const history = useQuery({
    queryKey: ['pr-history', repoId, status, skip],
    queryFn: () => pullRequestApi.history({ repository_id: repoId || undefined, status: status || undefined, skip, limit: PAGE }),
    enabled: isAuthenticated,
    refetchInterval: (q) => (q.state.data?.items.some((a) => isActive(a)) ? POLL_INTERVAL_MS : false),
  });

  if (!isAuthenticated) {
    return (
      <div className="rounded-xl bg-slate-900 border border-slate-800 p-10 text-center space-y-3">
        <History className="w-8 h-8 text-slate-400 mx-auto" />
        <h2 className="text-base font-semibold text-white">Sign in to see review history</h2>
        {authLoading ? <Loader2 className="w-4 h-4 animate-spin mx-auto text-slate-400" /> : (
          <button type="button" onClick={() => startGitHubSignIn().catch(() => undefined)}
            className="inline-flex items-center gap-2 px-4 py-2 rounded-lg bg-blue-600 hover:bg-blue-500 text-white text-xs font-medium">
            <Github className="w-4 h-4" /> Sign in with GitHub
          </button>
        )}
      </div>
    );
  }

  const items = history.data?.items ?? [];
  const total = history.data?.total ?? 0;
  return (
    <div className="space-y-5">
      <div className="flex flex-wrap justify-between items-end gap-3">
        <div>
          <h2 className="text-xl font-bold text-white tracking-tight">Review History</h2>
          <p className="text-sm text-slate-400 mt-1">Every pull request analysis, newest first. Older reports stay available.</p>
        </div>
        <div className="flex gap-2">
          <select aria-label="Repository filter" value={repoId} onChange={(e) => { setRepoId(e.target.value); setSkip(0); }}
            className="bg-slate-900 border border-slate-700 rounded-lg px-2 py-1.5 text-xs text-slate-200">
            <option value="">All repositories</option>
            {(repositories.data ?? []).map((r) => <option key={r.id} value={r.id}>{r.full_name}</option>)}
          </select>
          <select aria-label="Status filter" value={status} onChange={(e) => { setStatus(e.target.value as AnalysisStatus | ''); setSkip(0); }}
            className="bg-slate-900 border border-slate-700 rounded-lg px-2 py-1.5 text-xs text-slate-200">
            <option value="">All statuses</option>
            {STATUSES.map((s) => <option key={s} value={s}>{s}</option>)}
          </select>
        </div>
      </div>

      {history.isLoading ? (
        <div className="p-10 flex items-center justify-center gap-2 text-xs text-slate-400"><Loader2 className="w-4 h-4 animate-spin" /> Loading history…</div>
      ) : history.isError ? (
        <div className="rounded-xl bg-slate-900 border border-rose-500/30 p-6 text-xs text-rose-300 flex items-center justify-between">
          <span className="flex items-center gap-2"><AlertCircle className="w-4 h-4" /> {apiErrorMessage(history.error, 'Could not load history.')}</span>
          <button type="button" onClick={() => history.refetch()} className="px-3 py-1 rounded bg-slate-800 text-slate-200">Retry</button>
        </div>
      ) : items.length === 0 ? (
        <div className="p-12 text-center rounded-xl bg-slate-900 border border-slate-800 text-xs text-slate-400">
          No analyses yet. Analyse a pull request from the <Link to="/pull-requests" className="text-blue-400 hover:underline">Pull Requests</Link> page.
        </div>
      ) : (
        <>
          <div className="rounded-xl border border-slate-800 overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-900 text-slate-400">
                <tr>
                  <th className="px-4 py-2 font-medium">Pull request</th>
                  <th className="px-4 py-2 font-medium">Commit</th>
                  <th className="px-4 py-2 font-medium">Status</th>
                  <th className="px-4 py-2 font-medium">Result</th>
                  <th className="px-4 py-2 font-medium">Started</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800">
                {items.map((a) => (
                  <tr key={a.id} className="bg-slate-950/40 hover:bg-slate-900/60" data-testid="history-row">
                    <td className="px-4 py-2.5">
                      <Link to={`/pull-requests/${a.pull_request_id}?analysis=${a.id}`} className="text-slate-100 hover:text-blue-300">
                        #{a.pr_number} {a.pr_title}
                      </Link>
                      <div className="text-[11px] text-slate-500">{a.repository_full_name} · {a.trigger}</div>
                    </td>
                    <td className="px-4 py-2.5 font-mono text-[11px] text-slate-400">{shortSha(a.head_sha)}{!a.is_current && <span className="ml-1 text-amber-300/80">(old)</span>}</td>
                    <td className="px-4 py-2.5"><StatusBadge status={a.status} /></td>
                    <td className="px-4 py-2.5">
                      {a.status === 'completed' ? (
                        <div className="flex items-center gap-2">
                          <RiskBadge level={a.risk_level} score={a.risk_score} />
                          <span className="text-[11px] text-slate-300">{a.counts?.confirmed ?? 0} confirmed · {a.counts?.potential ?? 0} potential</span>
                        </div>
                      ) : <span className="text-[11px] text-slate-500 truncate max-w-[16rem] inline-block" title={a.error_message ?? ''}>{a.error_message ?? '—'}</span>}
                    </td>
                    <td className="px-4 py-2.5 text-[11px] text-slate-400">{formatDate(a.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {total > PAGE && (
            <div className="flex items-center justify-end gap-2 text-xs text-slate-400">
              <span>{skip + 1}–{Math.min(skip + PAGE, total)} of {total}</span>
              <button type="button" disabled={skip === 0} onClick={() => setSkip(Math.max(0, skip - PAGE))} className="px-2 py-1 rounded bg-slate-800 disabled:opacity-40">Previous</button>
              <button type="button" disabled={skip + PAGE >= total} onClick={() => setSkip(skip + PAGE)} className="px-2 py-1 rounded bg-slate-800 disabled:opacity-40">Next</button>
            </div>
          )}
        </>
      )}
    </div>
  );
};
