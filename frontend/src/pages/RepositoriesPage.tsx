import React, { useEffect, useState } from 'react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import {
  Plus,
  FolderSearch,
  Lock,
  Globe,
  Loader2,
  X,
  Github,
  ExternalLink,
  AlertCircle,
  CheckCircle2,
} from 'lucide-react';
import { apiErrorMessage, githubApi, indexingApi, repositoryApi } from '../services/api';
import { startGitHubSignIn, useAuth } from '../hooks/useAuth';
import { Repository } from '../types';
import { RepositoryRow } from '../components/indexing/RepositoryRow';

const ConnectRepositoryModal: React.FC<{ onClose: () => void }> = ({ onClose }) => {
  const queryClient = useQueryClient();
  const [installationId, setInstallationId] = useState<string>('');

  const installationsQuery = useQuery({
    queryKey: ['github-installations'],
    queryFn: githubApi.getInstallations,
  });
  const installations = installationsQuery.data?.installations ?? [];

  useEffect(() => {
    if (!installationId && installations.length > 0) {
      setInstallationId(installations[0].id);
    }
  }, [installationId, installations]);

  const reposQuery = useQuery({
    queryKey: ['github-installation-repositories', installationId],
    queryFn: () => githubApi.getInstallationRepositories(installationId),
    enabled: Boolean(installationId),
  });

  const [indexError, setIndexError] = useState<string | null>(null);
  const connectMutation = useMutation({
    mutationFn: repositoryApi.connectRepository,
    onSuccess: async (connected) => {
      setIndexError(null);
      // A newly connected repository is indexed straight away (starting is idempotent:
      // an already running job is returned instead of a second one).
      if (!connected.is_indexed) {
        try {
          await indexingApi.start(connected.id);
        } catch (error) {
          setIndexError(`Connected ${connected.full_name}, but indexing could not be started: `
            + `${apiErrorMessage(error)} Use "Index" on the repository to try again.`);
        }
        queryClient.invalidateQueries({ queryKey: ['index-status', connected.id] });
      }
      queryClient.invalidateQueries({ queryKey: ['repositories'] });
      queryClient.invalidateQueries({ queryKey: ['github-installation-repositories', installationId] });
    },
  });

  const installUrl = installationsQuery.data?.install_url;

  return (
    <div className="scrim fixed inset-0 z-50 !m-0 flex animate-fade-in items-start justify-center p-4 pt-[12vh]" onClick={onClose}>
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="connect-title"
        onClick={(e) => e.stopPropagation()}
        className="popover w-full max-w-lg"
      >
        <div className="flex items-start justify-between gap-4 border-b border-line px-5 py-4">
          <div>
            <h2 id="connect-title" className="text-base font-semibold text-ink">Connect a repository</h2>
            <p className="meta mt-0.5">Repositories the CodeLens GitHub App can read. It is indexed as soon as you connect it.</p>
          </div>
          <button onClick={onClose} className="btn btn-ghost btn-icon btn-sm -mr-1.5" title="Close" aria-label="Close">
            <X />
          </button>
        </div>
        <div className="space-y-4 px-5 py-4">

        {installationsQuery.isLoading ? (
          <div className="flex items-center gap-2 text-sm text-ink-muted">
            <Loader2 className="h-4 w-4 animate-spin" /> Loading GitHub App installations…
          </div>
        ) : installationsQuery.isError ? (
          <p role="alert" className="callout callout-warn"><AlertCircle /><span>{apiErrorMessage(installationsQuery.error)}</span></p>
        ) : installations.length === 0 ? (
          <div className="space-y-3 text-sm text-ink-soft">
            <p>
              No GitHub App installations are linked to your account yet. Install the CodeLens GitHub
              App on your account or organization and choose which repositories it may read.
            </p>
            {installUrl ? (
              <a
                href={installUrl}
                className="btn btn-primary"
              >
                <Github /> Install the GitHub App <ExternalLink />
              </a>
            ) : (
              <p className="text-ink-muted">
                The install link is unavailable because <code className="code-chip">GITHUB_APP_SLUG</code> is not configured on the backend.
              </p>
            )}
          </div>
        ) : (
          <div className="space-y-4 text-sm">
            <div>
              <label htmlFor="installation" className="field-label">
                GitHub account
              </label>
              <select
                id="installation"
                value={installationId}
                onChange={(e) => setInstallationId(e.target.value)}
                className="input"
              >
                {installations.map((inst) => (
                  <option key={inst.id} value={inst.id}>
                    {inst.account_login} ({inst.account_type})
                  </option>
                ))}
              </select>
            </div>

            <div className="max-h-72 overflow-y-auto rounded-md border border-line divide-y divide-line/70">
              {reposQuery.isLoading ? (
                <div className="flex items-center gap-2 p-4 text-ink-muted">
                  <Loader2 className="h-4 w-4 animate-spin" /> Loading repositories from GitHub…
                </div>
              ) : reposQuery.isError ? (
                <p className="p-4 text-warn">{apiErrorMessage(reposQuery.error)}</p>
              ) : (reposQuery.data ?? []).length === 0 ? (
                <p className="p-4 text-ink-muted">
                  This installation has no repositories granted. Update the App's repository access on GitHub.
                </p>
              ) : (
                (reposQuery.data ?? []).map((repo) => {
                  const pending =
                    connectMutation.isPending &&
                    connectMutation.variables?.github_repo_id === repo.github_repo_id;
                  return (
                    <div key={repo.github_repo_id} className="flex items-center justify-between gap-3 px-3 py-2.5 hover:bg-raised/50">
                      <div className="min-w-0">
                        <div className="font-medium text-ink flex items-center gap-1.5">
                          {repo.is_private ? (
                            <Lock className="h-3 w-3 text-ink-muted" aria-label="Private" />
                          ) : (
                            <Globe className="h-3 w-3 text-ink-faint" aria-label="Public" />
                          )}
                          <span className="truncate">{repo.full_name}</span>
                        </div>
                        {repo.description && (
                          <p className="truncate text-xs text-ink-muted">{repo.description}</p>
                        )}
                      </div>
                      {repo.connected_repository_id ? (
                        <span className="flex shrink-0 items-center gap-1 text-xs text-ok">
                          <CheckCircle2 className="h-3.5 w-3.5" /> Connected
                        </span>
                      ) : (
                        <button
                          onClick={() =>
                            connectMutation.mutate({
                              installation_id: installationId,
                              github_repo_id: repo.github_repo_id,
                            })
                          }
                          disabled={connectMutation.isPending}
                          className="btn btn-secondary btn-sm"
                        >
                          {pending && <Loader2 className="animate-spin" />}
                          <span>Connect</span>
                        </button>
                      )}
                    </div>
                  );
                })
              )}
            </div>

            {indexError && (
              <p role="alert" className="callout callout-warn"><AlertCircle /><span>{indexError}</span></p>
            )}
            {connectMutation.isError && (
              <p className="callout callout-bad">
                <AlertCircle /> <span>{apiErrorMessage(connectMutation.error)}</span>
              </p>
            )}
            {installUrl && (
              <a href={installUrl} className="link inline-flex items-center gap-1 text-xs">
                Install on another account or change repository access <ExternalLink className="h-3 w-3" />
              </a>
            )}
          </div>
        )}
        </div>
      </div>
    </div>
  );
};

export const RepositoriesPage: React.FC = () => {
  const queryClient = useQueryClient();
  const { isAuthenticated, isLoading: authLoading } = useAuth();
  const [isModalOpen, setIsModalOpen] = useState(false);
  const [signInError, setSignInError] = useState<string | null>(null);

  const { data: repositories, isLoading, isError, error } = useQuery({
    queryKey: ['repositories'],
    queryFn: repositoryApi.getRepositories,
    enabled: isAuthenticated,
  });

  const disconnectMutation = useMutation({
    mutationFn: repositoryApi.disconnectRepository,
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['repositories'] });
      queryClient.invalidateQueries({ queryKey: ['github-installation-repositories'] });
    },
  });

  const handleSignIn = async () => {
    setSignInError(null);
    try {
      await startGitHubSignIn();
    } catch (err) {
      setSignInError(apiErrorMessage(err, 'Sign-in is unavailable.'));
    }
  };

  return (
    <div className="page">
      <div className="page-header">
        <div>
          <h1 className="page-title">Repositories</h1>
          <p className="page-lede">
            Connect GitHub repositories, index their source code and follow indexing as it runs. Access is read-only:
            CodeLens never changes code, branches or pull requests.
          </p>
        </div>
        {isAuthenticated && (
          <button
            onClick={() => setIsModalOpen(true)}
            className="btn btn-primary"
          >
            <Plus />
            <span>Connect Repository</span>
          </button>
        )}
      </div>

      {authLoading || (isAuthenticated && isLoading) ? (
        <div className="panel flex items-center justify-center gap-2 p-12 text-sm text-ink-muted">
          <Loader2 className="h-4 w-4 animate-spin" />
          <span>Loading repositories…</span>
        </div>
      ) : !isAuthenticated ? (
        <div className="panel empty">
          <div className="empty-mark">
            <Github />
          </div>
          <div>
            <h2 className="empty-title">Sign in to manage repositories</h2>
            <p className="empty-text">
              Sign in with GitHub to see the repositories your CodeLens GitHub App installations can read.
            </p>
          </div>
          <button
            onClick={handleSignIn}
            className="btn btn-primary mt-5"
          >
            <Github />
            <span>Sign in with GitHub</span>
          </button>
          {signInError && <p role="alert" className="mt-3 text-xs text-warn">{signInError}</p>}
        </div>
      ) : isError ? (
        <div role="alert" className="callout callout-bad">
          <AlertCircle /> <span>{apiErrorMessage(error)}</span>
        </div>
      ) : repositories && repositories.length > 0 ? (
        <div className="panel overflow-hidden">
          <div aria-hidden className="hidden grid-cols-[minmax(0,1fr)_13rem_18rem] gap-x-6 border-b border-line bg-sunken px-4 py-2 text-xs font-medium text-ink-muted md:grid">
            <span className="pl-7">Repository</span>
            <span>Index</span>
            <span className="sr-only">Actions</span>
          </div>
          <ul aria-label="Connected repositories">
            {repositories.map((repo: Repository) => (
              <RepositoryRow
                key={repo.id}
                repo={repo}
                disconnecting={disconnectMutation.isPending}
                onDisconnect={(r) => {
                  if (window.confirm(`Disconnect ${r.full_name}? Indexed data in CodeLens will be deleted. The GitHub repository is not affected.`)) {
                    disconnectMutation.mutate(r.id);
                  }
                }}
              />
            ))}
          </ul>
        </div>
      ) : (
        <div className="panel empty">
          <div className="empty-mark">
            <FolderSearch />
          </div>
          <div>
            <h2 className="empty-title">No Repositories Connected Yet</h2>
            <p className="empty-text">
              Connect a GitHub repository to index its code. You can then ask questions about it, explore its
              dependencies and get pull requests analysed.
            </p>
          </div>
          <button
            onClick={() => setIsModalOpen(true)}
            className="btn btn-primary mt-5"
          >
            <Plus />
            <span>Connect a repository</span>
          </button>
        </div>
      )}

      {isModalOpen && isAuthenticated && <ConnectRepositoryModal onClose={() => setIsModalOpen(false)} />}
    </div>
  );
};
