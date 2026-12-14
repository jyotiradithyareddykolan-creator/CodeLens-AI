import React from 'react';
import { AlertCircle, CheckCircle2, Info, Loader2, TriangleAlert } from 'lucide-react';
import { IndexingJob } from '../../types';
import { formatTime, phaseLabel } from './IndexStatusBadge';
import { RunTone, describeRun, runFigures, shortSha } from './runSummary';

const TONES: Record<RunTone, { box: string; icon: React.ReactNode }> = {
  info: { box: 'callout-info', icon: <Info /> },
  success: { box: 'callout-ok', icon: <CheckCircle2 /> },
  warning: { box: 'callout-warn', icon: <TriangleAlert /> },
  error: { box: 'callout-bad', icon: <AlertCircle /> },
};

/** What the latest (or running) indexing run did, in plain language, with its key figures. */
export const IndexRunSummary: React.FC<{ job: IndexingJob; wasIndexed?: boolean }> = ({ job, wasIndexed = false }) => {
  const message = describeRun(job, wasIndexed);
  const tone = TONES[message.tone];
  const figures = job.status === 'succeeded' ? runFigures(job) : [];
  const running = job.status === 'running';
  const pct = Math.max(0, Math.min(100, Math.round(job.progress)));
  const skipped = (job.stats?.skipped_by_reason ?? {}) as Record<string, number>;
  const embeddingsNote = typeof job.stats?.embeddings === 'string' ? (job.stats.embeddings as string) : null;

  return (
    <div className="space-y-2.5 text-xs" data-testid="index-run-summary">
      <div className={`callout ${tone.box}`}
           role={message.tone === 'error' ? 'alert' : 'status'}>
        {running ? <Loader2 className="animate-spin text-info" /> : tone.icon}
        <div className="min-w-0 space-y-0.5">
          <div className="font-medium text-ink">{message.title}</div>
          {message.detail && <div className="break-words text-xs text-ink-muted">{message.detail}</div>}
        </div>
      </div>

      {running && (
        <div className="space-y-1">
          <div className="flex justify-between text-xs text-ink-muted">
            <span>{phaseLabel(job.phase)}{job.files_changed ? ` · ${job.files_processed}/${job.files_changed} files` : ''}</span>
            <span className="num">{pct}%</span>
          </div>
          <div className="h-1 w-full overflow-hidden rounded-full bg-raised" role="progressbar" aria-valuenow={pct}
               aria-valuemin={0} aria-valuemax={100} aria-label="Indexing progress">
            <div className="h-full rounded-full bg-accent transition-[width] duration-500" style={{ width: `${pct}%` }} />
          </div>
        </div>
      )}

      {figures.length > 0 && (
        <dl className="grid grid-cols-2 gap-x-6 gap-y-2 md:grid-cols-4">
          {figures.map((f) => (
            <div key={f.label} title={f.hint}>
              <dt className="text-xs text-ink-muted">{f.label}</dt>
              <dd className="num text-sm text-ink">{f.value}</dd>
            </div>
          ))}
        </dl>
      )}

      <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-ink-muted">
        <span>Commit <code className="code-chip">{shortSha(job.commit_sha)}</code></span>
        {job.requested_ref && <span>Branch <code className="code-chip">{job.requested_ref}</code></span>}
        <span>Trigger: {job.trigger}{job.force_full ? ' (full rebuild)' : ''}</span>
        {job.attempts > 1 && <span>Attempts: {job.attempts}</span>}
        {job.finished_at && <span>Finished: {formatTime(job.finished_at)}</span>}
        {job.files_failed > 0 && <span className="text-warn">{job.files_failed} file(s) could not be downloaded</span>}
      </div>
      {Object.keys(skipped).length > 0 && (
        <div className="text-xs text-ink-faint">
          Not indexed by rule: {Object.entries(skipped).map(([k, v]) => `${k.replace(/_/g, ' ')} ${v}`).join(', ')}
        </div>
      )}
      {embeddingsNote && <div className="text-xs text-warn">Embeddings {embeddingsNote}</div>}
    </div>
  );
};
