import React from 'react';
import { AlertCircle, CheckCircle2, Info, Loader2, TriangleAlert } from 'lucide-react';
import { IndexingJob } from '../../types';
import { formatTime, phaseLabel } from './IndexStatusBadge';
import { RunTone, describeRun, runFigures, shortSha } from './runSummary';

const TONES: Record<RunTone, { box: string; icon: React.ReactNode }> = {
  info: { box: 'border-blue-800/60 bg-blue-950/40 text-blue-200', icon: <Info className="w-4 h-4" /> },
  success: { box: 'border-emerald-800/60 bg-emerald-950/30 text-emerald-200',
    icon: <CheckCircle2 className="w-4 h-4" /> },
  warning: { box: 'border-amber-800/60 bg-amber-950/30 text-amber-200', icon: <TriangleAlert className="w-4 h-4" /> },
  error: { box: 'border-rose-800/60 bg-rose-950/40 text-rose-200', icon: <AlertCircle className="w-4 h-4" /> },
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
    <div className="space-y-2 text-xs" data-testid="index-run-summary">
      <div className={`flex items-start gap-2 rounded-lg border px-3 py-2 ${tone.box}`}
           role={message.tone === 'error' ? 'alert' : 'status'}>
        <span className="mt-0.5 shrink-0">{running ? <Loader2 className="w-4 h-4 animate-spin" /> : tone.icon}</span>
        <div className="space-y-0.5 min-w-0">
          <div className="font-medium">{message.title}</div>
          {message.detail && <div className="text-[11px] opacity-90 break-words">{message.detail}</div>}
        </div>
      </div>

      {running && (
        <div className="space-y-1">
          <div className="flex justify-between text-[11px] text-slate-400">
            <span>{phaseLabel(job.phase)}{job.files_changed ? ` · ${job.files_processed}/${job.files_changed} files` : ''}</span>
            <span>{pct}%</span>
          </div>
          <div className="h-1.5 w-full rounded bg-slate-800 overflow-hidden" role="progressbar" aria-valuenow={pct}
               aria-valuemin={0} aria-valuemax={100} aria-label="Indexing progress">
            <div className="h-full bg-blue-500 transition-all" style={{ width: `${pct}%` }} />
          </div>
        </div>
      )}

      {figures.length > 0 && (
        <dl className="grid grid-cols-2 md:grid-cols-4 gap-2">
          {figures.map((f) => (
            <div key={f.label} className="rounded-lg bg-slate-950/60 border border-slate-800 px-3 py-1.5" title={f.hint}>
              <dt className="text-[10px] uppercase tracking-wide text-slate-500">{f.label}</dt>
              <dd className="font-mono text-slate-200">{f.value}</dd>
            </div>
          ))}
        </dl>
      )}

      <div className="flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-slate-400">
        <span>Commit: <code className="font-mono">{shortSha(job.commit_sha)}</code></span>
        {job.requested_ref && <span>Branch: <code className="font-mono">{job.requested_ref}</code></span>}
        <span>Trigger: {job.trigger}{job.force_full ? ' (full rebuild)' : ''}</span>
        {job.attempts > 1 && <span>Attempts: {job.attempts}</span>}
        {job.finished_at && <span>Finished: {formatTime(job.finished_at)}</span>}
        {job.files_failed > 0 && <span className="text-amber-400">{job.files_failed} file(s) could not be downloaded</span>}
      </div>
      {Object.keys(skipped).length > 0 && (
        <div className="text-[11px] text-slate-500">
          Not indexed by rule: {Object.entries(skipped).map(([k, v]) => `${k.replace(/_/g, ' ')} ${v}`).join(', ')}
        </div>
      )}
      {embeddingsNote && <div className="text-[11px] text-amber-400">Embeddings {embeddingsNote}</div>}
    </div>
  );
};
