import React from 'react';
import { ArrowRight, FileCode2, Lightbulb } from 'lucide-react';
import { Finding } from '../../types';
import { CATEGORY_LABEL, KindBadge, SeverityBadge, shortSha } from './labels';

const SOURCE_LABEL: Record<string, string> = {
  static_rule: 'Static rule',
  llm: 'AI reviewer (validated)',
  'static_rule+llm': 'Static rule + AI reviewer',
};

interface Props {
  finding: Finding;
  onOpenFile?: (finding: Finding) => void;
}

const EDGE: Record<string, string> = {
  critical: 'before:bg-bad', high: 'before:bg-bad', medium: 'before:bg-warn', low: 'before:bg-info', info: 'before:bg-line-strong',
};

/** A code excerpt with the finding's line numbers in the gutter. */
const Snippet: React.FC<{ code: string; start: number }> = ({ code, start }) => {
  const lines = code.split('\n');
  const width = String(start + lines.length - 1).length;
  return (
    <pre className="overflow-x-auto rounded-md border border-line bg-sunken py-2 font-mono text-[12px] leading-[1.6] text-ink">
      {lines.map((line, i) => (
        <div key={i} className="flex">
          <span className="mr-3 inline-block shrink-0 select-none border-r border-line pl-3 pr-2.5 text-right text-ink-faint" style={{ width: `${width + 3}ch` }}>
            {start + i}
          </span>
          <span className="whitespace-pre pr-3">{line || ' '}</span>
        </div>
      ))}
    </pre>
  );
};

export const FindingCard: React.FC<Props> = ({ finding, onOpenFile }) => {
  const lines = finding.start_line === finding.end_line ? `${finding.start_line}` : `${finding.start_line}–${finding.end_line}`;
  return (
    <article
      className={`relative overflow-hidden rounded-lg border border-line bg-surface before:absolute before:inset-y-0 before:left-0 before:w-[3px] ${EDGE[finding.severity] ?? EDGE.info}`}
      data-testid="finding"
    >
      <header className="space-y-1.5 px-4 pb-2.5 pt-3.5">
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
          <SeverityBadge severity={finding.severity} />
          <KindBadge kind={finding.kind} />
          <span className="text-xs text-ink-muted">{CATEGORY_LABEL[finding.category] ?? finding.category}</span>
          <span className="ml-auto text-2xs text-ink-faint">
            {finding.confidence_label} confidence · {SOURCE_LABEL[finding.source] ?? finding.source}
          </span>
        </div>
        <h3 className="font-display text-[15px] font-semibold leading-snug text-ink">{finding.title}</h3>
      </header>

      <button
        type="button"
        onClick={() => onOpenFile?.(finding)}
        title="Show these lines in the diff"
        className="group flex w-full items-center gap-2 border-y border-line bg-sunken px-4 py-1.5 text-left font-mono text-[12px] text-ink-soft transition-colors hover:bg-raised hover:text-ink"
      >
        <FileCode2 className="h-3.5 w-3.5 shrink-0 text-ink-faint" />
        <span className="truncate">{finding.file_path}:{lines}</span>
        {finding.symbol && <span className="hidden truncate text-ink-faint sm:inline">in {finding.symbol}</span>}
        <span className="ml-auto shrink-0 font-sans text-2xs text-ink-faint">
          {finding.side === 'base' ? 'base' : 'head'} {shortSha(finding.commit_sha)}
        </span>
        <ArrowRight className="h-3.5 w-3.5 shrink-0 text-ink-faint transition-transform group-hover:translate-x-0.5 group-hover:text-ink" />
      </button>

      <div className="space-y-3 px-4 py-3.5">
        <p className="max-w-[80ch] whitespace-pre-wrap text-sm leading-6 text-ink-soft">{finding.description}</p>
        {finding.snippet && <Snippet code={finding.snippet} start={finding.start_line} />}
        {finding.suggestion && (
          <div className="flex gap-2.5 rounded-md border border-ok/20 bg-ok-soft px-3 py-2.5 text-sm text-ink-soft">
            <Lightbulb className="mt-0.5 h-4 w-4 shrink-0 text-ok" strokeWidth={1.75} />
            <p><span className="font-medium text-ink">Suggestion: </span>{finding.suggestion}</p>
          </div>
        )}
      </div>
    </article>
  );
};
