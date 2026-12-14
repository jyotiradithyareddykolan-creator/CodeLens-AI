import React, { useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { AlertCircle, ExternalLink, GitBranch, Github, GitPullRequest, Info, Loader2, Play, RefreshCw } from 'lucide-react';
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
      <div className="min-w-[10rem] space-y-1.5">
        <div className="flex items-center gap-2">
          <StatusBadge status={active.status} />
          <span className="text-xs text-ink-muted">
            {active.phase ? PHASE_LABEL[active.phase] ?? active.phase : 'Waiting for a worker'}
          </span>
        </div>
        <div className="h-1 overflow-hidden rounded-full bg-raised" role="progressbar" aria-valuenow={active.progress}
          aria-valuemin={0} aria-valuemax={100}>
          <div className="h-full rounded-full bg-info transition-[width] duration-500" style={{ width: `${Math.max(3, active.progress)}%` }} />
        </div>
      </div>
    );
  }
  if (!latest) return <span className="text-xs text-ink-faint">Not analysed</span>;
  if (latest.status !== 'completed') {
    return (
      <div className="space-y-1">
        <StatusBadge status={latest.status} />
        {latest.error_message && <p className="max-w-[14rem] truncate text-xs text-bad" title={latest.error_message}>{latest.error_message}</p>}
      </div>
    );
  }
  const counts = latest.counts;
  return (
    <div className="flex flex-wrap items-center gap-2">
      <RiskBadge level={latest.risk_level} score={latest.risk_score} />
      <span className="num text-xs text-ink-muted">
        {counts ? `${counts.confirmed} confirmed · ${counts.potential} potential` : `${latest.total_findings} findings`}
      </span>
      {!latest.is_current && <span className="text-xs text-warn" title="The pull request has new commits since this analysis">outdated</span>}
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
      <div className="panel empty">
        <div className="empty-mark"><GitPullRequest /></div>
        <h2 className="empty-title">Sign in to analyse pull requests</h2>
        <p className="empty-text">CodeLens reads each pull request&apos;s diff and reports risks. It never comments or merges.</p>
        {authLoading ? <Loader2 className="mt-5 h-4 w-4 animate-spin text-ink-muted" /> : (
          <button type="button" onClick={() => startGitHubSignIn().catch(() => undefined)} className="btn btn-primary mt-5">
            <Github /> Sign in with GitHub
          </button>
        )}
      </div>
    );
  }
  if (repositories.isLoading) {
    return <div className="flex items-center justify-center gap-2 p-10 text-sm text-ink-muted"><Loader2 className="h-4 w-4 animate-spin" /> Loading repositories…</div>;
  }
  if (repositories.isError) {
    return <div role="alert" className="callout callout-bad"><AlertCircle /><span>{apiErrorMessage(repositories.error)}</span></div>;
  }
  if (repos.length === 0) {
    return (
      <div className="panel empty">
        <div className="empty-mark"><GitBranch /></div>
        <h2 className="empty-title">No connected repositories</h2>
        <p className="empty-text">Pull requests are read from connected repositories.</p>
        <Link to="/repositories" className="btn btn-primary mt-5">Connect a repository</Link>
      </div>
    );
  }

  const items = list.data?.items ?? [];
  return (
    <div className="page">
      <div className="page-header">
        <div>
          <h1 className="page-title">Pull requests</h1>
          <p className="page-lede">
            Read-only analysis of each pull request&apos;s diff. CodeLens never comments on, reviews or merges pull requests.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <label className="sr-only" htmlFor="pr-repo">Repository</label>
          <select id="pr-repo" value={repoId ?? ''} onChange={(e) => setRoute({ repo: e.target.value })}
            className="input w-auto max-w-[16rem]">
            {repos.map((r) => <option key={r.id} value={r.id}>{r.full_name}</option>)}
          </select>
          <div className="segmented" role="group" aria-label="State">
            {STATES.map((s) => (
              <button key={s} type="button" aria-pressed={state === s} onClick={() => setRoute({ state: s })} className="capitalize">
                {s}
              </button>
            ))}
          </div>
          <button type="button" onClick={() => sync.mutate()} disabled={!repoId || sync.isPending}
            className="btn btn-secondary">
            {sync.isPending ? <Loader2 className="animate-spin" /> : <RefreshCw />}
            Sync from GitHub
          </button>
        </div>
      </div>

      {list.data && !list.data.repository_indexed && (
        <div className="callout callout-warn">
          <AlertCircle /><span>This repository is not indexed yet. Diffs are still analysed, but missing-test checks, affected importers and
          repository context need an index. <Link to="/repositories" className="link">Index it</Link>.</span>
        </div>
      )}
      {message && (
        <div role={message.tone === 'error' ? 'alert' : 'status'}
          className={`callout ${message.tone === 'error' ? 'callout-bad' : 'callout-info'}`}>
          {message.tone === 'error' ? <AlertCircle /> : <Info />}<span>{message.text}</span>
        </div>
      )}

      {list.isLoading ? (
        <div className="panel flex items-center justify-center gap-2 p-10 text-sm text-ink-muted"><Loader2 className="h-4 w-4 animate-spin" /> Loading pull requests…</div>
      ) : list.isError ? (
        <div role="alert" className="callout callout-bad items-center">
          <AlertCircle /><span className="flex-1">{apiErrorMessage(list.error, 'Could not load pull requests.')}</span>
          <button type="button" onClick={() => list.refetch()} className="btn btn-secondary btn-sm">Retry</button>
        </div>
      ) : items.length === 0 ? (
        <div className="panel empty">
          <div className="empty-mark"><GitPullRequest /></div>
          <h2 className="empty-title">No {state === 'all' ? '' : `${state} `}pull requests</h2>
          <p className="empty-text">Use Sync from GitHub to read this repository&apos;s pull requests. New ones are picked up automatically when they are opened.</p>
        </div>
      ) : (
        <div className="panel overflow-x-auto">
          <table className="data-table">
            <thead>
              <tr>
                <th className="pl-4">Pull request</th>
                <th>Branches</th>
                <th>Head</th>
                <th>Analysis</th>
                <th className="pr-4"><span className="sr-only">Actions</span></th>
              </tr>
            </thead>
            <tbody>
              {items.map((pr) => {
                const busy = isActive(pr.active_analysis);
                return (
                  <tr key={pr.id} className="align-top" data-testid="pr-row">
                    <td className="py-3 pl-4">
                      <Link to={`/pull-requests/${pr.id}`} className="font-medium text-ink hover:text-accent">
                        #{pr.pr_number} {pr.title}
                      </Link>
                      <div className="mt-1 flex flex-wrap gap-x-3 text-xs text-ink-faint">
                        <span>{pr.author_username}</span>
                        <span>{pr.state}{pr.is_draft ? ' · draft' : ''}</span>
                        <span>updated {formatDate(pr.github_updated_at)}</span>
                        {pr.github_pr_url && (
                          <a href={pr.github_pr_url} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-0.5 hover:text-ink-soft">
                            GitHub <ExternalLink className="h-3 w-3" />
                          </a>
                        )}
                      </div>
                    </td>
                    <td className="py-3"><span className="block max-w-[15rem] truncate whitespace-nowrap font-mono text-xs text-ink-muted" title={`${pr.head_branch} → ${pr.base_branch}`}>{pr.head_branch} → {pr.base_branch}</span></td>
                    <td className="py-3 font-mono text-xs text-ink-muted">{shortSha(pr.head_sha)}</td>
                    <td className="py-3"><AnalysisCell pr={pr} /></td>
                    <td className="py-3 pr-4 text-right">
                      <button type="button" disabled={busy || pr.state !== 'open' || analyze.isPending}
                        onClick={() => analyze.mutate(pr)}
                        className="btn btn-secondary btn-sm">
                        <Play /> Analyze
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
