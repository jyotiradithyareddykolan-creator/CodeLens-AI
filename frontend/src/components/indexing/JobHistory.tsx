import React, { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { AlertCircle, ChevronDown, ChevronRight, Loader2, RotateCcw } from 'lucide-react';
import { apiErrorMessage, indexingApi } from '../../services/api';
import { IndexingJob } from '../../types';
import { phaseLabel } from './IndexStatusBadge';
import { useIndexingActions } from './useIndexStatus';

export const JOB_HISTORY_PAGE_SIZE = 10;

const STATUS_STYLES: Record<string, string> = {
  queued: '',
  running: 'badge-info',
  succeeded: 'badge-ok',
  failed: 'badge-bad',
  superseded: 'text-ink-muted',
};

const MODE_LABELS: Record<string, string> = {
  initial: 'initial', incremental: 'incremental', full: 'full rebuild', noop: 'no changes', superseded: 'superseded',
};

export function formatDateTime(value?: string | null): string {
  if (!value) return '—';
  const date = new Date(value);
  return Number.isNaN(date.getTime())
    ? '—'
    : date.toLocaleString([], { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', second: '2-digit' });
}

/** Human-readable duration between start and finish ("8s", "8m 16s", "1h 2m"). */
export function formatDuration(start?: string | null, end?: string | null): string {
  if (!start || !end) return '—';
  const ms = Date.parse(end) - Date.parse(start);
  if (!Number.isFinite(ms) || ms < 0) return '—';
  const total = Math.round(ms / 1000);
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  if (h) return `${h}h ${m}m`;
  if (m) return `${m}m ${s}s`;
  return `${s}s`;
}

const shortSha = (sha?: string | null) => (sha ? sha.slice(0, 10) : '—');

const JobDetails: React.FC<{ job: IndexingJob; canRetry: boolean; onRetry: () => void; retrying: boolean }> = ({
  job, canRetry, onRetry, retrying,
}) => {
  const skipped = (job.stats?.skipped_by_reason ?? {}) as Record<string, number>;
  const stats = job.stats ?? {};
  return (
    <div className="space-y-1.5 bg-canvas/60 px-3 pb-3 pl-8 pt-2 text-xs text-ink-muted" data-testid={`job-details-${job.id}`}>
      <div className="flex flex-wrap gap-x-4 gap-y-1">
        <span>Commit <code className="code-chip">{job.commit_sha ?? '—'}</code></span>
        {job.base_commit_sha && <span>Previous <code className="code-chip">{shortSha(job.base_commit_sha)}</code></span>}
        <span>Trigger: {job.trigger}{job.force_full ? ' (full re-index)' : ''}</span>
        <span>Attempts: {job.attempts}</span>
        {(job.status === 'running' || job.status === 'queued') && <span>Phase: {phaseLabel(job.phase)}</span>}
      </div>
      <div className="flex flex-wrap gap-x-4 gap-y-1">
        <span>Eligible files: {job.files_total}</span>
        <span>Changed: {job.files_changed}</span>
        <span>Processed: {job.files_processed}</span>
        <span>Indexed: {job.files_indexed}</span>
        <span>Skipped: {job.files_skipped}</span>
        <span>Failed downloads: {job.files_failed}</span>
        <span>Removed: {job.files_deleted}</span>
        <span>Chunks: {job.chunks_total}</span>
      </div>
      {Object.keys(skipped).length > 0 && (
        <div>Skipped by reason: {Object.entries(skipped).map(([k, v]) => `${k.replace(/_/g, ' ')} ${v}`).join(', ')}</div>
      )}
      {typeof stats.embedding_model === 'string' && (
        <div>
          Embeddings: {String(stats.embedding_model)} · {String(stats.embedding_dimensions)} dims ·{' '}
          {String(stats.embedding_requests ?? 0)} API requests
          {typeof stats.token_estimate_ratio === 'number' && ` · actual/estimated tokens ${stats.token_estimate_ratio}`}
        </div>
      )}
      {typeof stats.embeddings === 'string' && <div className="text-warn">Embeddings {stats.embeddings}</div>}
      {job.error_message && (
        <div className="flex items-start gap-1.5 text-bad" role="alert">
          <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" /> <span>{job.error_message}</span>
        </div>
      )}
      {job.status === 'failed' && (
        <button
          type="button"
          onClick={onRetry}
          disabled={!canRetry || retrying}
          title={canRetry ? 'Start a new job with the same settings' : 'Another indexing job is active'}
          className="btn btn-secondary btn-sm"
        >
          {retrying ? <Loader2 className="animate-spin" /> : <RotateCcw />} Retry this job
        </button>
      )}
    </div>
  );
};

/** Previous indexing runs of a repository, newest first, with expandable details. */
export const JobHistory: React.FC<{ repoId: string; hasActiveJob: boolean; refreshKey?: string }> = ({
  repoId, hasActiveJob, refreshKey,
}) => {
  const [page, setPage] = useState(0);
  const [openJob, setOpenJob] = useState<string | null>(null);
  const { retry } = useIndexingActions(repoId);
  const jobs = useQuery({
    queryKey: ['index-jobs', repoId, page, refreshKey],
    // One extra row tells us whether an older page exists.
    queryFn: () => indexingApi.jobs(repoId, JOB_HISTORY_PAGE_SIZE + 1, page * JOB_HISTORY_PAGE_SIZE),
    refetchInterval: hasActiveJob ? 5000 : false,
  });
  const rows = (jobs.data ?? []).slice(0, JOB_HISTORY_PAGE_SIZE);
  const hasOlder = (jobs.data ?? []).length > JOB_HISTORY_PAGE_SIZE;

  return (
    <section className="space-y-2" aria-label="Indexing history">
      <div className="flex items-center justify-between">
        <h3 className="text-sm font-semibold text-ink">Indexing history</h3>
        <div className="flex items-center gap-1.5 text-xs">
          <button
            type="button"
            onClick={() => setPage((p) => Math.max(0, p - 1))}
            disabled={page === 0}
            className="btn btn-ghost btn-sm"
          >
            Newer
          </button>
          <span className="num px-1 text-ink-faint">Page {page + 1}</span>
          <button
            type="button"
            onClick={() => setPage((p) => p + 1)}
            disabled={!hasOlder}
            className="btn btn-ghost btn-sm"
          >
            Older
          </button>
        </div>
      </div>

      {jobs.isLoading ? (
        <div className="flex items-center gap-2 p-3 text-xs text-ink-muted">
          <Loader2 className="h-3.5 w-3.5 animate-spin" /> Loading history…
        </div>
      ) : jobs.isError ? (
        <p className="p-3 text-xs text-warn">{apiErrorMessage(jobs.error, 'Could not load indexing history.')}</p>
      ) : rows.length === 0 ? (
        <p className="p-3 text-xs text-ink-muted">No indexing runs yet.</p>
      ) : (
        <div className="overflow-x-auto rounded-md border border-line bg-surface">
          <table className="data-table text-xs [&_td]:py-2 [&_th]:py-1.5">
            <thead>
              <tr>
                <th>Status</th>
                <th>Commit</th>
                <th>Started</th>
                <th>Finished</th>
                <th>Duration</th>
                <th>Files changed / eligible</th>
                <th>Embeddings new / reused</th>
              </tr>
            </thead>
            <tbody className="text-ink-soft">
              {rows.map((job) => {
                const open = openJob === job.id;
                return (
                  <React.Fragment key={job.id}>
                    <tr>
                      <td>
                        <button
                          type="button"
                          onClick={() => setOpenJob(open ? null : job.id)}
                          aria-expanded={open}
                          aria-label={`${open ? 'Hide' : 'Show'} details of job ${job.id}`}
                          className="inline-flex items-center gap-1.5 rounded"
                        >
                          {open ? <ChevronDown className="h-3 w-3 text-ink-muted" /> : <ChevronRight className="h-3 w-3 text-ink-faint" />}
                          <span className={`badge ${STATUS_STYLES[job.status] ?? STATUS_STYLES.queued}`}>
                            {job.status}
                          </span>
                          {job.mode && job.mode !== 'superseded' && (
                            <span className="text-ink-faint">{MODE_LABELS[job.mode] ?? job.mode}</span>
                          )}
                        </button>
                      </td>
                      <td className="font-mono text-ink-muted">{shortSha(job.commit_sha)}</td>
                      <td className="num whitespace-nowrap">{formatDateTime(job.started_at)}</td>
                      <td className="num whitespace-nowrap">{formatDateTime(job.finished_at)}</td>
                      <td className="num">{formatDuration(job.started_at, job.finished_at)}</td>
                      <td className="num">{job.files_changed} / {job.files_total}</td>
                      <td className="num">{job.embeddings_created} / {job.embeddings_reused}</td>
                    </tr>
                    {open && (
                      <tr>
                        <td colSpan={7} className="p-0">
                          <JobDetails
                            job={job}
                            canRetry={!hasActiveJob}
                            retrying={retry.isPending}
                            onRetry={() => retry.mutate(job.id)}
                          />
                        </td>
                      </tr>
                    )}
                  </React.Fragment>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      {retry.isError && <p role="alert" className="text-xs text-warn">{apiErrorMessage(retry.error)}</p>}
    </section>
  );
};
