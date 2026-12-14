import React from 'react';
import { AlertTriangle, Clock, Loader2, CircleDashed } from 'lucide-react';
import { IndexingJob, IndexingStatus } from '../../types';

const PHASE_LABELS: Record<string, string> = {
  starting: 'Starting',
  resolving: 'Resolving commit',
  discovering: 'Discovering files',
  processing: 'Parsing & chunking',
  embedding: 'Generating embeddings',
  saving: 'Saving',
  waiting_retry: 'Waiting to retry',
};

export function phaseLabel(phase?: string | null): string {
  return (phase && PHASE_LABELS[phase]) || 'Working';
}

export function formatTime(value?: string | null): string {
  if (!value) return '';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? '' : date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
}

interface Props {
  status?: IndexingStatus;
  fallbackStatus?: string;
}

/** Repository indexing state, with live progress while a job is active. */
export const IndexStatusBadge: React.FC<Props> = ({ status, fallbackStatus = 'unindexed' }) => {
  const job: IndexingJob | null | undefined = status?.active_job;
  const base = 'badge';

  if (job?.status === 'running') {
    const pct = Math.max(0, Math.min(100, Math.round(job.progress)));
    return (
      <div className="w-full max-w-[13rem] space-y-1.5" data-testid="index-status">
        <span className="flex items-center gap-1.5 text-xs font-medium text-ink">
          <Loader2 className="h-3 w-3 shrink-0 animate-spin text-accent" />
          <span className="truncate">{phaseLabel(job.phase)} · {pct}%</span>
        </span>
        <div className="h-1.5 w-full overflow-hidden rounded-full bg-line" role="progressbar" aria-label="Indexing progress"
             aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100}>
          <div className="h-full rounded-full bg-accent transition-[width] duration-500 ease-out" style={{ width: `${pct}%` }} />
        </div>
      </div>
    );
  }

  if (job?.status === 'queued') {
    const retrying = Boolean(job.next_retry_at);
    return (
      <span className={base} data-testid="index-status"
            title={job.error_message ?? undefined}>
        <Clock className="h-3 w-3" />
        {retrying ? `Retrying at ${formatTime(job.next_retry_at)}` : 'Queued'}
      </span>
    );
  }

  const value = status?.indexing_status ?? fallbackStatus;
  const lastFailed = status?.latest_job?.status === 'failed';
  if (value === 'indexed') {
    return (
      <span className="inline-flex items-center gap-1.5" data-testid="index-status">
        <span className={`${base} badge-ok`}>
          <span className="badge-dot" /> Indexed
        </span>
        {lastFailed && (
          <span title={status?.latest_job?.error_message ?? 'Last run failed'} className="text-warn">
            <AlertTriangle className="h-3.5 w-3.5" aria-label="Last indexing run failed" />
          </span>
        )}
      </span>
    );
  }
  if (value === 'failed') {
    return (
      <span className={`${base} badge-bad`} data-testid="index-status">
        <span className="badge-dot" /> Failed
      </span>
    );
  }
  if (value === 'pending' || value === 'indexing') {
    return (
      <span className={`${base} badge-warn`} data-testid="index-status">
        <Clock className="h-3 w-3" /> Pending
      </span>
    );
  }
  return (
    <span className={`${base} text-ink-muted`} data-testid="index-status">
      <CircleDashed className="h-3 w-3" /> Not indexed
    </span>
  );
};
