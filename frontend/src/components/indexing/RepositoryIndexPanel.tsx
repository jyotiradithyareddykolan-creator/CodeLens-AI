import React, { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { FileCode, Loader2, Search } from 'lucide-react';
import { apiErrorMessage, indexingApi } from '../../services/api';
import { IndexingStatus } from '../../types';
import { IndexRunSummary } from './IndexRunSummary';
import { formatDateTime, JobHistory } from './JobHistory';
import { shortSha } from './runSummary';

const Stat: React.FC<{ label: string; value: React.ReactNode }> = ({ label, value }) => (
  <div className="min-w-0 bg-surface px-3 py-2.5">
    <dt className="text-xs text-ink-muted">{label}</dt>
    <dd className="mt-0.5 truncate text-sm text-ink num">{value}</dd>
  </div>
);

export function targetLabel(status: IndexingStatus | undefined, pendingTarget: string | null): string {
  if (pendingTarget) return shortSha(pendingTarget);
  const target = status?.target_commit_sha;
  if (target && target !== status?.last_indexed_commit) return `${shortSha(target)} (not indexed)`;
  return 'up to date';
}

export function graphLabel(status?: IndexingStatus): string {
  if (!status?.graph_status || status.graph_status === 'none') return 'not built';
  if (status.graph_status === 'ready') return `current (${shortSha(status.graph_commit_sha)})`;
  if (status.graph_status === 'stale') return 'older than the index';
  if (status.graph_status === 'needs_rebuild') return 'needs rebuild';
  return status.graph_status;
}

/** Indexing details for one repository: last snapshot, latest job, files and their chunks. */
export const RepositoryIndexPanel: React.FC<{ repoId: string; status?: IndexingStatus }> = ({ repoId, status }) => {
  const [filter, setFilter] = useState('');
  const [selectedFile, setSelectedFile] = useState<string | null>(null);
  const files = useQuery({
    queryKey: ['index-files', repoId, filter, status?.last_indexed_commit],
    queryFn: () => indexingApi.files(repoId, filter || undefined),
    enabled: Boolean(status?.is_indexed),
  });
  const chunks = useQuery({
    queryKey: ['index-chunks', repoId, selectedFile],
    queryFn: () => indexingApi.chunks(repoId, selectedFile as string),
    enabled: Boolean(selectedFile),
  });
  const job = status?.active_job ?? status?.latest_job;
  // A target only means "waiting" while a job is queued or running (a failed run leaves it behind).
  const pendingTarget = status?.active_job && status.target_commit_sha
    && status.target_commit_sha !== status.last_indexed_commit ? status.target_commit_sha : null;

  return (
    <div className="space-y-4 border-t border-line bg-canvas/60 px-4 py-4 sm:pl-10" data-testid="index-panel">
      <dl className="grid grid-cols-2 gap-px overflow-hidden rounded-md border border-line bg-line md:grid-cols-4">
        <Stat label="Indexed commit" value={shortSha(status?.last_indexed_commit)} />
        <Stat label="Branch" value={status?.indexed_ref ?? '—'} />
        <Stat label="Last successful run" value={formatDateTime(status?.last_indexed_at)} />
        <Stat label="Embeddings" value={status?.embeddings_enabled ? 'enabled' : 'disabled'} />
        <Stat label="Indexed files" value={status?.total_files ?? 0} />
        <Stat label="Chunks" value={status?.total_chunks ?? 0} />
        <Stat label="Target commit" value={targetLabel(status, pendingTarget)} />
        <Stat label="Dependency graph" value={graphLabel(status)} />
      </dl>
      {pendingTarget && (
        <p className="callout callout-info" data-testid="pending-target">
          Commit {shortSha(pendingTarget)}{status?.target_ref ? ` on ${status.target_ref}` : ''} is waiting to be
          indexed. Until then, search, chat and the dependency graph use commit {shortSha(status?.last_indexed_commit)}.
        </p>
      )}
      {status && !status.embeddings_enabled && (
        <p className="callout callout-warn">
          GEMINI_API_KEY is not configured on the backend: files are parsed and chunked, but no embeddings are
          generated. Run indexing again after adding the key to fill them in.
        </p>
      )}
      {job ? <IndexRunSummary job={job} wasIndexed={Boolean(status?.is_indexed)} />
        : <p className="text-sm text-ink-muted">This repository has not been indexed yet.</p>}

      <JobHistory
        repoId={repoId}
        hasActiveJob={Boolean(status?.active_job)}
        refreshKey={`${status?.latest_job?.id ?? ''}:${status?.latest_job?.status ?? ''}`}
      />

      {status?.is_indexed && (
        <div className="grid gap-3 md:grid-cols-2">
          <div className="space-y-2">
            <label className="relative block">
              <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-ink-faint" />
              <input
                aria-label="Filter indexed files"
                value={filter}
                onChange={(e) => setFilter(e.target.value)}
                placeholder="Filter files by path"
                className="input pl-8"
              />
            </label>
            <div className="max-h-72 divide-y divide-line/70 overflow-y-auto rounded-md border border-line bg-surface">
              {files.isLoading ? (
                <div className="flex items-center gap-2 p-3 text-xs text-ink-muted">
                  <Loader2 className="h-3.5 w-3.5 animate-spin" /> Loading files…
                </div>
              ) : files.isError ? (
                <p className="p-3 text-xs text-warn">{apiErrorMessage(files.error)}</p>
              ) : (files.data ?? []).length === 0 ? (
                <p className="p-3 text-xs text-ink-muted">No indexed files match.</p>
              ) : (
                (files.data ?? []).map((f) => (
                  <button
                    key={f.id}
                    type="button"
                    onClick={() => setSelectedFile(f.id)}
                    aria-current={selectedFile === f.id ? 'true' : undefined}
                    className={`flex w-full justify-between gap-2 px-3 py-1.5 text-left text-xs transition-colors hover:bg-raised ${
                      selectedFile === f.id ? 'bg-raised shadow-[inset_2px_0_0_rgb(var(--c-accent))]' : ''
                    }`}
                  >
                    <span className="flex items-center gap-1.5 truncate text-ink-soft">
                      <FileCode className="h-3.5 w-3.5 shrink-0 text-ink-faint" />
                      <span className="truncate font-mono text-[12px]">{f.file_path}</span>
                    </span>
                    <span className="num shrink-0 text-ink-faint">
                      {f.chunk_count} chunks{f.has_parse_errors ? ' · parse errors' : ''}
                    </span>
                  </button>
                ))
              )}
            </div>
          </div>
          <div className="max-h-80 overflow-y-auto rounded-md border border-line bg-surface">
            {!selectedFile ? (
              <p className="p-3 text-xs text-ink-muted">Select a file to see its chunks.</p>
            ) : chunks.isLoading ? (
              <div className="flex items-center gap-2 p-3 text-xs text-ink-muted">
                <Loader2 className="h-3.5 w-3.5 animate-spin" /> Loading chunks…
              </div>
            ) : chunks.isError ? (
              <p className="p-3 text-xs text-warn">{apiErrorMessage(chunks.error)}</p>
            ) : (
              <ul className="divide-y divide-line/70">
                {(chunks.data ?? []).map((c) => (
                  <li key={c.id} className="space-y-1.5 p-2.5">
                    <div className="flex justify-between gap-2 text-2xs text-ink-muted">
                      <span>
                        <span className="text-ink">{c.qualified_name ?? c.chunk_type}</span> · {c.chunk_type}
                        {c.part_count > 1 ? ` (part ${c.part_index + 1}/${c.part_count})` : ''}
                      </span>
                      <span className="num shrink-0">
                        L{c.start_line}–{c.end_line} · ~{c.token_count} tok{c.has_embedding ? '' : ' · no embedding'}
                      </span>
                    </div>
                    <pre className="max-h-40 overflow-x-auto rounded border border-line/70 bg-canvas p-2 text-2xs leading-[1.55] text-ink-soft">
                      {c.content}
                    </pre>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </div>
      )}
    </div>
  );
};
