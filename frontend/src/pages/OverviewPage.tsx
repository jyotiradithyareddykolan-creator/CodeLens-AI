import React from 'react';
import { useQuery } from '@tanstack/react-query';
import { apiErrorMessage, pullRequestApi, repositoryApi } from '../services/api';
import { SystemStatusPanel } from '../components/overview/SystemStatusPanel';
import { useAuth } from '../hooks/useAuth';
import { AlertTriangle, Info } from 'lucide-react';

export const OverviewPage: React.FC = () => {
  const { isAuthenticated } = useAuth();
  const repositoriesQuery = useQuery({
    queryKey: ['repositories'],
    queryFn: repositoryApi.getRepositories,
    enabled: isAuthenticated,
  });
  // Only the count is needed: one row is enough to read `total`.
  const reportsQuery = useQuery({
    queryKey: ['pr-analyses', 'count', 'completed'],
    queryFn: () => pullRequestApi.history({ status: 'completed', limit: 1 }),
    enabled: isAuthenticated,
  });
  const repositories = repositoriesQuery.data;
  const signedIn = (value: number | undefined) => (isAuthenticated && value !== undefined ? String(value) : '—');
  const sum = (key: 'total_files' | 'total_chunks') => repositories?.reduce((total, r) => total + r[key], 0);
  const loadError = repositoriesQuery.isError ? repositoriesQuery.error : reportsQuery.isError ? reportsQuery.error : null;

  const lead = { name: 'Indexed Code Chunks', value: signedIn(sum('total_chunks')) };
  const secondary = [
    { name: 'Connected Repositories', value: signedIn(repositories?.length) },
    { name: 'Indexed Source Files', value: signedIn(sum('total_files')) },
    { name: 'Completed PR Reports', value: signedIn(reportsQuery.data?.total) },
  ];

  return (
    <div className="page">
      <div className="page-header">
        <div>
          <h1 className="page-title">Overview</h1>
          <p className="page-lede">
            What CodeLens has indexed from your repositories, and whether the services behind it are running.
          </p>
        </div>
      </div>

      {loadError && (
        <p role="alert" className="callout callout-warn">
          <AlertTriangle />
          <span>Some figures could not be loaded: {apiErrorMessage(loadError)}</span>
        </p>
      )}

      <section aria-label="Index totals" className="panel grid overflow-hidden md:grid-cols-[minmax(0,1.15fr)_minmax(0,1fr)]">
        <div className="flex flex-col justify-between gap-6 p-5 sm:p-6">
          <div className="flex flex-col-reverse gap-1.5">
            <p className="text-sm text-ink-muted">{lead.name}</p>
            <p className="num font-display text-[44px] font-semibold leading-[1] tracking-[-0.03em] text-ink">{lead.value}</p>
          </div>
          <p className="max-w-[42ch] text-xs leading-5 text-ink-muted">
            {isAuthenticated && repositories
              ? `Searchable code from ${sum('total_files') ?? 0} source files in ${repositories.length} ${repositories.length === 1 ? 'repository' : 'repositories'}. Codebase chat and pull request reviews read from this index.`
              : 'Code chunks are the searchable pieces of your source that codebase chat and pull request reviews read from.'}
          </p>
        </div>
        <dl className="divide-y divide-line border-t border-line bg-sunken md:border-l md:border-t-0">
          {secondary.map((stat) => (
            <div key={stat.name} className="flex items-baseline justify-between gap-4 px-5 py-4 sm:px-6">
              <dt className="text-sm text-ink-soft">{stat.name}</dt>
              <dd className="num font-display text-xl font-semibold tracking-[-0.01em] text-ink">{stat.value}</dd>
            </div>
          ))}
        </dl>
      </section>

      {!isAuthenticated && (
        <p className="callout callout-info">
          <Info />
          <span>Sign in with GitHub to see totals for your own repositories and the status of the CodeLens services.</span>
        </p>
      )}

      {/* Service details are for signed-in users only; the API withholds them from anonymous callers. */}
      {isAuthenticated && <SystemStatusPanel />}
    </div>
  );
};
