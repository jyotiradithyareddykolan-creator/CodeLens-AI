import React, { useState } from 'react';
import { Link } from 'react-router-dom';
import { ChevronDown, ChevronRight, GitBranch, Globe, Lock, MessageSquareText, Trash2 } from 'lucide-react';
import { Repository } from '../../types';
import { IndexStatusBadge } from './IndexStatusBadge';
import { IndexingControls } from './IndexingControls';
import { RepositoryIndexPanel } from './RepositoryIndexPanel';
import { useIndexStatus } from './useIndexStatus';

interface Props {
  repo: Repository;
  onDisconnect: (repo: Repository) => void;
  disconnecting: boolean;
}

/** One connected repository with live indexing status, controls and details. */
export const RepositoryRow: React.FC<Props> = ({ repo, onDisconnect, disconnecting }) => {
  const [expanded, setExpanded] = useState(false);
  const { data: status, isError } = useIndexStatus(repo.id);
  const files = status?.total_files ?? repo.total_files;
  const chunks = status?.total_chunks ?? repo.total_chunks;
  const commit = status?.last_indexed_commit ?? repo.last_indexed_commit;

  const indexed = chunks > 0 && (status?.is_indexed ?? repo.is_indexed);

  return (
    <li data-testid={`repo-row-${repo.id}`} className="border-t border-line first:border-t-0">
      <div
        className={`grid gap-x-6 gap-y-3 px-4 py-3.5 transition-colors md:grid-cols-[minmax(0,1fr)_13rem_18rem] md:items-center ${
          expanded ? 'bg-sunken' : 'hover:bg-sunken/70'
        }`}
      >
        <div className="flex min-w-0 items-start gap-2">
          <button
            type="button"
            onClick={() => setExpanded((v) => !v)}
            aria-expanded={expanded}
            aria-label={`${expanded ? 'Hide' : 'Show'} indexing details for ${repo.full_name}`}
            className="btn btn-ghost btn-icon btn-sm -ml-1.5 mt-[-3px]"
          >
            {expanded ? <ChevronDown /> : <ChevronRight />}
          </button>
          <div className="min-w-0">
            <button type="button" onClick={() => setExpanded((v) => !v)} tabIndex={-1}
                    className="max-w-full truncate text-left text-sm font-semibold text-ink hover:underline">
              {repo.full_name}
            </button>
            {repo.description && <p className="mt-0.5 truncate text-xs text-ink-muted">{repo.description}</p>}
            <p className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-2xs text-ink-muted">
              <span className="inline-flex items-center gap-1 font-mono text-ink-soft">
                <GitBranch className="h-3 w-3 text-ink-faint" />
                {repo.default_branch}
              </span>
              {repo.is_private ? (
                <span className="inline-flex items-center gap-1"><Lock className="h-3 w-3 text-ink-faint" /> Private</span>
              ) : (
                <span className="inline-flex items-center gap-1"><Globe className="h-3 w-3 text-ink-faint" /> Public</span>
              )}
            </p>
          </div>
        </div>

        <div className="min-w-0 pl-7 md:pl-0">
          <IndexStatusBadge status={status} fallbackStatus={repo.indexing_status} />
          {isError && <p className="mt-1 text-xs text-warn">Status unavailable</p>}
          <p className="num mt-1.5 flex flex-wrap gap-x-2 text-2xs text-ink-muted">
            <span>{files} files / {chunks} chunks</span>
            {commit && <span className="font-mono text-ink-faint" title={commit}>@ {commit.slice(0, 10)}</span>}
          </p>
        </div>

        <div className="flex flex-wrap items-start gap-1.5 pl-7 md:justify-end md:pl-0">
          <IndexingControls repoId={repo.id} status={status} />
          {indexed && (
            <Link to={`/chat?repo=${repo.id}`} title="Ask questions about this repository" className="btn btn-secondary btn-sm">
              <MessageSquareText /> Ask
            </Link>
          )}
          <button
            type="button"
            onClick={() => onDisconnect(repo)}
            disabled={disconnecting}
            title="Disconnect repository"
            aria-label={`Disconnect ${repo.full_name}`}
            className="btn btn-ghost btn-icon btn-sm hover:!bg-bad-soft hover:!text-bad"
          >
            <Trash2 />
          </button>
        </div>
      </div>
      {expanded && (
        <div className="border-t border-line bg-sunken">
          <RepositoryIndexPanel repoId={repo.id} status={status} />
        </div>
      )}
    </li>
  );
};
