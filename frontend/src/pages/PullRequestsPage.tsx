import React, { useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { AlertCircle, ExternalLink, GitBranch, Github, GitPullRequest, Loader2, Play, RefreshCw } from 'lucide-react';
import { apiErrorMessage, pullRequestApi, repositoryApi } from '../services/api';
import { startGitHubSignIn, useAuth } from '../hooks/useAuth';
import { PullRequest } from '../types';
import { PHASE_LABEL, RiskBadge, StatusBadge, formatDate, isActive, shortSha } from '../components/pull-requests/labels';

export const POLL_INTERVAL_MS = 3000;
const STATES = ['open', 'closed', 'merged', 'all'] as const;

const listKey = (repoId: string, state: string) => ['pull-requests', repoId, state];

const AnalysisCell: React.FC<{ pr: PullRequest }> = ({ pr }) => {
  const active = pr.active_analysis;
  const latest = pr.latest_analysis;
  if (active) {
    return (
      <div className="space-y-1 min-w-[10rem]">
        <div className="flex items-center gap-2">
          <StatusBadge status={active.status} />
          <span className="text-[10px] text-slate-400">
            {active.phase ? PHASE_LABEL[active.phase] ?? active.phase : 'Waiting for a worker'}
          </span>
        </div>
        <div className="h-1 rounded bg-slate-800 overflow-hidden" role="progressbar" aria-valuenow={active.progress}
          aria-valuemin={0} aria-valuemax={100}>
          <div className="h-full bg-blue-500 transition-all" style={{ width: `${Math.max(3, active.progress)}%` }} />
        </div>
      </div>
    );
  }
  if (!latest) return <span className="text-[11px] text-slate-500">Not analysed</span>;
  if (latest.status !== 'completed') {
    return (
      <div className="space-y-1">
        <StatusBadge status={latest.status} />
        {latest.error_message && <p className="text-[10px] text-rose-300/80 max-w-[14rem] truncate" title={latest.error_message}>{latest.error_message}</p>}
      </div>
    );
  }
  const counts = latest.counts;
  return (
    <div className="flex flex-wrap items-center gap-2">
      <RiskBadge level={latest.risk_level} score={latest.risk_score} />
      <span className="text-[11px] text-slate-300">
        {counts ? `${counts.confirmed} confirmed · ${counts.potential} potential` : `${latest.total_findings} findings`}
      </span>
      {!latest.is_current && <span className="text-[10px] text-amber-300">outdated</span>}
    </div>
  );
};

export const PullRequestsPage: React.FC = () => {
  const { isAuthenticated, isLoading: authLoading } = useAuth();
  const queryClient = useQueryClient();
  const [params, setParams] = useSearchParams();
  const [message, setMessage] = useState<{ tone: 'error' | 'info'; text: string } | null>(null);
  const state = (params.get('state') as (typeof STATES)[number]) || 'open';

  const repositories = useQuery({ queryKey: ['repositories'], queryFn: repositoryApi.getRepositories, enabled: isAuthenticated });
  const repos = repositories.data ?? [];
  const repoParam = params.get('repo');
  const repo = repos.find((r) => r.id === repoParam) ?? (repoParam ? undefined : repos[0]);
  const repoId = repo?.id ?? null;

  const list = useQuery({
    queryKey: listKey(repoId ?? '', state),
    queryFn: () => pullRequestApi.list(repoId as string, state),
    enabled: Boolean(repoId),
    refetchInterval: (query) => (query.state.data?.items.some((p) => isActive(p.active_analysis)) ? POLL_INTERVAL_MS : false),
  });

  const setRoute = (next: { repo?: string; state?: string }) => {
    const p = new URLSearchParams(params);
    if (next.repo !== undefined) p.set('repo', next.repo);
    if (next.state !== undefined) p.set('state', next.state);
    setParams(p);
    setMessage(null);
  };

  const sync = useMutation({
    mutationFn: () => pullRequestApi.sync(repoId as string),
    onSuccess: (r) => {
      setMessage({ tone: 'info', text: `Synced ${r.synced} pull request(s) from GitHub: ${r.created} new, ${r.updated} updated.` });
      queryClient.invalidateQueries({ queryKey: ['pull-requests', repoId] });
    },
    onError: (e) => setMessage({ tone: 'error', text: apiErrorMessage(e, 'Could not sync pull requests.') }),
  });

  const analyze = useMutation({
    mutationFn: (pr: PullRequest) => pullRequestApi.analyze(pr.id),
    onSuccess: (r) => {
      if (!r.created && r.analysis.status === 'completed') {
        setMessage({ tone: 'info', text: 'This commit is already analysed. Open the report, or re-run it from there.' });
      } else if (!r.dispatched && r.created) {
        setMessage({ tone: 'info', text: 'Analysis queued. It will start when a worker is available.' });
      }
      queryClient.invalidateQueries({ queryKey: ['pull-requests', repoId] });
    },
    onError: (e) => setMessage({ tone: 'error', text: apiErrorMessage(e, 'Could not start the analysis.') }),
  });

  if (!isAuthenticated) {
    return (
      <div className="rounded-xl bg-slate-900 border border-slate-800 p-10 text-center space-y-3">
        <GitPullRequest className="w-8 h-8 text-purple-400 mx-auto" />
        <h2 className="text-base font-semibold text-white">Sign in to analyse pull requests</h2>
        {authLoading ? <Loader2 className="w-4 h-4 animate-spin mx-auto text-slate-400" /> : (
          <button type="button" onClick={() => startGitHubSignIn().catch(() => undefined)}
            className="inline-flex items-center gap-2 px-4 py-2 rounded-lg bg-blue-600 hover:bg-blue-500 text-white text-xs font-medium">
            <Github className="w-4 h-4" /> Sign in with GitHub
          </button>
        )}
      </div>
    );
  }
  if (repositories.isLoading) {
    return <div className="p-10 flex items-center justify-center gap-2 text-xs text-slate-400"><Loader2 className="w-4 h-4 animate-spin" /> Loading repositories…</div>;
  }
  if (repositories.isError) {
    return <div className="rounded-xl bg-slate-900 border border-rose-500/30 p-6 text-xs text-rose-300">{apiErrorMessage(repositories.error)}</div>;
  }
  if (repos.length === 0) {
    return (
      <div className="rounded-xl bg-slate-900 border border-slate-800 p-10 text-center space-y-2">
        <GitBranch className="w-8 h-8 text-slate-500 mx-auto" />
        <h2 className="text-base font-semibold text-white">No connected repositories</h2>
        <p className="text-xs text-slate-400">Connect a repository first. <Link to="/repositories" className="text-blue-400 hover:underline">Go to Repositories</Link></p>
      </div>
    );
  }

  const items = list.data?.items ?? [];
  return (
    <div className="space-y-5">
      <div className="flex flex-wrap justify-between items-end gap-3">
        <div>
          <h2 className="text-xl font-bold text-white tracking-tight">Pull Requests</h2>
          <p className="text-sm text-slate-400 mt-1">
            Read-only analysis of each pull request&apos;s diff. CodeLens never comments on, reviews or merges pull requests.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <label className="text-xs text-slate-400" htmlFor="pr-repo">Repository</label>
          <select id="pr-repo" value={repoId ?? ''} onChange={(e) => setRoute({ repo: e.target.value })}
            className="bg-slate-900 border border-slate-700 rounded-lg px-2 py-1.5 text-xs text-slate-200">
            {repos.map((r) => <option key={r.id} value={r.id}>{r.full_name}</option>)}
          </select>
          <select aria-label="State" value={state} onChange={(e) => setRoute({ state: e.target.value })}
            className="bg-slate-900 border border-slate-700 rounded-lg px-2 py-1.5 text-xs text-slate-200">
            {STATES.map((s) => <option key={s} value={s}>{s}</option>)}
          </select>
          <button type="button" onClick={() => sync.mutate()} disabled={!repoId || sync.isPending}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-xs text-slate-200 disabled:opacity-50">
            {sync.isPending ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <RefreshCw className="w-3.5 h-3.5" />}
            Sync from GitHub
          </button>
        </div>
      </div>

      {list.data && !list.data.repository_indexed && (
        <div className="rounded-lg border border-amber-500/30 bg-amber-500/5 px-4 py-2 text-xs text-amber-200">
          This repository is not indexed yet. Diffs are still analysed, but missing-test checks, affected importers and
          repository context need an index. <Link to="/repositories" className="underline">Index it</Link>.
        </div>
      )}
      {message && (
        <div role={message.tone === 'error' ? 'alert' : 'status'}
          className={`rounded-lg px-4 py-2 text-xs border ${message.tone === 'error' ? 'border-rose-500/30 text-rose-300 bg-rose-500/5' : 'border-blue-500/30 text-blue-200 bg-blue-500/5'}`}>
          {message.text}
        </div>
      )}

      {list.isLoading ? (
        <div className="p-10 flex items-center justify-center gap-2 text-xs text-slate-400"><Loader2 className="w-4 h-4 animate-spin" /> Loading pull requests…</div>
      ) : list.isError ? (
        <div className="rounded-xl bg-slate-900 border border-rose-500/30 p-6 text-xs text-rose-300 flex items-center justify-between gap-3">
          <span className="flex items-center gap-2"><AlertCircle className="w-4 h-4" /> {apiErrorMessage(list.error, 'Could not load pull requests.')}</span>
          <button type="button" onClick={() => list.refetch()} className="px-3 py-1 rounded bg-slate-800 text-slate-200">Retry</button>
        </div>
      ) : items.length === 0 ? (
        <div className="p-12 text-center rounded-xl bg-slate-900 border border-slate-800 space-y-2">
          <GitPullRequest className="w-8 h-8 mx-auto text-purple-400" />
          <h3 className="text-sm font-semibold text-slate-200">No {state === 'all' ? '' : `${state} `}pull requests</h3>
          <p className="text-xs text-slate-400">Use “Sync from GitHub” to read this repository&apos;s pull requests, or open one on GitHub.</p>
        </div>
      ) : (
        <div className="rounded-xl border border-slate-800 overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="bg-slate-900 text-slate-400">
              <tr>
                <th className="px-4 py-2 font-medium">Pull request</th>
                <th className="px-4 py-2 font-medium">Branches</th>
                <th className="px-4 py-2 font-medium">Head</th>
                <th className="px-4 py-2 font-medium">Analysis</th>
                <th className="px-4 py-2" />
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800">
              {items.map((pr) => {
                const busy = isActive(pr.active_analysis);
                return (
                  <tr key={pr.id} className="bg-slate-950/40 hover:bg-slate-900/60 align-top" data-testid="pr-row">
                    <td className="px-4 py-3">
                      <Link to={`/pull-requests/${pr.id}`} className="font-medium text-slate-100 hover:text-blue-300">
                        #{pr.pr_number} {pr.title}
                      </Link>
                      <div className="text-[11px] text-slate-500 mt-0.5 flex flex-wrap gap-x-2">
                        <span>{pr.author_username}</span>
                        <span>{pr.state}{pr.is_draft ? ' · draft' : ''}</span>
                        <span>updated {formatDate(pr.github_updated_at)}</span>
                        {pr.github_pr_url && (
                          <a href={pr.github_pr_url} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-0.5 hover:text-slate-300">
                            GitHub <ExternalLink className="w-3 h-3" />
                          </a>
                        )}
                      </div>
                    </td>
                    <td className="px-4 py-3 font-mono text-[11px] text-slate-400">{pr.head_branch} → {pr.base_branch}</td>
                    <td className="px-4 py-3 font-mono text-[11px] text-slate-400">{shortSha(pr.head_sha)}</td>
                    <td className="px-4 py-3"><AnalysisCell pr={pr} /></td>
                    <td className="px-4 py-3 text-right">
                      <button type="button" disabled={busy || pr.state !== 'open' || analyze.isPending}
                        onClick={() => analyze.mutate(pr)}
                        className="inline-flex items-center gap-1 px-2.5 py-1 rounded-md bg-blue-600 hover:bg-blue-500 text-white text-[11px] disabled:opacity-40 disabled:hover:bg-blue-600">
                        <Play className="w-3 h-3" /> Analyze
                      </button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
};
