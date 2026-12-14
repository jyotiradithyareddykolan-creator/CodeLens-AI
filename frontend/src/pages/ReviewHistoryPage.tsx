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
      <div className="panel empty">
        <div className="empty-mark"><History /></div>
        <h2 className="empty-title">Sign in to see review history</h2>
        <p className="empty-text">Every pull request analysis you run is kept here, including older reports.</p>
        {authLoading ? <Loader2 className="mt-5 h-4 w-4 animate-spin text-ink-muted" /> : (
          <button type="button" onClick={() => startGitHubSignIn().catch(() => undefined)} className="btn btn-primary mt-5">
            <Github /> Sign in with GitHub
          </button>
        )}
      </div>
    );
  }

  const items = history.data?.items ?? [];
  const total = history.data?.total ?? 0;
  return (
    <div className="page">
      <div className="page-header">
        <div>
          <h1 className="page-title">Review history</h1>
          <p className="page-lede">Every pull request analysis, newest first. Older reports stay available.</p>
        </div>
        <div className="flex gap-2">
          <select aria-label="Repository filter" value={repoId} onChange={(e) => { setRepoId(e.target.value); setSkip(0); }}
            className="input w-auto max-w-[16rem]">
            <option value="">All repositories</option>
            {(repositories.data ?? []).map((r) => <option key={r.id} value={r.id}>{r.full_name}</option>)}
          </select>
          <select aria-label="Status filter" value={status} onChange={(e) => { setStatus(e.target.value as AnalysisStatus | ''); setSkip(0); }}
            className="input w-auto">
            <option value="">All statuses</option>
            {STATUSES.map((s) => <option key={s} value={s}>{s}</option>)}
          </select>
        </div>
      </div>

      {history.isLoading ? (
        <div className="panel flex items-center justify-center gap-2 p-10 text-sm text-ink-muted"><Loader2 className="h-4 w-4 animate-spin" /> Loading history…</div>
      ) : history.isError ? (
        <div role="alert" className="callout callout-bad items-center">
          <AlertCircle /><span className="flex-1">{apiErrorMessage(history.error, 'Could not load history.')}</span>
          <button type="button" onClick={() => history.refetch()} className="btn btn-secondary btn-sm">Retry</button>
        </div>
      ) : items.length === 0 ? (
        <div className="panel empty">
          <div className="empty-mark"><History /></div>
          <p className="empty-title">No analyses yet</p>
          <p className="empty-text">Analyses appear here once a pull request has been analysed.</p>
          <Link to="/pull-requests" className="btn btn-secondary mt-5">Go to pull requests</Link>
        </div>
      ) : (
        <>
          <div className="panel overflow-x-auto">
            <table className="data-table">
              <thead>
                <tr>
                  <th className="pl-4">Pull request</th>
                  <th>Commit</th>
                  <th>Status</th>
                  <th>Result</th>
                  <th className="pr-4">Started</th>
                </tr>
              </thead>
              <tbody>
                {items.map((a) => (
                  <tr key={a.id} data-testid="history-row">
                    <td className="pl-4">
                      <Link to={`/pull-requests/${a.pull_request_id}?analysis=${a.id}`} className="font-medium text-ink hover:text-accent">
                        #{a.pr_number} {a.pr_title}
                      </Link>
                      <div className="mt-0.5 text-xs text-ink-faint">{a.repository_full_name} · {a.trigger}</div>
                    </td>
                    <td className="whitespace-nowrap font-mono text-xs text-ink-muted">{shortSha(a.head_sha)}{!a.is_current && <span className="ml-1.5 font-sans text-warn" title="The pull request has newer commits">(old)</span>}</td>
                    <td><StatusBadge status={a.status} /></td>
                    <td>
                      {a.status === 'completed' ? (
                        <div className="flex items-center gap-2">
                          <RiskBadge level={a.risk_level} score={a.risk_score} />
                          <span className="num whitespace-nowrap text-xs text-ink-muted">{a.counts?.confirmed ?? 0} confirmed · {a.counts?.potential ?? 0} potential</span>
                        </div>
                      ) : <span className="inline-block max-w-[16rem] truncate text-xs text-ink-faint" title={a.error_message ?? ''}>{a.error_message ?? '—'}</span>}
                    </td>
                    <td className="num whitespace-nowrap pr-4 text-xs text-ink-muted">{formatDate(a.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {total > PAGE && (
            <div className="flex items-center justify-end gap-2 text-xs text-ink-muted">
              <span className="num">{skip + 1}–{Math.min(skip + PAGE, total)} of {total}</span>
              <button type="button" disabled={skip === 0} onClick={() => setSkip(Math.max(0, skip - PAGE))} className="btn btn-secondary btn-sm">Previous</button>
              <button type="button" disabled={skip + PAGE >= total} onClick={() => setSkip(skip + PAGE)} className="btn btn-secondary btn-sm">Next</button>
            </div>
          )}
        </>
      )}
    </div>
  );
};
