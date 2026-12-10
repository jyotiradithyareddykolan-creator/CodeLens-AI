import React, { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { FileCode, Loader2, Search } from 'lucide-react';
import { apiErrorMessage, indexingApi } from '../../services/api';
import { IndexingStatus } from '../../types';
import { IndexRunSummary } from './IndexRunSummary';
import { formatDateTime, JobHistory } from './JobHistory';
import { shortSha } from './runSummary';

const Stat: React.FC<{ label: string; value: React.ReactNode }> = ({ label, value }) => (
  <div className="rounded-lg bg-slate-950/60 border border-slate-800 px-3 py-2">
    <div className="text-[10px] uppercase tracking-wide text-slate-500">{label}</div>
    <div className="text-sm font-mono text-slate-200">{value}</div>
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
    <div className="p-4 space-y-4 bg-slate-950/40 border-t border-slate-800" data-testid="index-panel">
      <div className="grid grid-cols-2 md:grid-cols-4 gap-2">
        <Stat label="Indexed commit" value={shortSha(status?.last_indexed_commit)} />
        <Stat label="Branch" value={status?.indexed_ref ?? '—'} />
        <Stat label="Last successful run" value={formatDateTime(status?.last_indexed_at)} />
        <Stat label="Embeddings" value={status?.embeddings_enabled ? 'enabled' : 'disabled'} />
        <Stat label="Indexed files" value={status?.total_files ?? 0} />
        <Stat label="Chunks" value={status?.total_chunks ?? 0} />
        <Stat label="Target commit" value={targetLabel(status, pendingTarget)} />
        <Stat label="Dependency graph" value={graphLabel(status)} />
      </div>
      {pendingTarget && (
        <p className="text-xs text-blue-300" data-testid="pending-target">
          Commit {shortSha(pendingTarget)}{status?.target_ref ? ` on ${status.target_ref}` : ''} is waiting to be
          indexed. Until then, search, chat and the dependency graph use commit {shortSha(status?.last_indexed_commit)}.
        </p>
      )}
      {status && !status.embeddings_enabled && (
        <p className="text-xs text-amber-400">
          GEMINI_API_KEY is not configured on the backend: files are parsed and chunked, but no embeddings are
          generated. Run indexing again after adding the key to fill them in.
        </p>
      )}
      {job ? <IndexRunSummary job={job} wasIndexed={Boolean(status?.is_indexed)} />
        : <p className="text-xs text-slate-400">This repository has not been indexed yet.</p>}

      <JobHistory
        repoId={repoId}
        hasActiveJob={Boolean(status?.active_job)}
        refreshKey={`${status?.latest_job?.id ?? ''}:${status?.latest_job?.status ?? ''}`}
      />

      {status?.is_indexed && (
        <div className="grid md:grid-cols-2 gap-3">
          <div className="space-y-2">
            <label className="flex items-center gap-2 rounded-lg bg-slate-950 border border-slate-800 px-2 py-1.5">
              <Search className="w-3.5 h-3.5 text-slate-500" />
              <input
                aria-label="Filter indexed files"
                value={filter}
                onChange={(e) => setFilter(e.target.value)}
                placeholder="Filter files by path"
                className="bg-transparent text-xs text-slate-200 w-full focus:outline-none"
              />
            </label>
            <div className="max-h-72 overflow-y-auto rounded-lg border border-slate-800 divide-y divide-slate-800/60">
              {files.isLoading ? (
                <div className="p-3 text-xs text-slate-400 flex items-center gap-2">
                  <Loader2 className="w-3.5 h-3.5 animate-spin" /> Loading files...
                </div>
              ) : files.isError ? (
                <p className="p-3 text-xs text-amber-400">{apiErrorMessage(files.error)}</p>
              ) : (files.data ?? []).length === 0 ? (
                <p className="p-3 text-xs text-slate-400">No indexed files match.</p>
              ) : (
                (files.data ?? []).map((f) => (
                  <button
                    key={f.id}
                    type="button"
                    onClick={() => setSelectedFile(f.id)}
                    className={`w-full text-left px-3 py-1.5 text-xs flex justify-between gap-2 hover:bg-slate-800/50 ${
                      selectedFile === f.id ? 'bg-slate-800/70' : ''
                    }`}
                  >
                    <span className="flex items-center gap-1.5 truncate text-slate-200">
                      <FileCode className="w-3.5 h-3.5 text-blue-400 shrink-0" />
                      <span className="truncate">{f.file_path}</span>
                    </span>
                    <span className="shrink-0 font-mono text-slate-500">
                      {f.chunk_count} chunks{f.has_parse_errors ? ' · parse errors' : ''}
                    </span>
                  </button>
                ))
              )}
            </div>
          </div>
          <div className="max-h-80 overflow-y-auto rounded-lg border border-slate-800">
            {!selectedFile ? (
              <p className="p-3 text-xs text-slate-400">Select a file to see its chunks.</p>
            ) : chunks.isLoading ? (
              <div className="p-3 text-xs text-slate-400 flex items-center gap-2">
                <Loader2 className="w-3.5 h-3.5 animate-spin" /> Loading chunks...
              </div>
            ) : chunks.isError ? (
              <p className="p-3 text-xs text-amber-400">{apiErrorMessage(chunks.error)}</p>
            ) : (
              <ul className="divide-y divide-slate-800/60">
                {(chunks.data ?? []).map((c) => (
                  <li key={c.id} className="p-2 space-y-1">
                    <div className="flex justify-between text-[11px] text-slate-400">
                      <span>
                        <span className="text-slate-200">{c.qualified_name ?? c.chunk_type}</span> · {c.chunk_type}
                        {c.part_count > 1 ? ` (part ${c.part_index + 1}/${c.part_count})` : ''}
                      </span>
                      <span className="font-mono">
                        L{c.start_line}–{c.end_line} · ~{c.token_count} tok{c.has_embedding ? '' : ' · no embedding'}
                      </span>
                    </div>
                    <pre className="text-[11px] leading-snug text-slate-300 bg-slate-950 rounded p-2 overflow-x-auto max-h-40">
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
